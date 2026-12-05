"""COPY_ONLY backup + restore into an explicitly separate development database."""
from pathlib import Path
import argparse
from common import settings,connect,ROOT,write_json

def clone(cfg,source,backup_dir):
    if source==cfg['database']:raise ValueError('Source and destination must differ')
    if not source.replace('_','').isalnum():raise ValueError('Invalid source database')
    dest=cfg['database'];folder=Path(backup_dir);folder.mkdir(parents=True,exist_ok=True)
    backup=folder/(source+'_collaboration.bak')
    with connect(cfg,'master') as c:
        if c.execute('SELECT DB_ID(?)',dest).fetchval():raise ValueError('Destination exists; refusing overwrite')
        files=list(c.execute(f'SELECT name,type FROM [{source}].sys.database_files'))
        data,logs=c.execute("SELECT CONVERT(nvarchar(4000),SERVERPROPERTY('InstanceDefaultDataPath')),CONVERT(nvarchar(4000),SERVERPROPERTY('InstanceDefaultLogPath'))").fetchone()
        def lit(v):return "N'"+str(v).replace("'","''")+"'"
        q=f'BACKUP DATABASE [{source}] TO DISK={lit(backup)} WITH COPY_ONLY, COMPRESSION, CHECKSUM, INIT'
        cur=c.cursor().execute(q)
        while cur.nextset():pass
        cur=c.cursor().execute(f'RESTORE VERIFYONLY FROM DISK={lit(backup)} WITH CHECKSUM')
        while cur.nextset():pass
        moves=[]
        for i,(logical,kind) in enumerate(files):
            target=Path(logs if kind else data)/(dest+f'_{i}'+('.ldf' if kind else '.mdf'))
            moves.append(f'MOVE {lit(logical)} TO {lit(target)}')
        cur=c.cursor().execute(f'RESTORE DATABASE [{dest}] FROM DISK={lit(backup)} WITH '+','.join(moves)+',RECOVERY,CHECKSUM')
        while cur.nextset():pass
    write_json(ROOT/'results/clone.json',{'source':source,'destination':dest,'backup':str(backup),'copy_only':True,'verifyonly':True})
    print('Development clone restored:',dest)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',default='FlightDW_ORD');p.add_argument('--backup-dir',default=str(ROOT/'handoff'))
    a=p.parse_args();clone(settings(),a.source,a.backup_dir)
