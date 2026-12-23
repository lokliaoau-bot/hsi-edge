"""Code review 2026-12-14: the phone app must show the most recent signals, on both sides."""
import json
import shutil
import subprocess

import pandas as pd
import pytest

import build_site
from edge.data import demo
from edge.strategy import Config, features, signals


def demo_signals(ticker):
    f = features(demo(ticker), demo('^HSI'), Config())
    return f, signals(f, Config())


def test_signals_are_in_date_order_long_before_short():
    for t in ('0005.HK', '0700.HK', '9988.HK'):
        _, s = demo_signals(t)
        assert s.date.is_monotonic_increasing
        assert list(s.index) == list(range(len(s)))
        key = list(zip(s.date, s.side))
        assert key == sorted(key)                       # 'LONG' < 'SHORT' on the same date


def test_stock_page_gets_the_30_most_recent_signals():
    # Before the fix signals() listed every LONG row and then every SHORT row, so tail(30) could hide
    # every recent LONG (buy) setup behind older SHORT rows. On the demo data that hit 42 of 95 stocks.
    hit = 0
    for t in ('0005.HK', '0700.HK', '9988.HK', '1299.HK', '0388.HK', '0941.HK'):
        f, s = demo_signals(t)
        shown = build_site.stock_payload(f, s)['signals']
        newest = s.sort_values(['date', 'side'], kind='stable').tail(30)
        assert [(r['date'], r['side']) for r in shown] == \
            [(str(d.date()), side) for d, side in zip(newest.date, newest.side)]
        hit += int((s.side == 'LONG').any() and (s.side == 'SHORT').sum() >= 30)
    assert hit                                          # at least one stock exercises the old failure


def node(script):
    exe = shutil.which('node')
    if not exe:
        pytest.skip('node not installed')
    r = subprocess.run([exe, '-e', script], capture_output=True, encoding='utf-8', timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


STUB = r'''
const out={};
function h(tag,attrs,...kids){return {tag,attrs:attrs||{},kids:kids.flat(Infinity).filter(k=>k!=null)}}
const text=n=>n==null?'':typeof n!=='object'?String(n):(n.kids||[]).map(text).join('');
const els={};const $=id=>els[id]||(els[id]={id,className:'',value:''});
const put=(b,...k)=>{out[b.id]=k.map(text).join('|')};
const term=(l)=>h('span',{},l);const fmt=(v,d=2)=>v==null?'—':Number(v).toFixed(d);
const pct=(v,d=1)=>v==null?'—':(v*100).toFixed(d)+'%';const sgn=(v,d=2)=>v==null?'—':(v>0?'+':'')+Number(v).toFixed(d);
const TIP={score:'',short:''};const STATE={READY:'技术条件满足',WATCH:'观察中',NO_SETUP:'无形态'};const SIDE={LONG:'做多',SHORT:'做空'};
const nameOf=r=>r.name||r.code;const planIsDated=()=>true;const drawChart=()=>{};const sizer=()=>{};
const S={ticker:null};
'''


def page_fn(name, until):
    html = build_site.TEMPLATE.read_text(encoding='utf-8')
    return html[html.index(f'function {name}()'):html.index(f'function {until}(')]


def row(ticker, side, state, score):
    return dict(ticker=ticker, code=ticker[:4], name=ticker, sector='金融', side=side, state=state, score=score,
                close=10.0, rs20=0.01, rs60=0.02, stop=9.5, target=11.5, stop_pct=0.05, break_date='2026-12-01',
                gates=[] if state == 'READY' else ['quiet'], board_lot=100, short_designated='Y')


def test_headline_counts_stocks_not_rows():
    rank = [row('1111.HK', 'LONG', 'WATCH', 60), row('1111.HK', 'SHORT', 'WATCH', 55),   # one stock, two sides
            row('2222.HK', 'LONG', 'READY', 100), row('2222.HK', 'SHORT', 'WATCH', 40)]  # READY, not also "watched"
    D = dict(rank=rank, research={}, meta=dict(mode='live', data_date='2026-12-11'),
             quality=dict(covered=2, requested=2, errors={}, upcoming_half_days=[]))
    got = node(STUB + f'const D={json.dumps(D, ensure_ascii=False)};\n' + page_fn('headline', 'chips')
               + "\nheadline();console.log(out.headline)")
    assert '1 只技术条件全部满足' in got and '（做多 1、做空 0）' in got and '，1 只在观察。' in got


def test_stock_page_shows_both_sides_of_one_stock():
    rank = [row('2222.HK', 'LONG', 'READY', 100), row('2222.HK', 'SHORT', 'WATCH', 40)]
    st = dict(bars=dict(c=[10.0], raw=[10.0], d=['2026-12-11']), signals=[], est_recent=[])
    D = dict(rank=rank, stocks={'2222.HK': st}, gates_zh={'quiet': '回调时没有缩量'},
             meta=dict(mode='live', data_date='2026-12-11', snapshot=dict(next_session='2026-12-12')),
             quality=dict(errors={}))
    got = node(STUB + f'const D={json.dumps(D, ensure_ascii=False)};S.ticker="2222.HK";\n'
               + page_fn('stock', 'positionEstimate') + "\nstock();console.log(out.setup)")
    assert '做多' in got and '做空' in got and '技术条件满足' in got and '观察中' in got
    assert got.index('做多') < got.index('做空')        # READY first
