"""Download the official monthly T-100 Domestic Segment (All Carriers) export."""
from pathlib import Path
from html.parser import HTMLParser
from urllib.parse import urljoin
from datetime import datetime, timezone
import argparse
import hashlib
import io
import json
import re
import zipfile
import requests

import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'scripts'))
from common import settings,connection_string
CFG=settings()
CODE_ROOT=Path(__file__).resolve().parents[1]
ROOT=Path(CFG['t100_source'])
URL='https://www.transtats.bts.gov/DL_SelectFields.aspx?QO_fu146_anzr=&gnoyr_VQ=GEE'

class Form(HTMLParser):
    def __init__(self):
        super().__init__();self.hidden={};self.fields=[]
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=='input' and a.get('type')=='hidden' and a.get('name'):
            self.hidden[a['name']]=a.get('value','')
        if tag=='input' and a.get('type')=='checkbox' and a.get('name','').isupper():
            self.fields.append(a['name'])

def session():
    s=requests.Session()
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r'Software\Microsoft\Windows\CurrentVersion\Internet Settings') as k:
            enabled=winreg.QueryValueEx(k,'ProxyEnable')[0]
            proxy=winreg.QueryValueEx(k,'ProxyServer')[0]
        if enabled and proxy and '=' not in proxy:
            s.trust_env=False;s.proxies={'http':'http://'+proxy,'https':'http://'+proxy}
    except (ImportError,FileNotFoundError,OSError):
        pass
    s.headers['User-Agent']='Mozilla/5.0 (compatible; coursework-data-download/1.0)'
    return s

def download(year,month):
    target=ROOT/'data/raw'/f't100_domestic_segment_{year}-{month:02}.zip'
    if target.exists():
        with zipfile.ZipFile(target) as z: assert z.testzip() is None
        print('Verified existing download:',target);return
    s=session();r=s.get(URL,timeout=60);r.raise_for_status()
    form=Form();form.feed(r.text)
    assert {'SEATS','PASSENGERS','AIRLINE_ID','CLASS'} <= set(form.fields), 'Unexpected official export form'
    (ROOT/'results/download_page.html').write_text(r.text,encoding='utf-8')
    data=dict(form.hidden)
    data.update({'cboGeography':'All','cboYear':str(year),'cboPeriod':str(month),'btnDownload':'Download','chkAllVars':'on'})
    data.update({field:'on' for field in form.fields})
    response=s.post(URL,data=data,headers={'Referer':URL},timeout=180)
    response.raise_for_status()
    content=response.content
    final_url=response.url
    if not zipfile.is_zipfile(io.BytesIO(content)):
        (ROOT/'results/download_response.html').write_text(response.text,encoding='utf-8')
        links=re.findall(r'(?:href|location(?:\.href)?)\s*=\s*[\'"]([^\'"<>]+\.zip(?:\?[^\'"<>]*)?)[\'"]',response.text,re.I)
        links=list(dict.fromkeys(urljoin(response.url,u) for u in links))
        if len(links)!=1:
            raise RuntimeError(f'Expected one official ZIP link; found {links}; inspect results/download_response.html')
        final_url=links[0]
        response=s.get(final_url,timeout=180);response.raise_for_status();content=response.content
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        assert z.testzip() is None
        members=[i for i in z.infolist() if i.filename.lower().endswith('.csv')]
        assert len(members)==1
        member=members[0]
        header=z.read(member).splitlines()[0].decode('utf-8-sig')
        assert 'SEATS' in header and 'PASSENGERS' in header
    target.write_bytes(content)
    manifest={'dataset':'T-100 Domestic Segment (All Carriers)','table_code':'GEE','year':year,'month':month,
              'geography':'All','fields':form.fields,'landing_url':URL,'download_url':final_url,
              'downloaded_utc':datetime.now(timezone.utc).isoformat(),'archive':str(target),'bytes':len(content),
              'sha256':hashlib.sha256(content).hexdigest(),'csv_member':member.filename,'csv_bytes':member.file_size,'csv_crc32':f'{member.CRC:08x}'}
    (ROOT/'data/raw'/f't100_domestic_segment_{year}-{month:02}.manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(manifest,ensure_ascii=False,indent=2))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--year',type=int,default=2025);p.add_argument('--month',type=int,default=3)
    args=p.parse_args();download(args.year,args.month)
