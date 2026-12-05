"""Local UI for the ORD warehouse's published review queues."""

import argparse
import csv
import hashlib
import io
import json
import os
import re
import secrets
from datetime import date
from itertools import islice
from pathlib import Path
from zipfile import BadZipFile, ZipFile

import pyodbc
from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for

from common import ROOT, connect, guard, settings

PAGE_SIZE = 30
STATES = {'open': '待处理', 'claimed': '处理中', 'closed': '已结案'}
RESOLUTIONS = {
    'follow_up': '已核对，需跟进',
    'data_issue': '数据口径待核对',
    'insufficient_evidence': '现有证据不足',
}
EVENTS = {'generated': '生成工单', 'claimed': '认领', 'closed': '结案'}
RAW_FIELDS = ('FlightDate', 'Tail_Number', 'Reporting_Airline', 'Flight_Number_Reporting_Airline',
              'Origin', 'Dest', 'CRSDepTime', 'DepTime', 'CRSArrTime', 'ArrTime', 'DepDelay', 'ArrDelay',
              'Cancelled', 'Diverted')
RAW_LABELS = ('航班日期', '飞机尾号', '申报航司', '航班号', '出发机场', '到达机场', '计划出发（当地）',
              '实际出发（当地）', '计划到达（当地）', '实际到达（当地）', '出发延误（分钟）',
              '到达延误（分钟）', '取消', '备降')
MONTH_PATTERN = re.compile(r'\d{4}-(0[1-9]|1[0-2])')


def objects(cursor):
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, row)) for row in cursor]


def get_case(connection, case_id):
    rows = objects(connection.execute('SELECT * FROM app.review_case WHERE case_id=?', case_id))
    if not rows:
        abort(404)
    result = rows[0]
    result['evidence'] = json.loads(result.pop('evidence_json'))
    return result


def raw_record(cfg, evidence, leg):
    month, member, number, digest = (
        evidence[leg + name] for name in ('SourceMonth', 'Member', 'RecordNo', 'SHA256')
    )
    if not MONTH_PATTERN.fullmatch(month) or not isinstance(number, int) or number < 1:
        raise ValueError('Invalid source archive reference')
    path = Path(cfg['ontime_source']) / 'data' / 'raw' / f'bts_{month}.zip'
    with path.open('rb') as source:
        if hashlib.file_digest(source, 'sha256').hexdigest() != digest:
            raise ValueError('Archive differs from published source')
        source.seek(0)
        with ZipFile(source) as archive, archive.open(member) as raw:
            items = csv.DictReader(io.TextIOWrapper(raw, encoding='utf-8-sig', newline=''))
            record = next(islice(items, number - 1, number), None)
    if record is None:
        raise ValueError('CSV record not found')
    return {'archive': path.name, 'member': member, 'number': number, 'sha256': digest,
            'fields': [(label, record.get(field, '')) for field, label in zip(RAW_FIELDS, RAW_LABELS)]}


def change_state(connection, case_id, action, actor='', resolution='', note=''):
    if action == 'claim':
        if not 1 <= len(actor) <= 60:
            raise ValueError('请输入 1 至 60 个字符的复盘人姓名。')
        row = connection.execute("""UPDATE app.review_case
            SET review_state='claimed',assigned_to=?
            OUTPUT inserted.assigned_to
            WHERE case_id=? AND review_state='open' AND current_evidence=1""", actor, case_id).fetchone()
        event, resolution, note = 'claimed', None, None
    elif action == 'close':
        if resolution not in RESOLUTIONS or not 1 <= len(note) <= 1000:
            raise ValueError('请选择结论，并填写 1 至 1,000 个字符的核查记录。')
        row = connection.execute("""UPDATE app.review_case
            SET review_state='closed',resolution=?,review_note=?,closed_utc=SYSUTCDATETIME()
            OUTPUT inserted.assigned_to
            WHERE case_id=? AND review_state='claimed'""", resolution, note, case_id).fetchone()
        event = 'closed'
    else:
        raise ValueError('未知的处理操作。')
    if row is None:
        raise RuntimeError('工单状态已经变化，请刷新后再操作。')
    connection.execute("""INSERT app.review_event(case_id,event_kind,actor,resolution,note)
                          VALUES(?,?,?,?,?)""", case_id, event, row[0], resolution, note)


def create_app(configuration=None, connect_to_database=None, manage_connection=True):
    cfg = configuration or settings()
    app = Flask(__name__, template_folder=str(ROOT / 'workbench' / 'templates'),
                static_folder=str(ROOT / 'workbench' / 'static'))
    app.config.update(SECRET_KEY=os.environ.get('ORD_REVIEW_SESSION_KEY') or secrets.token_hex(32),
                      TRUSTED_HOSTS=['127.0.0.1', 'localhost'], SESSION_COOKIE_SAMESITE='Strict',
                      MAX_CONTENT_LENGTH=16_384)

    def database():
        if 'database' not in g:
            g.database = connect_to_database() if connect_to_database else connect(cfg, autocommit=False)
            guard(g.database)
        return g.database

    @app.teardown_appcontext
    def close_database(_error):
        connection = g.pop('database', None)
        if connection is not None and manage_connection:
            try:
                connection.rollback()
            finally:
                connection.close()

    @app.context_processor
    def template_context():
        if 'csrf' not in session:
            session['csrf'] = secrets.token_urlsafe(32)
        return {'csrf': session['csrf'], 'states': STATES, 'resolutions': RESOLUTIONS, 'events': EVENTS}

    @app.before_request
    def verify_request():
        if request.method == 'POST':
            token = session.get('csrf')
            if token is None or not secrets.compare_digest(token.encode(), request.form.get('csrf', '').encode()):
                abort(403)

    @app.errorhandler(pyodbc.Error)
    def database_error(error):
        app.logger.error('ORD workbench database error: %s', error)
        return render_template('error.html', headline='暂时无法读取本机开发库',
                               detail='请确认 SQL Server 正在运行，并已执行数据库迁移。'), 503

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    def request_error(error):
        message = {400: '筛选条件无效。', 403: '页面已过期，请重新打开后再操作。',
                   404: '没有找到这条记录。'}[error.code]
        return render_template('error.html', headline=message), error.code

    @app.get('/')
    @app.get('/recurring', endpoint='recurring')
    def queue():
        kind = 'recurring' if request.path == '/recurring' else 'flight'
        c = database()
        available = [r[0] for r in c.execute('SELECT MonthKey FROM ads.ord_v3_source_quality ORDER BY MonthKey DESC')]
        month = request.args.get('month', available[0] if available else '')
        carrier = request.args.get('carrier', '')
        state = request.args.get('state', '')
        tier = request.args.get('tier', 'priority' if kind == 'flight' else 'all')
        scope = request.args.get('scope', 'current')
        day_value = request.args.get('day', '')
        day = None
        if day_value:
            try:
                day = date.fromisoformat(day_value)
            except ValueError:
                abort(400)
            if kind != 'flight' or day.isoformat()[:7] != month:
                abort(400)
        if (month and month not in available or carrier and not re.fullmatch(r'[A-Z0-9]{1,8}', carrier)
                or state not in ('', *STATES) or tier not in ('all', 'priority')
                or scope not in ('current', 'history')):
            abort(400)
        page = request.args.get('page', default=1, type=int)
        page = min(max(page, 1), 10000)
        base = 'FROM app.review_case c'
        current = scope == 'current'
        conditions = ['c.case_kind=?', 'c.review_month=?', 'c.current_evidence=?']
        values = [kind, month, current]
        for field, selected in (('carrier_code', carrier), ('operating_date', day), ('review_state', state)):
            if selected:
                conditions.append(f'c.{field}=?')
                values.append(selected)
        if tier == 'priority' and current:
            conditions.append('c.is_priority=1')
        where = ' WHERE ' + ' AND '.join(conditions)
        filtered_total = c.execute(f'SELECT COUNT_BIG(*) {base}{where}', *values).fetchval()
        pages = max(1, (filtered_total + PAGE_SIZE - 1) // PAGE_SIZE)
        page = min(page, pages)
        cases = objects(c.execute(f"""SELECT c.case_id,c.title,c.carrier_code,c.other_airport,c.operating_date,
            c.priority_rank,c.is_priority,c.review_state,c.assigned_to,c.evidence_json {base}{where}
            ORDER BY c.is_priority DESC,c.operating_date DESC,c.priority_rank,c.carrier_code,c.case_id
            OFFSET ? ROWS FETCH NEXT ? ROWS ONLY""", *values, (page - 1) * PAGE_SIZE, PAGE_SIZE))
        for case in cases:
            case['evidence'] = json.loads(case.pop('evidence_json'))
        totals = c.execute("""SELECT COALESCE(SUM(Cases),0),COALESCE(SUM(PriorityCases),0),
            COALESCE(SUM(ClaimedCases),0),COALESCE(SUM(ClosedCases),0)
            FROM ads.ord_review_monthly WHERE MonthKey=? AND CaseKind=?""", month, kind).fetchone()
        airlines = [r[0] for r in c.execute(f"""SELECT DISTINCT c.carrier_code {base}
            WHERE c.review_month=? AND c.case_kind=? AND c.current_evidence=? ORDER BY c.carrier_code""",
            month, kind, current)]
        rule = objects(c.execute('SELECT * FROM app.review_rule WHERE is_active=1'))[0]
        selected = {'month': month, 'carrier': carrier, 'day': day_value, 'state': state, 'tier': tier, 'scope': scope}
        return render_template('queue.html', kind=kind, months=available, selected=selected, airlines=airlines,
                               cases=cases, totals=totals, rule=rule, filtered_total=filtered_total, page=page, pages=pages)

    @app.get('/case/<int:case_id>')
    def case_detail(case_id):
        c = database()
        case = get_case(c, case_id)
        history = objects(c.execute("""SELECT event_kind,actor,resolution,note,happened_utc FROM app.review_event
            WHERE case_id=? ORDER BY event_id""", case_id))
        members = []
        if case['case_kind'] == 'recurring':
            members = objects(c.execute("""SELECT f.case_id,f.operating_date,f.title,f.review_state,
                JSON_VALUE(f.evidence_json,'$.TurnDifference') AS added_minutes
                FROM app.review_issue_member m JOIN app.review_case f ON f.case_id=m.flight_case_id
                WHERE m.issue_case_id=? ORDER BY f.operating_date,f.priority_rank,f.case_id""", case_id))
        return render_template('case.html', case=case, history=history, members=members)

    @app.get('/case/<int:case_id>/source/<leg>')
    def source_detail(case_id, leg):
        case = get_case(database(), case_id)
        if case['case_kind'] != 'flight' or leg not in ('prev', 'next'):
            abort(404)
        try:
            source = raw_record(cfg, case['evidence'], leg.title())
        except (OSError, ValueError, KeyError, BadZipFile):
            return render_template('error.html', headline='无法核对这条原始记录',
                                   detail='请检查对应月份的原始 ZIP 是否仍在，且与发布版本一致。'), 409
        return render_template('source.html', case=case, source=source, leg=leg)

    @app.post('/case/<int:case_id>/<action>')
    def transition(case_id, action):
        if action not in ('claim', 'close'):
            abort(404)
        c = database()
        try:
            change_state(c, case_id, action, request.form.get('actor', '').strip(),
                         request.form.get('resolution', ''), request.form.get('note', '').strip())
        except (ValueError, RuntimeError) as error:
            if manage_connection:
                c.rollback()
            flash(str(error), 'error')
        else:
            if manage_connection:
                c.commit()
            flash('工单已认领。' if action == 'claim' else '复盘结论已保存。', 'success')
        return redirect(url_for('case_detail', case_id=case_id), code=303)

    return app


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8765)
    args = parser.parse_args()
    create_app().run(host='127.0.0.1', port=args.port, debug=False, use_reloader=False)
