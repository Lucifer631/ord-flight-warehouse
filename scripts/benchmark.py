"""Five deterministic workloads; warm-cache medians, IO and result fingerprints."""
import argparse,json,statistics,time,re
from common import settings,connect,guard,ROOT,write_json,digest_rows

QUERIES={
 'departures':"""SELECT departure_date_key,airline_key,COUNT_BIG(*) flights,
 SUM(CONVERT(bigint,is_cancelled)) cancelled,SUM(CONVERT(bigint,COALESCE(dep_delay_minutes,0))) delay_sum
 FROM dwd.fact_flight WHERE origin_airport_key=(SELECT airport_key FROM dwd.dim_airport WHERE airport_code='ORD')
 AND departure_date_key BETWEEN 20250301 AND 20250331 GROUP BY departure_date_key,airline_key""",
 'arrivals':"""SELECT arrival_date_key,airline_key,COUNT_BIG(*) flights,
 SUM(CONVERT(bigint,is_cancelled)) cancelled,SUM(CONVERT(bigint,COALESCE(arr_delay_minutes,0))) delay_sum
 FROM dwd.fact_flight WHERE dest_airport_key=(SELECT airport_key FROM dwd.dim_airport WHERE airport_code='ORD')
 AND arrival_date_key BETWEEN 20250301 AND 20250331 GROUP BY arrival_date_key,airline_key""",
 'tail_trace':"""SELECT source_month,record_no,flight_key,origin_airport_key,dest_airport_key,actual_departure_utc
 FROM dwd.fact_flight WHERE tail_number=(SELECT TOP(1) TailNumber FROM dws.ord_v3_connections
 WHERE Status='passed' ORDER BY PairID) AND actual_departure_utc>='2025-03-01' AND actual_departure_utc<'2025-04-01'""",
 'connection_filter':"""SELECT owner_month,status,COUNT_BIG(*) candidates,SUM(CONVERT(bigint,actual_turn_minutes)) actual_minutes
 FROM dwd.ord_report_connection_v3 WHERE owner_month='2025-03' AND status='passed' GROUP BY owner_month,status""",
 'capacity':"""SELECT MonthKey,CarrierKey,Direction,SUM(PerformedDepartures) flights
 FROM dws.t100_v2_report_routes WHERE MonthKey=202503 GROUP BY MonthKey,CarrierKey,Direction"""
}
QUERIES={name:q+' OPTION(MAXDOP 1,MAX_GRANT_PERCENT=1,LOOP JOIN)' for name,q in QUERIES.items()}

def run(label,repeats=3,sample_flights=None):
    if not re.fullmatch(r'[a-zA-Z0-9_-]+',label):raise ValueError('Invalid label')
    cfg=settings();result={'database':cfg['database'],'cache':'one warmup, then repeated execution; no cache clearing','repeats':repeats,'sample_flights':sample_flights,'queries':{}}
    with connect(cfg) as c:
        guard(c);result['version']=c.execute('SELECT @@VERSION').fetchval()
        for name,q in QUERIES.items():
            if sample_flights and name in ('departures','arrivals','tail_trace'):
                first=c.execute("SELECT TOP(1) flight_key FROM dwd.fact_flight WHERE source_month='2025-03' ORDER BY record_no").fetchval()
                q=q.replace(' WHERE ',f' WHERE flight_key BETWEEN {int(first)} AND {int(first)+sample_flights-1} AND ',1)
            cursor=c.cursor();cursor.execute('SET STATISTICS IO ON; SET NOCOUNT ON; '+q).fetchall();cursor.close()
            times=[];fingerprint=None;reads=[];messages=[]
            for _ in range(repeats):
                start=time.perf_counter();cur=c.cursor().execute(q);rows=cur.fetchall();times.append((time.perf_counter()-start)*1000)
                found=digest_rows(rows)
                if fingerprint is not None and found!=fingerprint:raise AssertionError('Unstable query result: '+name)
                fingerprint=found
                msgs=[str(x[1]) for x in cur.messages]
                while cur.nextset():
                    if cur.description:cur.fetchall()
                    msgs.extend(str(x[1]) for x in cur.messages)
                msgs.extend(str(x[1]) for x in cur.messages)
                messages=list(dict.fromkeys(msgs));msgs=messages
                cur.close()
                values=[int(n) for msg in msgs for n in re.findall(r'(?<!physical )(?<!lob )(?:logical reads|逻辑读取)\s*(\d+)',msg,re.I)]
                reads.append(sum(values) if values else None)
            result['queries'][name]={'median_ms':round(statistics.median(times),3),'samples_ms':times,'logical_reads':reads,'fingerprint':fingerprint,'io_messages':messages,'sql':q}
            print(name,round(statistics.median(times),2),'ms',flush=True)
    if label!='before' and (ROOT/'results/benchmark_before.json').exists():
        before=json.loads((ROOT/'results/benchmark_before.json').read_text(encoding='utf-8'))
        if before.get('sample_flights')!=sample_flights:raise ValueError('Benchmark scopes differ')
        for name,item in result['queries'].items():
            old=before['queries'][name]
            if old['fingerprint']!=item['fingerprint']:raise AssertionError('Changed business result: '+name)
            item['speedup']=round(old['median_ms']/item['median_ms'],2)
    write_json(ROOT/f'results/benchmark_{label}.json',result)
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('label');p.add_argument('--repeats',type=int,default=3);p.add_argument('--sample-flights',type=int)
    a=p.parse_args();run(a.label,a.repeats,a.sample_flights)
