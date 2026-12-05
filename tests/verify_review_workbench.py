"""Exercise the published ORD workbench using real source data in a rollback-only test."""

import json
import sys
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from common import ROOT, connect, guard, lock, settings, write_json
from review_publication import sync_reviews
from review_workbench import create_app

SAMPLE_PAIR = '11493026-11210736'
NOTE = '系统验收样例：核对前后原始时刻，地面原因需要补充记录。'


def acceptance():
    cfg = settings()
    if not cfg['database'].endswith('_Dev'):
        raise ValueError('Run workbench acceptance on the development database')
    with closing(connect(cfg, autocommit=False)) as c:
        try:
            guard(c)
            lock(c)
            case_id, original_state = c.execute("""SELECT c.case_id,c.review_state FROM app.review_case c
                JOIN app.review_rule r ON r.rule_version=c.rule_version AND r.is_active=1
                WHERE c.case_kind='flight' AND c.subject_key=?""", SAMPLE_PAIR).fetchone()
            if original_state != 'open':
                raise ValueError('Use an unclaimed case for the demo acceptance')
            app = create_app(cfg, lambda: c, manage_connection=False)
            client = app.test_client()
            result = client.get('/?month=2026-08&day=2026-08-23')
            assert result.status_code == 200 and '筛选结果 10 条' in result.text and 'AA2343' in result.text
            assert client.get('/?month=2026-07&day=2026-08-23').status_code == 400
            result = client.get(f'/case/{case_id}')
            assert result.status_code == 200 and '188' in result.text and '认领工单' in result.text
            for leg, record, fact in (('prev', '539,049', '0.00'), ('next', '535,118', '128.00')):
                evidence = client.get(f'/case/{case_id}/source/{leg}')
                assert evidence.status_code == 200 and record in evidence.text and fact in evidence.text
                assert '文件校验通过' in evidence.text

            issue_id, hit_count, sample_count = c.execute("""SELECT case_id,
                JSON_VALUE(evidence_json,'$.HitCount'), JSON_VALUE(evidence_json,'$.SampleCount')
                FROM app.review_case WHERE case_kind='recurring' AND subject_key='2026-08:UA:BOS:3'
                  AND current_evidence=1""").fetchone()
            result = client.get(f'/case/{issue_id}')
            assert result.status_code == 200 and '28.2' in result.text
            members = c.execute('SELECT COUNT(*) FROM app.review_issue_member WHERE issue_case_id=?', issue_id).fetchval()
            assert members == int(hit_count) == 24 and int(sample_count) == 85
            assert c.execute("""SELECT COUNT(*) FROM app.review_case c WHERE case_kind='recurring'
                AND current_evidence=1 AND (SELECT COUNT(*) FROM app.review_issue_member m WHERE m.issue_case_id=c.case_id)
                  <>TRY_CONVERT(int,JSON_VALUE(c.evidence_json,'$.HitCount'))""").fetchval() == 0

            with client.session_transaction() as session:
                token = session['csrf']
            assert client.post(f'/case/{case_id}/claim', data={'actor': '验收测试'}).status_code == 403
            closed_too_early = client.post(f'/case/{case_id}/close', data={
                'csrf': token, 'resolution': 'insufficient_evidence', 'note': NOTE
            }, follow_redirects=True)
            assert '工单状态已经变化' in closed_too_early.text
            claimed = client.post(f'/case/{case_id}/claim', data={'csrf': token, 'actor': '验收测试'}, follow_redirects=True)
            assert '工单已认领' in claimed.text and '保存并结案' in claimed.text
            duplicate_claim = client.post(f'/case/{case_id}/claim', data={'csrf': token, 'actor': '另一测试人'}, follow_redirects=True)
            assert '工单状态已经变化' in duplicate_claim.text
            closed = client.post(f'/case/{case_id}/close', data={
                'csrf': token, 'resolution': 'insufficient_evidence', 'note': NOTE
            }, follow_redirects=True)
            assert '复盘结论已保存' in closed.text and NOTE in closed.text
            assert c.execute("""SELECT SUM(ClosedCases) FROM ads.ord_review_monthly
                WHERE MonthKey='2026-08' AND CaseKind='flight' AND CarrierCode='AA'""").fetchval() >= 1
            duplicate_close = client.post(f'/case/{case_id}/close', data={
                'csrf': token, 'resolution': 'follow_up', 'note': '不应覆盖首次结案'
            }, follow_redirects=True)
            assert '工单状态已经变化' in duplicate_close.text and NOTE in duplicate_close.text
            counts_before = tuple(c.execute('SELECT COUNT_BIG(*) FROM app.review_case').fetchone())
            publication_id = c.execute('SELECT MAX(id) FROM ods.collab_refresh').fetchval()
            c.execute('UPDATE app.review_case SET current_evidence=0 WHERE case_id=?', case_id)
            archived = client.get('/?month=2026-08&day=2026-08-23&state=closed&scope=history')
            assert archived.status_code == 200 and 'AA2343' in archived.text
            archive_detail = client.get(f'/case/{case_id}')
            assert '已退出当前规则队列' in archive_detail.text and NOTE in archive_detail.text
            counts = sync_reviews(c, publication_id)
            assert tuple(c.execute('SELECT COUNT_BIG(*) FROM app.review_case').fetchone()) == counts_before
            assert tuple(c.execute('SELECT review_state,assigned_to,resolution,review_note,current_evidence FROM app.review_case WHERE case_id=?',
                                   case_id).fetchone()) == ('closed', '验收测试', 'insufficient_evidence', NOTE, True)
            assert [r[0] for r in c.execute('SELECT event_kind FROM app.review_event WHERE case_id=? ORDER BY event_id',
                                             case_id)] == ['generated', 'claimed', 'closed']
            output = {'database': cfg['database'], 'results': counts, 'case_id': case_id, 'pair_id': SAMPLE_PAIR,
                      'issue_case_id': issue_id, 'issue_members_verified': members, 'review_state_round_trip': True,
                      'source_archives_verified': 2, 'duplicate_action_rejected': True,
                      'premature_close_rejected': True, 'csrf_required': True,
                      'monthly_summary_readback': True, 'archived_case_still_reviewable': True,
                      'rerun_idempotent_and_preserved_notes': True}
        finally:
            c.rollback()
    with closing(connect(cfg)) as c:
        output['test_transaction_rolled_back'] = c.execute(
            'SELECT review_state FROM app.review_case WHERE case_id=?', case_id).fetchval() == original_state
        assert output['test_transaction_rolled_back']
    write_json(ROOT / 'results' / 'review_workbench_acceptance.json', output)
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    acceptance()
