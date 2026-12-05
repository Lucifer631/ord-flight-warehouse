"""Reproducible, atomic T-100 month load with raw-row provenance and stable keys."""
from pathlib import Path
from zipfile import ZipFile
from collections import Counter,defaultdict
from decimal import Decimal
from datetime import datetime,timezone
import argparse,csv,hashlib,io,json,re,time
import pyodbc

import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'scripts'))
from common import settings,connection_string
CFG=settings()
CODE_ROOT=Path(__file__).resolve().parents[1]
ROOT=Path(CFG['t100_source'])
RESULTS=CODE_ROOT/'results'
RESULTS.mkdir(parents=True,exist_ok=True)
RULES='t100-month-v1'
pyodbc.pooling=False
CONNECTION=connection_string(CFG)
KEY_FIELDS=('YEAR','MONTH','AIRLINE_ID','UNIQUE_CARRIER_ENTITY','REGION','ORIGIN_AIRPORT_ID','DEST_AIRPORT_ID','AIRCRAFT_TYPE','AIRCRAFT_CONFIG','CLASS')
MEASURES={'departures_scheduled':'DEPARTURES_SCHEDULED','departures_performed':'DEPARTURES_PERFORMED','payload_lb':'PAYLOAD',
 'seats':'SEATS','passengers':'PASSENGERS','freight_lb':'FREIGHT','mail_lb':'MAIL','distance_miles':'DISTANCE','ramp_minutes':'RAMP_TO_RAMP','air_minutes':'AIR_TIME'}
FACT_COLUMNS=('business_key','source_month','record_no','source_file_key','batch_id','month_key','carrier_key','carrier_entity','carrier_region',
 'origin_airport_key','dest_airport_key','origin_airport_seq_id','dest_airport_seq_id','aircraft_type','aircraft_group','aircraft_config','service_class',*MEASURES,'quality_mask')
RAW_COLUMNS=('source_month','record_no','source_file_key','batch_id','row_sha256','business_key','raw_json')

def jdump(value):return json.dumps(value,ensure_ascii=False,separators=(',',':'))
def sha(value):return hashlib.sha256(value.encode('utf-8')).hexdigest()
def integer(value,field,row):
    d=Decimal(value)
    if not d.is_finite() or d!=d.to_integral_value():raise ValueError(f'Non-integer {field} at source row {row}: {value!r}')
    return int(d)
def lookup(name,numeric=False):
    with (ROOT/'data/raw'/f'lookup_{name}.csv').open(encoding='utf-8-sig',newline='') as f:
        return {(int(r['Code']) if numeric else r['Code']):r['Description'] for r in csv.DictReader(f)}

def read_source(month):
    manifest=json.loads((ROOT/'data/raw'/f't100_domestic_segment_{month}.manifest.json').read_text(encoding='utf-8'))
    archive=ROOT/'data/raw'/f't100_domestic_segment_{month}.zip'
    if hashlib.sha256(archive.read_bytes()).hexdigest()!=manifest['sha256']:raise ValueError('Archive SHA256 differs from download manifest')
    with ZipFile(archive) as z:
        if z.testzip():raise ValueError('ZIP CRC verification failed')
        with io.TextIOWrapper(z.open(manifest['csv_member']),encoding='utf-8-sig',newline='') as f:
            reader=csv.DictReader(f);rows=list(reader)
            assert set(reader.fieldnames)==set(manifest['fields'])
    if not rows:raise ValueError('Refuse an empty month replacement')
    aircraft=lookup('aircraft_type',True);classes=lookup('service_class');configs=lookup('aircraft_config',True)
    fact=[];raw=[];keys=set();carriers={};airports={};used_aircraft=set();quality=Counter();scope=Counter()
    for n,r in enumerate(rows,1):
        if None in r or any(v is None or not v.strip() for v in r.values()):raise ValueError(f'Missing or ragged field at row {n}')
        period=f"{int(r['YEAR']):04}-{int(r['MONTH']):02}"
        if period!=month:raise ValueError(f'Row {n} outside requested month')
        key=sha(jdump([r[k] for k in KEY_FIELDS]))
        if key in keys:raise ValueError(f'Duplicate business grain at row {n}')
        keys.add(key)
        metrics={k:integer(r[v],v,n) for k,v in MEASURES.items()}
        if any(v<0 for v in metrics.values()):raise ValueError(f'Negative metric at row {n}')
        dot=int(r['AIRLINE_ID']);carrier=(r['UNIQUE_CARRIER'],r['UNIQUE_CARRIER_NAME'])
        if dot in carriers and carriers[dot]!=carrier:raise ValueError(f'Ambiguous carrier metadata {dot}')
        carriers[dot]=carrier
        for prefix in ('ORIGIN','DEST'):
            airport=int(r[prefix+'_AIRPORT_ID'])
            attrs=(r[prefix],r[prefix+'_CITY_NAME'],r[prefix+'_STATE_ABR'],r[prefix+'_STATE_NM'])
            if airport in airports and airports[airport]!=attrs:raise ValueError(f'Ambiguous airport metadata {airport}')
            airports[airport]=attrs
        ac=int(r['AIRCRAFT_TYPE']);config=int(r['AIRCRAFT_CONFIG']);service=r['CLASS']
        if ac not in aircraft or config not in configs or service not in classes:raise ValueError(f'Unmapped official code at row {n}')
        used_aircraft.add(ac)
        flags={'zero_activity':all(metrics[k]==0 for k in ('departures_performed','seats','passengers','freight_lb','mail_lb')),
               'same_airport':r['ORIGIN_AIRPORT_ID']==r['DEST_AIRPORT_ID'], 'zero_distance':metrics['distance_miles']==0,
               'passengers_above_seats':metrics['passengers']>metrics['seats'],
               'passengers_without_departures':metrics['passengers']>0 and metrics['departures_performed']==0}
        mask=sum((1<<i) for i,v in enumerate(flags.values()) if v)
        quality.update(k for k,v in flags.items() if v)
        related=r['ORIGIN']=='ORD' or r['DEST']=='ORD'
        if related:scope['ord_all_rows']+=1
        if related and service=='F' and config in (1,3):
            scope['ord_scheduled_passenger_rows']+=1
            if flags['same_airport'] or flags['zero_distance']:scope['ord_invalid_route_rows']+=1
            else:scope['ord_valid_passenger_rows']+=1
        body=jdump(r)
        raw.append({'source_month':month,'record_no':n,'row_sha256':sha(body),'business_key':key,'raw_json':body})
        fact.append({'business_key':key,'source_month':month,'record_no':n,'month_key':int(month.replace('-','')),
          'carrier_key':dot,'carrier_entity':r['UNIQUE_CARRIER_ENTITY'],'carrier_region':r['REGION'],
          'origin_airport_key':int(r['ORIGIN_AIRPORT_ID']),'dest_airport_key':int(r['DEST_AIRPORT_ID']),
          'origin_airport_seq_id':int(r['ORIGIN_AIRPORT_SEQ_ID']),'dest_airport_seq_id':int(r['DEST_AIRPORT_SEQ_ID']),
          'aircraft_type':ac,'aircraft_group':int(r['AIRCRAFT_GROUP']),'aircraft_config':config,'service_class':service,
          **metrics,'quality_mask':mask})
    profile={'month':month,'source_rows':len(rows),'business_keys':len(keys),'fields':list(rows[0]),'quality_flags':dict(quality),
       'scope':dict(scope),'carriers':len(carriers),'airports':len(airports),'aircraft_types':len(used_aircraft),
       'class_configuration_counts':dict(Counter(r['CLASS']+'/'+r['AIRCRAFT_CONFIG'] for r in rows)),
       'source_totals':{k:sum(r[k] for r in fact) for k in MEASURES},'maximum_raw_json_characters':max(len(r['raw_json']) for r in raw)}
    return manifest,rows,raw,fact,carriers,airports,{k:aircraft[k] for k in used_aircraft},classes,configs,profile

def exec_script(c,path):
    for batch in re.split(r'^GO\s*$',path.read_text(encoding='utf-8-sig'),flags=re.M|re.I):
        if batch.strip():c.execute(batch)

def stage(c,table,columns,records,name):
    cols=','.join('['+x+']' for x in columns)
    c.execute(f'SELECT TOP(0) {cols} INTO {name} FROM {table}')
    values=[tuple(r[k] for k in columns) for r in records]
    cursor=c.cursor();cursor.fast_executemany=True
    sizes=[]
    for i,col in enumerate(columns):
        sample=[v[i] for v in values if v[i] is not None]
        if sample and isinstance(sample[0],str):sizes.append((pyodbc.SQL_WVARCHAR,max(1,max(len(v) for v in sample)),0))
        else:sizes.append((pyodbc.SQL_BIGINT,0,0))
    cursor.setinputsizes(sizes)
    query=f'INSERT INTO {name}({cols}) VALUES('+','.join('?' for _ in columns)+')'
    for start in range(0,len(values),1000):cursor.executemany(query,values[start:start+1000])
    cursor.close()

def upsert_dimensions(c,table,columns,records,key):
    name='#d_'+table.split('.')[-1]
    stage(c,table,columns,records,name)
    assignments=','.join(f't.[{col}]=s.[{col}]' for col in columns if col!=key)
    c.execute(f'UPDATE t SET {assignments} FROM {table} t JOIN {name} s ON t.[{key}]=s.[{key}]')
    cols=','.join('['+x+']' for x in columns)
    c.execute(f'INSERT INTO {table}({cols}) SELECT '+','.join('s.['+x+']' for x in columns)+f' FROM {name} s WHERE NOT EXISTS(SELECT 1 FROM {table} t WHERE t.[{key}]=s.[{key}])')

def snapshot(c,month):
    h=hashlib.sha256();counts={}
    queries={
      'raw':'SELECT record_no,row_sha256,business_key FROM ods.t100_segment_raw WHERE source_month=CONVERT(char(7),?) ORDER BY record_no OPTION(MAXDOP 1,MAX_GRANT_PERCENT=1)',
      'fact':'SELECT segment_key,'+','.join('['+k+']' for k in FACT_COLUMNS if k not in ('batch_id',))+ ' FROM dwd.fact_t100_segment WHERE source_month=CONVERT(char(7),?) ORDER BY business_key OPTION(MAXDOP 1,MAX_GRANT_PERCENT=1)',
      'monthly':'SELECT * FROM dws.t100_route_monthly WHERE month_key=? ORDER BY carrier_key,origin_airport_key,dest_airport_key,service_class,aircraft_config',
      'ontime_reference':'SELECT * FROM dws.t100_ontime_route_monthly WHERE month_key=? ORDER BY dot_id,origin_bts_airport_id,dest_bts_airport_id',
    }
    for name,sql in queries.items():
        count=0
        for row in c.execute(sql,month if name in ('raw','fact') else int(month.replace('-',''))):
            h.update(jdump([name,*row]).encode());h.update(b'\n');count+=1
        counts[name]=count
    return {'row_counts':counts,'business_snapshot_sha256':h.hexdigest()}

def load(month,fail=False):
    started=time.monotonic();result=read_source(month)
    manifest,source,raw,fact,carriers,airports,aircraft,classes,configs,profile=result
    print('Source verified:',len(source),'rows',flush=True)
    (RESULTS/f'profile_{month}.json').write_text(json.dumps(profile,ensure_ascii=False,indent=2),encoding='utf-8')
    c=pyodbc.connect(CONNECTION,autocommit=True,timeout=30);c.timeout=300;batch_id=None;locked=False
    try:
        marker=c.execute("SELECT CONVERT(nvarchar(200),value) FROM sys.extended_properties WHERE class=0 AND name='FlightDW.project'").fetchone()
        if not marker or marker[0]!='ORD-flight-warehouse-trial-v1':raise ValueError('Unrecognized database')
        lock=c.execute("SET NOCOUNT ON;DECLARE @r int;EXEC @r=sys.sp_getapplock @Resource='FlightDW:T100-loader-v1',@LockMode='Exclusive',@LockOwner='Session',@LockTimeout=0;SELECT @r").fetchone()[0]
        if lock<0:raise RuntimeError('Another T-100 load is already running')
        locked=True
        exec_script(c,CODE_ROOT/'tools/01_schema.sql');exec_script(c,CODE_ROOT/'tools/02_views.sql')
        batch_id=c.execute("INSERT ods.t100_load_batch(source_month,status,source_sha256,rules_version) OUTPUT INSERTED.batch_id VALUES(?,'running',?,?)",month,manifest['sha256'],RULES).fetchone()[0]
        before=snapshot(c,month)
        c.autocommit=False
        existing=c.execute('SELECT source_file_key FROM ods.t100_source_file WHERE archive_sha256=?',manifest['sha256']).fetchone()
        if existing:file_key=existing[0]
        else:
            file_key=c.execute('INSERT ods.t100_source_file(source_month,archive_path,csv_member,archive_sha256,archive_bytes,source_rows,downloaded_utc,landing_url) OUTPUT INSERTED.source_file_key VALUES(?,?,?,?,?,?,?,?)',
                month,manifest['archive'],manifest['csv_member'],manifest['sha256'],manifest['bytes'],len(source),manifest['downloaded_utc'],manifest['landing_url']).fetchone()[0]
        mk=int(month.replace('-',''));year,mon=map(int,month.split('-'))
        if not c.execute('SELECT 1 FROM dwd.dim_month WHERE month_key=?',mk).fetchone():
            c.execute('INSERT dwd.dim_month VALUES(?,?,?,?,?)',mk,month+'-01',year,mon,f'{year}年{mon:02}月')
        shared_carriers=dict(c.execute('SELECT dot_id,airline_key FROM dwd.dim_airline'))
        shared_airports=dict(c.execute('SELECT bts_airport_id,airport_key FROM dwd.dim_airport'))
        airport_codes = {}
        if c.execute("SELECT OBJECT_ID('dwd.ord_airport_code_alias')").fetchval() is not None:
            airport_codes = {
                (airport_id, source_code): canonical_code
                for airport_id, source_code, canonical_code in c.execute(
                    'SELECT bts_airport_id,source_code,canonical_code FROM dwd.ord_airport_code_alias '
                    'WHERE first_source_month<=?', month
                )
            }
        upsert_dimensions(c,'dwd.dim_t100_carrier',('carrier_key','unique_code','carrier_name','shared_airline_key'),
            [dict(zip(('carrier_key','unique_code','carrier_name','shared_airline_key'),(k,*v,shared_carriers.get(k)))) for k,v in carriers.items()],'carrier_key')
        upsert_dimensions(c,'dwd.dim_t100_airport',('airport_key','airport_code','city_name','state_code','state_name','shared_airport_key'),
            [dict(zip(('airport_key','airport_code','city_name','state_code','state_name','shared_airport_key'),
                      (k, airport_codes.get((k, code), code), city, state, state_name, shared_airports.get(k))))
             for k, (code, city, state, state_name) in airports.items()],'airport_key')
        for table,cols,values in [('aircraft',('aircraft_type','aircraft_name'),aircraft),('service',('service_class','service_description'),classes),('configuration',('configuration_code','configuration_description'),configs)]:
            upsert_dimensions(c,'dwd.dim_t100_'+table,cols,[dict(zip(cols,item)) for item in values.items()],cols[0])
        for records in (raw,fact):
            for r in records:r.update(source_file_key=file_key,batch_id=batch_id)
        stage(c,'ods.t100_segment_raw',RAW_COLUMNS,raw,'#raw')
        stage(c,'dwd.fact_t100_segment',FACT_COLUMNS,fact,'#fact')
        c.execute('CREATE UNIQUE CLUSTERED INDEX IX_stage_key ON #fact(business_key)')
        raw_set=','.join(f't.[{k}]=s.[{k}]' for k in RAW_COLUMNS if k not in ('source_month','record_no'))
        c.execute(f'UPDATE t SET {raw_set} FROM ods.t100_segment_raw t JOIN #raw s ON s.source_month=t.source_month AND s.record_no=t.record_no')
        c.execute('INSERT ods.t100_segment_raw('+','.join(RAW_COLUMNS)+') SELECT '+','.join('s.'+k for k in RAW_COLUMNS)+' FROM #raw s WHERE NOT EXISTS(SELECT 1 FROM ods.t100_segment_raw t WHERE t.source_month=s.source_month AND t.record_no=s.record_no)')
        fact_set=','.join(f't.[{k}]=s.[{k}]' for k in FACT_COLUMNS if k!='business_key')
        c.execute(f'UPDATE t SET {fact_set} FROM dwd.fact_t100_segment t JOIN #fact s ON s.business_key=t.business_key')
        c.execute('DELETE t FROM dwd.fact_t100_segment t WHERE t.source_month=? AND NOT EXISTS(SELECT 1 FROM #fact s WHERE s.business_key=t.business_key)',month)
        c.execute('INSERT dwd.fact_t100_segment('+','.join(FACT_COLUMNS)+') SELECT '+','.join('s.'+k for k in FACT_COLUMNS)+' FROM #fact s WHERE NOT EXISTS(SELECT 1 FROM dwd.fact_t100_segment t WHERE t.business_key=s.business_key)')
        c.execute('DELETE t FROM ods.t100_segment_raw t WHERE t.source_month=? AND NOT EXISTS(SELECT 1 FROM #raw s WHERE s.record_no=t.record_no)',month)
        c.execute('DELETE dws.t100_route_monthly WHERE month_key=?',mk)
        valid='origin_airport_key<>dest_airport_key AND distance_miles>0'
        aggregates=','.join(f'SUM(CASE WHEN {valid} THEN {x} ELSE CONVERT(bigint,0) END)' for x in ('departures_scheduled','departures_performed','seats','passengers','seats*CONVERT(bigint,distance_miles)','passengers*CONVERT(bigint,distance_miles)'))
        c.execute(f'''INSERT dws.t100_route_monthly
            SELECT month_key,carrier_key,origin_airport_key,dest_airport_key,service_class,aircraft_config,
             COUNT(*),SUM(CASE WHEN {valid} THEN 1 ELSE 0 END),{aggregates}
            FROM dwd.fact_t100_segment WHERE month_key=?
            GROUP BY month_key,carrier_key,origin_airport_key,dest_airport_key,service_class,aircraft_config''',mk)
        print('T-100 raw, dimensions, facts and monthly rollup staged. Building on-time reference...',flush=True)
        c.execute('DELETE dws.t100_ontime_route_monthly WHERE month_key=?',mk)
        c.execute('''INSERT dws.t100_ontime_route_monthly
            SELECT ?,l.dot_id,o.bts_airport_id,d.bts_airport_id,COUNT_BIG(*),
             SUM(CONVERT(bigint,1-CONVERT(int,f.is_cancelled))),SUM(CONVERT(bigint,f.is_cancelled)),SUM(CONVERT(bigint,f.is_diverted))
            FROM dwd.fact_flight f
            JOIN dwd.dim_airline l ON l.airline_key=f.airline_key
            JOIN dwd.dim_airport o ON o.airport_key=f.origin_airport_key
            JOIN dwd.dim_airport d ON d.airport_key=f.dest_airport_key
            WHERE f.source_month=CONVERT(char(7),?) AND (o.airport_code='ORD' OR d.airport_code='ORD')
            GROUP BY l.dot_id,o.bts_airport_id,d.bts_airport_id OPTION(MAXDOP 1)''',mk,month)
        # Every ODS row is read back and compared to the downloaded CSV before commit.
        actual=list(c.execute('SELECT record_no,raw_json FROM ods.t100_segment_raw WHERE source_month=CONVERT(char(7),?) ORDER BY record_no OPTION(MAXDOP 1,MAX_GRANT_PERCENT=1)',month))
        assert len(actual)==len(source)
        for (n,body),r in zip(actual,source):
            if json.loads(body)!=r:raise ValueError(f'ODS/source round-trip mismatch at row {n}')
        assert c.execute('SELECT COUNT(*) FROM dwd.fact_t100_segment WHERE source_month=?',month).fetchone()[0]==len(source)
        after=snapshot(c,month)
        if fail:raise RuntimeError('Intentional precommit failure for rollback verification')
        c.execute("UPDATE ods.t100_load_batch SET status='succeeded',finished_utc=SYSUTCDATETIME(),source_rows=?,fact_rows=?,route_rows=? WHERE batch_id=?",len(source),len(fact),after['row_counts']['monthly'],batch_id)
        c.commit();c.autocommit=True
        report={'batch_id':batch_id,'source_month':month,'status':'succeeded','rules_version':RULES,'elapsed_seconds':round(time.monotonic()-started,2),
            'source_sha256':manifest['sha256'],'ods_rows_compared_to_csv':len(actual),'before':before,'after':after,
            'stable_rerun':before==after if before['row_counts']['fact'] else None,'profile':profile}
        (RESULTS/f'load_batch_{batch_id}.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps({k:v for k,v in report.items() if k!='profile'},ensure_ascii=False,indent=2))
    except Exception as error:
        c.rollback();c.autocommit=True
        if batch_id is not None:
            c.execute("UPDATE ods.t100_load_batch SET status='failed',finished_utc=SYSUTCDATETIME(),error_message=? WHERE batch_id=?",str(error)[:2000],batch_id)
            report={'batch_id':batch_id,'source_month':month,'status':'failed','message':str(error),'before':before,'after_rollback':snapshot(c,month)}
            report['rollback_preserved_business_snapshot']=report['before']==report['after_rollback']
            (RESULTS/f'load_batch_{batch_id}.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        raise
    finally:
        if locked:
            try:c.execute("EXEC sys.sp_releaseapplock @Resource='FlightDW:T100-loader-v1',@LockOwner='Session'")
            finally:c.close()
        else:c.close()

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--month',default='2025-03');p.add_argument('--fail-before-commit',action='store_true')
    a=p.parse_args();load(a.month,a.fail_before_commit)
