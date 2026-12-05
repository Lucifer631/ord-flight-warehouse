"""Numbered migrations with immutable checksums and transactional application."""
import hashlib,argparse
from common import settings,connect,guard,ROOT,lock,script

def migrate():
    with connect(settings(),autocommit=False) as c:
        guard(c);lock(c)
        c.execute("IF OBJECT_ID('ods.collab_schema_version') IS NULL CREATE TABLE ods.collab_schema_version(name varchar(200) PRIMARY KEY,sha256 char(64) NOT NULL,applied_utc datetime2 NOT NULL DEFAULT SYSUTCDATETIME())")
        for path in sorted((ROOT/'sql/migrations').glob('*.sql')):
            raw=path.read_bytes()
            checksum=hashlib.sha256(raw.replace(b'\r\n',b'\n')).hexdigest()
            old=c.execute('SELECT sha256 FROM ods.collab_schema_version WHERE name=?',path.name).fetchval()
            if old:
                if old!=checksum:
                    if old!=hashlib.sha256(raw).hexdigest():raise ValueError('Applied migration was edited: '+path.name)
                    c.execute('UPDATE ods.collab_schema_version SET sha256=? WHERE name=?',checksum,path.name)
                print('Already applied:',path.name);continue
            script(c,path);c.execute('INSERT ods.collab_schema_version(name,sha256) VALUES(?,?)',path.name,checksum)
            print('Applied:',path.name,flush=True)
        c.commit()

if __name__=='__main__':migrate()
