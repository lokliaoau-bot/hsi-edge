"""Offline-compatible scanner: python scan_cli.py --mode demo --out scan.csv"""
import argparse
from pathlib import Path
import json
import sys
from edge.scanner import scan_market

def main():
    p=argparse.ArgumentParser(); p.add_argument('--mode',choices=['demo','live'],default='demo'); p.add_argument('--refresh',action='store_true'); p.add_argument('--out',default='scan.csv'); a=p.parse_args()
    Path(a.out).parent.mkdir(parents=True,exist_ok=True)   # before the download, not after it
    try: result=scan_market(a.mode,refresh=a.refresh)
    except ValueError as e: print(f'扫描失败：{e}',file=sys.stderr); return 1
    result.ranking.to_csv(a.out,index=False,encoding='utf-8-sig')
    report={'mode':a.mode,'date':str(result.date.date()),'requested':len(result.requested),'covered':len(result.features),'source':result.source,'index_repairs':result.index_repairs,'official':result.official,'errors':result.errors}
    Path(a.out+'.quality.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(f'{a.mode.upper()} | {result.date.date()} | {len(result.features)}/{len(result.requested)} covered | {a.out}')
    return 2 if result.errors else 0
if __name__=='__main__': raise SystemExit(main())
