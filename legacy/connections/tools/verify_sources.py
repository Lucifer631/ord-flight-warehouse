"""Independent window adjacency, event totals, and original ZIP record verification."""
from extend_months import *
import pyarrow as pa
import pyarrow.compute as pc
from zoneinfo import ZoneInfo
from decimal import Decimal
import zipfile,io

def verify():
    c=pyodbc.connect(CS,autocommit=True)
    tables=[];event=defaultdict(lambda:[0]*7);status=defaultdict(Counter)
    tz=ZoneInfo('America/Chicago')
    def integer(v):return None if v is None or str(v).strip()=='' else int(Decimal(str(v)))
    def add(r,date,hour,direction,delay):
        if date is None or not datetime.date(2025,2,1)<=date<=datetime.date(2025,4,30):return
        key=(int(date.strftime('%Y%m%d')),r['DOT_ID_Reporting_Airline'],hour,direction)
        arr=event[key];cancel=integer(r['Cancelled'])==1;div=integer(r['Diverted'])==1
        arr[0]+=1;arr[1]+=int(not cancel and not div and delay is not None)
        arr[2]+=int(not cancel and not div and delay is not None and delay>=15)
        arr[3]+=delay or 0 if not cancel and not div else 0
        arr[4]+=int(cancel);arr[5]+=int(div);arr[6]+=int(r['time_status']=='trusted')
    for month in ['2025-02','2025-03','2025-04']:
        pf=pq.ParquetFile(STAGE/f'legs_{month}.parquet')
        for b in pf.iter_batches(batch_size=65536):
            t=pa.Table.from_batches([b])
            trusted=t.filter(pc.and_(pc.equal(t['time_status'],'trusted'),pc.not_equal(t['Tail_Number'],'')))
            tables.append(trusted.select(['source_month','record_no','Tail_Number','actual_departure_utc','Origin','Dest']))
            for st,n in zip(*[x.to_pylist() for x in pc.value_counts(t['time_status']).flatten()]):status[month][st]+=n
            ordrows=t.filter(pc.or_(pc.equal(t['Origin'],'ORD'),pc.equal(t['Dest'],'ORD'))).to_pylist()
            for r in ordrows:
                service=datetime.date.fromisoformat(r['FlightDate'][:10])
                if r['Origin']=='ORD':
                    dep=service+datetime.timedelta(days=r['CRSDepTime']=='2400')
                    add(r,dep,int(r['CRSDepTime'][:2])%24,'离港',integer(r['DepDelay']))
                if r['Dest']=='ORD':
                    a=r['scheduled_arrival_utc'];dep=r['scheduled_departure_utc'] or r['blocker_scheduled_departure_utc']
                    hhmm=r['CRSArrTime'];elapsed=integer(r['CRSElapsedTime'])
                    if a is None and dep is not None and elapsed is not None and elapsed>0 and len(hhmm)==4 and hhmm.isdigit():
                        possible=dep+datetime.timedelta(minutes=elapsed);local=possible.astimezone(tz)
                        target=(int(hhmm[:2])*60+int(hhmm[2:]))%1440
                        diff=abs((local.hour*60+local.minute)-target)
                        if min(diff,1440-diff)<=5:a=possible
                    arrival=a.astimezone(tz).date() if a is not None else None
                    add(r,arrival,int(hhmm[:2])%24 if arrival else None,'到港',integer(r['ArrDelay']))
    alltrusted=pa.concat_tables(tables);del tables
    ordered=alltrusted.take(pc.sort_indices(alltrusted,sort_keys=[('Tail_Number','ascending'),('actual_departure_utc','ascending'),('source_month','ascending'),('record_no','ascending')]))
    keys=set();prev=None
    for batch in ordered.to_batches(max_chunksize=65536):
        for r in batch.to_pylist():
            if prev and prev['Tail_Number']==r['Tail_Number'] and (prev['Dest']=='ORD' or r['Origin']=='ORD'):
                keys.add((prev['source_month'],prev['record_no'],r['source_month'],r['record_no']))
            prev=r
    sqlkeys=set(tuple(r) for r in c.execute('SELECT p.source_month,p.record_no,n.source_month,n.record_no FROM dwd.ord_report_connection_v3 q JOIN dwd.fact_flight p ON p.flight_key=q.prev_flight_key JOIN dwd.fact_flight n ON n.flight_key=q.next_flight_key'+HINT))
    assert keys==sqlkeys,('adjacency',len(keys-sqlkeys),len(sqlkeys-keys))
    airlines={int(k):str(dot) for k,dot in c.execute('SELECT airline_key,dot_id FROM dwd.dim_airline')}
    metrics=['FlightCount','DelaySampleCount','DelayedCount','DelaySum','CancelledCount','DivertedCount','TrustedCount']
    actual={(r['DateKey'],airlines[r['AirlineKey']],r['Hour'],r['Direction']):[r[k] for k in metrics] for r in rows(c,'SELECT * FROM ads.ord_v3_operations')}
    diff=[{'key':k,'source':event.get(k),'warehouse':actual.get(k)} for k in set(event)|set(actual) if event.get(k)!=actual.get(k)]
    dump('independent_operations_differences.json',diff)
    assert not diff,('independent events',len(diff))
    # Verify every cross-month source row directly against the original archive, all 21 input fields.
    requested=defaultdict(set)
    for m,p,nm,n in sqlkeys:
        if m!=nm:requested[m].add(p);requested[nm].add(n)
    cross_record_count=sum(map(len,requested.values()))
    for r in rows(c,"SELECT NextSourceMonth,MIN(NextRecordNo) N,MIN(PrevRecordNo) P FROM ads.ord_v3_connections GROUP BY NextSourceMonth"):
        requested[r['NextSourceMonth']].add(r['N'])
    source_audit=[];verified=0
    for source in rows(c,'SELECT source_month,archive_path,csv_member,sha256,source_rows FROM ods.source_file'):
        month=source['source_month'];path=Path(source['archive_path'])
        digest=hashlib.file_digest(path.open('rb'),'sha256').hexdigest();assert digest==source['sha256']
        wanted=requested[month];n=0
        with zipfile.ZipFile(path) as z, z.open(source['csv_member']) as raw:
            for n,r in enumerate(csv.DictReader(io.TextIOWrapper(raw,encoding='utf-8-sig')),1):
                if n not in wanted:continue
                sql=c.cursor().execute('SELECT * FROM ods.flight_raw WHERE source_month=CONVERT(char(7),?) AND record_no=?',month,n)
                data=dict(zip([col[0] for col in sql.description],sql.fetchone()))
                for name,value in data.items():
                    if name in r:assert (value or '')==r[name],(month,n,name,value,r[name])
                verified+=1
        assert n==source['source_rows']
        source_audit.append({'month':month,'rows':n,'sha256':digest,'verified_records_including_samples':len(wanted)})
    bad_owner=c.execute("SELECT COUNT(*) FROM dwd.ord_report_connection_v3 q JOIN dwd.fact_flight n ON n.flight_key=q.next_flight_key WHERE q.owner_month<>n.source_month OR q.owner_month<>STUFF(LEFT(CONVERT(varchar(8),n.departure_date_key),6),5,0,'-')"+HINT).fetchval();assert bad_owner==0
    nulltrace=c.execute('SELECT COUNT(*) FROM ads.ord_v3_connections WHERE PrevArchive IS NULL OR NextArchive IS NULL OR PrevMember IS NULL OR NextMember IS NULL OR PrevRecordNo IS NULL OR NextRecordNo IS NULL OR PrevSHA256 IS NULL OR NextSHA256 IS NULL').fetchval();assert nulltrace==0
    result={'independent_arrow_adjacency_exact_match':True,'candidate_keys':len(keys),'independent_event_aggregate_exact_match':True,'aggregate_groups':len(actual),'all_cross_month_original_records_verified':cross_record_count,'total_original_records_verified_including_samples':verified,'source_archives':source_audit,'wrong_month_ownership':bad_owner,'missing_trace_fields':nulltrace,'source_time_status_counts':status,'csv_row_convention':'record_no starts at 1 for first data record; physical CSV line = record_no + 1 (one header, no embedded newlines in sampled fields).'}
    dump('independent_source_verification.json',result);print(json.dumps(result,ensure_ascii=False,default=dict,indent=2))

if __name__=='__main__':verify()
