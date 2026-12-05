"""Local configuration, bounded SQL connections and reproducible fingerprints."""
from pathlib import Path
from datetime import date, datetime
import hashlib, json, re
import pyodbc

ROOT=Path(__file__).resolve().parents[1]

def settings(path=None):
    p=Path(path) if path else ROOT/'config.local.json'
    if not p.exists():
        raise FileNotFoundError('Copy config.example.json to config.local.json and edit it first.')
    cfg=json.loads(p.read_text(encoding='utf-8-sig'))
    if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,62}',cfg['database']):
        raise ValueError('Invalid database name')
    for key in ('ontime_source','t100_source'):
        value=Path(cfg[key]);cfg[key]=str(value if value.is_absolute() else ROOT/value)
    return cfg

def connection_string(cfg, database=None):
    # Brace-quote ODBC values; credentials are never printed or committed.
    quote=lambda s:'{'+str(s).replace('}','}}')+'}'
    if not cfg.get('trusted_connection',True):
        raise ValueError('This release uses Windows authentication.')
    return ';'.join([f'DRIVER={quote(cfg["driver"])}',f'SERVER={quote(cfg["server"])}',
       f'DATABASE={quote(database or cfg["database"])}','Trusted_Connection=yes','Encrypt=yes',
       'TrustServerCertificate='+('yes' if cfg.get('trust_server_certificate',False) else 'no'),
       'APP=ORDCollaboration','UseFMTONLY=Yes'])

def connect(cfg,database=None,autocommit=True):
    c=pyodbc.connect(connection_string(cfg,database),autocommit=autocommit,timeout=15)
    c.timeout=300
    return c

def guard(c):
    marker=c.execute("SELECT CONVERT(nvarchar(200),value) FROM sys.extended_properties WHERE class=0 AND name='FlightDW.project'").fetchval()
    if marker!='ORD-flight-warehouse-trial-v1':raise ValueError('Not an ORD project database')

def write_json(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,default=str)+'\n',encoding='utf-8')

def digest_rows(rows):
    # Order independent multiset fingerprint, preserving duplicate multiplicity.
    digests=[hashlib.sha256(json.dumps(list(r),ensure_ascii=False,default=str,separators=(',',':')).encode()).digest() for r in rows]
    return {'rows':len(digests),'sha256':hashlib.sha256(b''.join(sorted(digests))).hexdigest()}

def query_digest(c,query,params=()):
    return digest_rows(c.execute(query,*params).fetchall())

def month_bounds(month):
    if not re.fullmatch(r'\d{4}-(0[1-9]|1[0-2])',month):raise ValueError('Month must be YYYY-MM')
    y,m=map(int,month.split('-'));start=date(y,m,1)
    end=date(y+1,1,1) if m==12 else date(y,m+1,1)
    return int(start.strftime('%Y%m%d')),int(end.strftime('%Y%m%d'))

def lock(c):
    code=c.execute("SET NOCOUNT ON; DECLARE @r int; EXEC @r=sys.sp_getapplock @Resource='ORDCollaboration.writer',@LockMode='Exclusive',@LockOwner='Transaction',@LockTimeout=1000; SELECT @r").fetchval()
    if code<0:raise RuntimeError('Another collaboration writer is running')

def script(c,path):
    for batch in re.split(r'(?im)^\s*GO\s*$',Path(path).read_text(encoding='utf-8-sig')):
        if batch.strip():c.execute(batch)
