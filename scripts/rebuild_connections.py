"""Recompute tail adjacency with all loaded context; preserve unchanged pairs.

An unpositioned abnormal leg can invalidate a tail's distant pairs, so this
command intentionally computes the full visible window rather than guessing
that only the neighbouring calendar months could be affected.
"""
import time,json,uuid
from common import settings,connect,guard,ROOT,lock,write_json
from pairing import compute,CHECKS

COLUMNS=['prev_flight_key','next_flight_key','window_month','owner_month','status','planned_turn_minutes','actual_turn_minutes','turn_difference_minutes','blocker_flight_key']+['fails_'+n for n in CHECKS]

def rebuild():
    cfg=settings();c=connect(cfg,autocommit=False);start=time.perf_counter()
    try:
        guard(c);lock(c)
        for resource in ('ORDFlightWarehouse.loader','ORD-month-report-v3'):
            code=c.execute("SET NOCOUNT ON;DECLARE @r int;EXEC @r=sys.sp_getapplock @Resource=?,@LockMode='Exclusive',@LockOwner='Transaction',@LockTimeout=1000;SELECT @r",resource).fetchval()
            if code<0:raise RuntimeError('Another flight publisher is running')
        output,source_counts=compute(c)
        loaded=dict(c.execute('SELECT source_month,COUNT_BIG(*) FROM dwd.fact_flight GROUP BY source_month'))
        if loaded!=source_counts:raise ValueError('Parquet and SQL source row counts disagree')
        projection=','.join(COLUMNS)
        old={tuple(r[:2]):tuple(r) for r in c.execute(f'SELECT {projection} FROM dwd.ord_report_connection_v3')}
        new={tuple(r[:2]):tuple(r) for r in output}
        removed=old.keys()-new.keys();changed=[r for k,r in new.items() if old.get(k)!=r]
        cursor=c.cursor()
        # A finite parameterized batch retains all unchanged pair rows and batch IDs.
        cursor.executemany('DELETE FROM dwd.ord_report_connection_v3 WHERE prev_flight_key=? AND next_flight_key=?',list(removed)+[r[:2] for r in changed]) if removed or changed else None
        if changed:
            cursor.fast_executemany=True
            cursor.executemany(f'INSERT dwd.ord_report_connection_v3({projection}) VALUES('+','.join('?' for _ in COLUMNS)+')',changed)
        actual={tuple(r[:2]):tuple(r) for r in c.execute(f'SELECT {projection} FROM dwd.ord_report_connection_v3')}
        if actual!=new:raise AssertionError('Pair publication differs from complete computation')
        c.commit()
        result={'database':cfg['database'],'candidates':len(new),'passed':sum(r[4]=='passed' for r in output),'inserted_or_changed':len(changed),'removed':len(removed),'source_counts':source_counts,'seconds':round(time.perf_counter()-start,3),'full_context_computation':True,'unchanged_pair_rows_preserved':True}
        write_json(ROOT/'results/rebuild_connections.json',result);print(json.dumps(result))
        return result
    except:c.rollback();raise
    finally:c.close()

if __name__=='__main__':rebuild()
