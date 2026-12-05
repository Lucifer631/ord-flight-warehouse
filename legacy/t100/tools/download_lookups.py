"""Save official code lookups used to decode aircraft type/configuration and service."""
from pathlib import Path
from zipfile import ZipFile
from datetime import datetime,timezone
import hashlib,io,json
from download_t100 import ROOT,session

LOOKUPS={
    'aircraft_type':'https://www.transtats.bts.gov/Download_Lookup.asp?Y11x72=Y_NVePeNSg_glcR',
    'aircraft_config':'https://www.transtats.bts.gov/Download_Lookup.asp?Y11x72=Y_NVePeNSg_PbaSVT',
    'service_class':'https://www.transtats.bts.gov/Download_Lookup.asp?Y11x72=Y_fReiVPR_PYNff',
}
def download():
    s=session();manifest=[]
    for name,url in LOOKUPS.items():
        p=ROOT/'data/raw'/f'lookup_{name}.csv'
        if not p.exists():
            response=s.get(url,timeout=60);response.raise_for_status()
            assert response.content.startswith(b'Code,Description'),f'Unexpected lookup response for {name}'
            p.write_bytes(response.content)
        print(name,p.read_bytes()[:180].decode('utf-8-sig'))
        manifest.append({'name':name,'url':url,'path':str(p),'sha256':hashlib.sha256(p.read_bytes()).hexdigest()})
    (ROOT/'data/raw/lookup_manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')

if __name__=='__main__':download()
