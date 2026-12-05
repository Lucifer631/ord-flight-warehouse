"""Load one T100 source month, then publish that month (separate transactions)."""
import sys,argparse
from pathlib import Path
from common import ROOT,settings,month_bounds
sys.path.insert(0,str(ROOT/'legacy/t100/tools'))
from load_t100 import load
from refresh_month import refresh

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--month',required=True);a=p.parse_args();month_bounds(a.month)
    load(a.month)
    refresh([a.month])
