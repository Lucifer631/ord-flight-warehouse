"""Transactional month-level publication of ORD operations, trace and T100 marts.

Reads already loaded DWD/DWS source facts. Does not pretend a monthly mart refresh
is raw flight ingestion or a safe incremental reconstruction of tail adjacency.
"""
import argparse,time,json
from common import settings,connect,guard,ROOT,lock,month_bounds,query_digest,write_json
from review_publication import sync_reviews

SPECS=[
 ('dws.ord_v3_operations','ads.ord_v3_operations_source','DateKey'),
 ('dws.ord_v3_connections','ads.ord_v3_connections_source','NextSourceMonth'),
 ('dws.ord_v3_source_quality',None,'MonthKey'),
 ('dws.t100_v2_report_routes','ads.t100_ord_capacity','MonthKey')]

def predicate(column,month):
    start,end=month_bounds(month)
    if column=='DateKey':return 'DateKey>=? AND DateKey<?',(start,end)
    return column+'=?',(int(month.replace('-','')) if column=='MonthKey' else month,)

def refresh(months,fail_after_delete=False):
    months=sorted(set(months));[month_bounds(m) for m in months]
    if not months:raise ValueError('Select at least one month')
    cfg=settings();report={'months':months,'scope':'monthly marts from already-loaded facts','tables':{},'database':cfg['database']};started=time.perf_counter()
    c=connect(cfg,autocommit=False)
    try:
        guard(c);lock(c)
        if c.execute("SELECT OBJECT_ID('app.sync_ord_reviews','P')").fetchval() is None:
            raise RuntimeError('Apply database migrations before publishing report months')
        # Share the original T100 loader lock, so its committed source cannot change mid-publication.
        code=c.execute("SET NOCOUNT ON;DECLARE @r int;EXEC @r=sys.sp_getapplock @Resource='FlightDW:T100-loader-v1',@LockMode='Exclusive',@LockOwner='Transaction',@LockTimeout=1000;SELECT @r").fetchval()
        if code<0:raise RuntimeError('T100 loader is running')
        code=c.execute("SET NOCOUNT ON;DECLARE @r int;EXEC @r=sys.sp_getapplock @Resource='ORDFlightWarehouse.loader',@LockMode='Exclusive',@LockOwner='Transaction',@LockTimeout=1000;SELECT @r").fetchval()
        if code<0:raise RuntimeError('Flight loader is running')
        c.execute("IF OBJECT_ID('ods.collab_refresh') IS NULL CREATE TABLE ods.collab_refresh(id bigint IDENTITY PRIMARY KEY,months_json nvarchar(1000),finished_utc datetime2 NOT NULL DEFAULT SYSUTCDATETIME())")
        loaded={r[0] for r in c.execute('SELECT DISTINCT source_month FROM dwd.fact_flight')}
        if set(months)-loaded:raise ValueError('Flight facts not loaded for selected month')
        capacity_loaded={r[0] for r in c.execute('SELECT DISTINCT source_month FROM dwd.fact_t100_segment')}
        if set(months)-capacity_loaded:raise ValueError('T100 facts not loaded for selected month')
        report['unselected_before']={}
        for ix,(table,source,column) in enumerate(SPECS):
            # Source quality uses YYYY-MM text, whereas capacity uses integer YYYYMM.
            if table.endswith('source_quality'):
                clauses=[('MonthKey=?',(m,)) for m in months]
            else:clauses=[predicate(column,m) for m in months]
            where=' OR '.join('('+q+')' for q,_ in clauses);params=tuple(x for _,p in clauses for x in p)
            cols=[r[0] for r in c.execute('SELECT name FROM sys.columns WHERE object_id=OBJECT_ID(?) ORDER BY column_id',table)]
            projection=','.join('['+n+']' for n in cols)
            # Reject empty month publication instead of silently wiping existing data.
            temp=f'#publish_{ix}'
            c.execute(f'SELECT TOP(0) {projection} INTO {temp} FROM {table}')
            if source:
                c.execute(f'INSERT {temp} SELECT {projection} FROM {source} WHERE {where} OPTION(MAXDOP 1,MAX_GRANT_PERCENT=1,LOOP JOIN)',*params)
            else:
                marks=','.join('?' for _ in months)
                c.execute(f"INSERT {temp} SELECT source_month AS MonthKey,COUNT(*) AS SourceRows,SUM(CASE WHEN time_status='trusted' THEN 1 ELSE 0 END) TrustedRows,SUM(CASE WHEN time_status='inconsistent_reported_time' THEN 1 ELSE 0 END) TimeConflictRows FROM dwd.fact_flight WHERE source_month IN({marks}) GROUP BY source_month OPTION(MAXDOP 1,MAX_GRANT_PERCENT=1)",*months)
            expected=query_digest(c,f'SELECT * FROM {temp}')
            if not expected['rows']:raise ValueError('Empty source: '+table)
            outside=query_digest(c,f'SELECT * FROM {table} WHERE NOT({where})',params)
            before=query_digest(c,f'SELECT * FROM {table} WHERE {where}',params)
            c.execute(f'DELETE FROM {table} WHERE {where}',*params)
            if fail_after_delete:raise RuntimeError('Intentional rollback test')
            c.execute(f'INSERT {table}({projection}) SELECT {projection} FROM {temp}')
            after=query_digest(c,f'SELECT * FROM {table} WHERE {where}',params)
            if after!=expected:raise AssertionError('Published rows differ from source: '+table)
            if outside!=query_digest(c,f'SELECT * FROM {table} WHERE NOT({where})',params):raise AssertionError('Unselected month changed: '+table)
            report['tables'][table]={'before':before,'after':after,'unselected_unchanged':True,'unselected_fingerprint':outside}
        publication_id=c.execute(
            'INSERT ods.collab_refresh(months_json) OUTPUT inserted.id VALUES(?)',json.dumps(months)
        ).fetchval()
        report['reviews']=sync_reviews(c,publication_id)
        c.commit()
        report['elapsed_seconds']=round(time.perf_counter()-started,3);report['status']='succeeded'
        write_json(ROOT/'results'/('refresh_'+'_'.join(months)+'.json'),report)
        print(json.dumps({'status':'succeeded','months':months,'seconds':report['elapsed_seconds']}))
        return report
    except:
        c.rollback();raise
    finally:c.close()

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--month',nargs='+',required=True);p.add_argument('--fail-after-delete',action='store_true')
    a=p.parse_args();refresh(a.month,a.fail_after_delete)
