"""Integration: full-source equality, unchanged partitions, idempotency and rollback."""
import sys,json,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from common import settings,connect,ROOT,query_digest,write_json
from refresh_month import refresh,SPECS

def snapshots():
    c=connect(settings())
    try:return {t:query_digest(c,'SELECT * FROM '+t) for t,_,_ in SPECS}
    finally:c.close()

def verify():
    cfg=settings()
    if not cfg['database'].endswith('_Dev'):raise ValueError('Run integration tests on the development clone')
    before=snapshots();r=refresh(['2025-03']);first=snapshots()
    if first!=before:raise AssertionError('Refresh differs from accepted full baseline')
    refresh(['2025-03']);assert snapshots()==first,'Rerun is not idempotent'
    try:refresh(['2025-03'],fail_after_delete=True)
    except RuntimeError as e:assert str(e)=='Intentional rollback test'
    else:raise AssertionError('Failure injection did not fail')
    assert snapshots()==first,'Delete was not rolled back'
    c=connect(cfg)
    cross=c.execute("SELECT COUNT(*) FROM dws.ord_v3_connections WHERE NextSourceMonth='2025-03' AND PrevSourceMonth<>'2025-03'").fetchval();c.close()
    assert cross>0,'Cross-month test lacks data'
    refresh(cfg['months']);assert snapshots()==first,'All-month refresh differs from monthly refresh'
    result={'monthly_equals_original_full_baseline':True,'unselected_months_unchanged':True,'idempotent':True,'rollback_after_delete':True,'monthly_equals_all_month_publication':True,'cross_month_into_march':cross,'fingerprints':first}
    write_json(ROOT/'results/month_refresh_acceptance.json',result)
    print(json.dumps(result,indent=2))

if __name__=='__main__':verify()
