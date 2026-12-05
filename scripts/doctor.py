"""Read-only environment and source checks; never print connection strings."""
import importlib,sys,json
from pathlib import Path
from common import settings,connect,guard,ROOT,write_json

def doctor():
    cfg=settings();result={'python':sys.version,'modules':{}}
    for name in ('pyodbc','pandas','pyarrow','tzdata','tzfpy'):
        try:m=importlib.import_module(name);result['modules'][name]=getattr(m,'__version__','installed')
        except ImportError:result['modules'][name]='missing'
    with connect(cfg) as c:
        guard(c);result['server_version']=c.execute("SELECT CONVERT(varchar(100),SERVERPROPERTY('ProductVersion'))").fetchval()
        result['database']=cfg['database'];result['loaded_months']=[r[0] for r in c.execute('SELECT DISTINCT source_month FROM dwd.fact_flight')]
    result['source_files']={m:{'legs':(Path(cfg['ontime_source'])/f'data/staging/legs_{m}.parquet').exists(),'t100':(Path(cfg['t100_source'])/f'data/raw/t100_domestic_segment_{m}.zip').exists()} for m in cfg['months']}
    write_json(ROOT/'results/environment.json',result);print(json.dumps(result,indent=2))
    return result

if __name__=='__main__':doctor()
