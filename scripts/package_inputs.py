"""Create an explicitly separate input handoff archive, never add data to Git."""
from zipfile import ZipFile,ZIP_STORED
from pathlib import Path
from common import ROOT,settings,write_json
import hashlib

def package():
    cfg=settings();target=ROOT/'handoff/输入数据交接包.zip';items=[]
    with ZipFile(target,'w',compression=ZIP_STORED,allowZip64=True) as z:
        for key,name in (('ontime_source','ontime'),('t100_source','t100')):
            source=Path(cfg[key])/'data'
            for p in sorted(source.rglob('*')):
                if p.is_file() and '__pycache__' not in p.parts:
                    member='data/'+name+'/data/'+p.relative_to(source).as_posix()
                    z.write(p,member);items.append({'path':member,'bytes':p.stat().st_size})
    write_json(ROOT/'handoff/input_manifest.json',{'files':items,'archive_bytes':target.stat().st_size})
    print('Input archive bytes:',target.stat().st_size)

if __name__=='__main__':package()
