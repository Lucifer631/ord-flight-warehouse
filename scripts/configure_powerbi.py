"""Sync all checked-in Power Query SQL targets with the local project config."""
import re
from common import ROOT,settings

def configure():
    cfg=settings();count=0
    def m_quote(value):return '"'+value.replace('"','""')+'"'
    for p in (ROOT/'powerbi').rglob('*.tmdl'):
        s=p.read_text(encoding='utf-8-sig')
        updated,n=re.subn(r'Sql\.Database\("(?:[^"\n]|"")*",\s*"(?:[^"\n]|"")*"',lambda m:'Sql.Database('+m_quote(cfg['server'])+', '+m_quote(cfg['database']),s)
        if n:p.write_text(updated,encoding='utf-8');count+=n
    if count!=9:raise ValueError(f'Expected 9 SQL partitions, found {count}; inspect new model tables.')
    print('Configured SQL partitions:',count)

if __name__=='__main__':configure()
