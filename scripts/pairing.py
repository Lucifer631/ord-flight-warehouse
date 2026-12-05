from pathlib import Path
from collections import defaultdict,Counter
from bisect import bisect_left
import datetime,itertools
import pandas as pd
import pyarrow.parquet as pq
from common import settings,connect,guard,ROOT,lock,write_json
CFG=settings()
STAGE=Path(CFG['ontime_source'])/'data/staging'
CHECKS=('airport_mismatch','departure_order_ambiguous','planned_time_inversion','actual_time_inversion','gap_too_long','unpositioned_blocker','intervening_abnormal_leg')
HINT=' OPTION(MAXDOP 1,MAX_GRANT_PERCENT=1,LOOP JOIN)'
def rows(c,q):
    cur=c.cursor().execute(q)
    names=[x[0] for x in cur.description]
    return [dict(zip(names,r)) for r in cur]
def compute(c):
    core=rows(c,'SELECT source_month,COUNT(*) n FROM dwd.fact_flight GROUP BY source_month')
    assert {r['source_month'] for r in core}==set(CFG['months']), 'Configure all loaded source months'
    # Keep original concatenation indices and pandas anchor sorting for exact rule compatibility.
    frames=[];offset=0; source_counts={}
    anchorcols=['blocker_scheduled_departure_utc','blocker_actual_departure_utc']
    for month in CFG['months']:
        pf=pq.ParquetFile(STAGE/f'legs_{month}.parquet');source_counts[month]=pf.metadata.num_rows
        for batch in pf.iter_batches(columns=['source_month','record_no','Tail_Number','time_status',*anchorcols],batch_size=65536):
            df=batch.to_pandas();df.index=range(offset,offset+len(df));offset+=len(df)
            frames.append(df[(df.time_status!='trusted') & (df.Tail_Number!='')])
    known=pd.concat(frames); anchors=[]
    for column in anchorcols:
        ix=defaultdict(list)
        for idx,tail,ts in known.dropna(subset=[column]).sort_values(column)[['Tail_Number',column]].itertuples():
            ix[tail].append((ts.value//10**9,idx))
        anchors.append(ix)
    unknown=known[known[anchorcols].isna().all(axis=1)].reset_index().drop_duplicates('Tail_Number').set_index('Tail_Number')['index'].to_dict()
    refs={idx:(r.source_month,int(r.record_no)) for idx,r in known.iterrows()}
    fkrefs={(m,int(n)):int(k) for m,n,k in c.execute("SELECT source_month,record_no,flight_key FROM dwd.fact_flight WHERE time_status<>'trusted'"+HINT)}
    ordkey=c.execute("SELECT airport_key FROM dwd.dim_airport WHERE airport_code='ORD'").fetchval()
    cur=c.cursor().execute("SELECT flight_key,source_month,record_no,tail_number,origin_airport_key,dest_airport_key,scheduled_departure_utc,scheduled_arrival_utc,actual_departure_utc,actual_arrival_utc FROM dwd.fact_flight WHERE time_status='trusted' AND COALESCE(tail_number,'')<>'' ORDER BY tail_number,actual_departure_utc,source_month,record_no"+HINT)
    output=[]; expected_keys=[]; trusted_count=0
    for tail,group in itertools.groupby(cur,key=lambda r:r[3]):
        legs=list(group);trusted_count+=len(legs);ties=Counter(r[8] for r in legs)
        for p,n in zip(legs,legs[1:]):
            if p[5]!=ordkey and n[4]!=ordkey:continue
            plan=int((n[6]-p[7]).total_seconds()/60);actual=int((n[8]-p[9]).total_seconds()/60)
            flags=[p[5]!=n[4],ties[p[8]]>1 or ties[n[8]]>1,plan<=0,actual<=0,max(plan,actual)>1440,False,False]
            block=unknown.get(tail)
            if block is not None:flags[5]=True
            else:
                for ix,begin,end in [(anchors[0],p[6],n[6]),(anchors[1],p[8],n[8])]:
                    if begin>end:continue
                    poss=ix.get(tail,()); epoch=datetime.datetime(1970,1,1)
                    i=bisect_left(poss,(int((begin-epoch).total_seconds()),-1))
                    if i<len(poss) and poss[i][0]<=int((end-epoch).total_seconds()):
                        block=poss[i][1];flags[6]=True;break
            status=next((reason for fail,reason in zip(flags,CHECKS) if fail),'passed')
            blockkey=fkrefs[refs[block]] if block is not None else None
            output.append((int(p[0]),int(n[0]),'2025-03',n[1],status,plan,actual,actual-plan,blockkey,*map(int,flags)))
            expected_keys.append((p[1],int(p[2]),n[1],int(n[2])))
    print('Global trusted rows',trusted_count,'ORD candidates',len(output),flush=True)
    assert len(output)==len(set((r[0],r[1]) for r in output))
    passed=[r for r in output if r[4]=='passed']
    assert len(passed)==len(set(r[0] for r in passed))==len(set(r[1] for r in passed))
    return output,source_counts
