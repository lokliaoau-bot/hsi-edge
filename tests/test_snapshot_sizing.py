"""Regression checks for snapshot consistency and illustrative cash sizing."""
import json
import shutil
import sqlite3
import subprocess
import sys
import types
from pathlib import Path

import pandas as pd
import pytest

from edge import scanner
from edge.backtest import size_position
from edge.data import get_prices
from test_round3_claude import synthetic

ROOT = Path(__file__).resolve().parents[1]
OLD = '2026-12-10T18:00:00+08:00'
NEW = '2026-12-11T18:00:00+08:00'


def install_provider(monkeypatch, history):
    class Ticker:
        def __init__(self, ticker):
            self.ticker = ticker
        def history(self, **kwargs):
            return history(self.ticker, **kwargs)
    monkeypatch.setitem(sys.modules, 'yfinance', types.SimpleNamespace(Ticker=Ticker))


def raw(ticker, day):
    f = synthetic(ticker, end=day).rename(columns=str.title)
    return f.assign(**{'Adj Close': f.Close})


def test_earlier_request_cannot_slice_or_overwrite_newer_cache(monkeypatch, tmp_path):
    calls = []
    def history(ticker, **kw):
        calls.append(kw)
        return raw(ticker, '2026-12-11')
    install_provider(monkeypatch, history)
    db = tmp_path / 'c.sqlite'
    get_prices('0700.HK', 'live', now=NEW, db_path=db)
    for refresh in (False, True):
        with pytest.raises(ValueError, match='较新快照'):
            get_prices('0700.HK', 'live', refresh=refresh, now=OLD, db_path=db)
    assert len(calls) == 1
    with sqlite3.connect(db) as conn:
        assert conn.execute('SELECT MAX(date) FROM bars').fetchone()[0] == '2026-12-11'


def test_provider_future_rows_are_rejected_before_caching(monkeypatch, tmp_path):
    install_provider(monkeypatch, lambda t, **kw: raw(t, '2026-12-11'))
    db = tmp_path / 'c.sqlite'
    with pytest.raises(ValueError, match='拒绝混用'):
        get_prices('0700.HK', 'live', now=OLD, db_path=db)
    with sqlite3.connect(db) as conn:
        assert conn.execute('SELECT COUNT(*) FROM bars').fetchone()[0] == 0


def test_invalid_cached_adjustment_refetches(monkeypatch, tmp_path):
    calls = []
    def history(t, **kw):
        calls.append(kw)
        return raw(t, '2026-12-10')
    install_provider(monkeypatch, history)
    db = tmp_path / 'c.sqlite'
    first = get_prices('0700.HK', 'live', now=OLD, db_path=db)
    with sqlite3.connect(db) as conn:
        conn.execute('UPDATE bars SET adj_close=close*2 WHERE date=?', ('2026-12-10',))
    second = get_prices('0700.HK', 'live', now=OLD, db_path=db)
    assert len(calls) == 2
    pd.testing.assert_frame_equal(first, second)


def test_concurrent_newer_write_is_preserved(monkeypatch, tmp_path):
    db = tmp_path / 'c.sqlite'
    install_provider(monkeypatch, lambda t, **kw: raw(t, '2026-12-10'))
    get_prices('0700.HK', 'live', now=OLD, db_path=db)
    def history(t, **kw):
        with sqlite3.connect(db) as conn:
            conn.execute('INSERT INTO bars (ticker,date,open,high,low,close,volume,adj_close) VALUES (?,?,?,?,?,?,?,?)',
                         (t, '2026-12-11', 100., 101., 99., 100., 1000., 100.))
        return raw(t, '2026-12-10')
    install_provider(monkeypatch, history)
    with pytest.raises(ValueError, match='拒绝覆盖'):
        get_prices('0700.HK', 'live', refresh=True, now=OLD, db_path=db)
    with sqlite3.connect(db) as conn:
        assert conn.execute('SELECT MAX(date) FROM bars').fetchone()[0] == '2026-12-11'


def test_scan_uses_one_cutoff_for_all_default_loads(monkeypatch):
    seen = []
    def load(t, mode, refresh, *, now, **_):
        seen.append(now)
        return synthetic(t, end='2026-12-11')
    monkeypatch.setattr(scanner, 'get_prices', load)
    out = scanner.scan_market(mode='live', tickers=['0700.HK', '9988.HK'])
    assert len(seen) == 3 and all(t == seen[0] for t in seen)
    assert seen[0].tzinfo is not None and len(out.features) == 2


def test_live_scan_refuses_later_stock_snapshot():
    def load(t, *a):
        return synthetic(t, end='2026-12-11' if t == '^HSI' else '2026-12-14')
    out = scanner.scan_market(mode='live', tickers=['0700.HK'], loader=load)
    assert out.stale == ['0700.HK'] and not out.features


@pytest.mark.parametrize('entry,stop', [(100., 95.), (100., 105.)])
def test_size_respects_fill_risk_budget(entry, stop):
    equity, fraction, lot, fee_bps, slip_bps = 100000., .003, 10, 15., 10.
    n = size_position(equity, entry, stop, fraction, lot, fee_bps=fee_bps, slippage_bps=slip_bps)
    side = 1 if stop < entry else -1
    e = entry * (1 + side*slip_bps/10000)
    x = stop * (1 - side*slip_bps/10000)
    loss = side*(e-x) + (e+x)*fee_bps/10000
    assert n > 0 and n % lot == 0
    assert n*loss <= equity*fraction
    assert n*max(entry,e) <= equity
    assert (n+lot)*loss > equity*fraction or (n+lot)*max(entry,e) > equity


def test_size_notional_cap_includes_adverse_long_fill():
    assert size_position(10000.,100.,98.,.1,slippage_bps=10.) == 99


@pytest.mark.parametrize('overrides', [
    {'lot': 1.5}, {'lot': 0}, {'slippage_bps': 10000.},
    {'entry': float('nan')}, {'equity': None}, {'risk_fraction': 1.1}
])
def test_size_invalid_inputs_return_zero(overrides):
    args = dict(equity=100000.,entry=100.,stop=95.,risk_fraction=.003,lot=1)
    args.update(overrides)
    assert size_position(**args) == 0


def test_mobile_and_python_sizing_parity():
    node = shutil.which('node')
    if node is None:
        pytest.skip('Node is optional outside GitHub CI')
    html = (ROOT/'web'/'mobile.html').read_text(encoding='utf-8')
    src = html[html.index('function positionEstimate('):html.index('function sizer(')]
    cases = [[100000,.003,100,95,10,15,10],
             [100000,.003,100,105,10,15,10],
             [10000,.1,100,98,1,0,10],
             [10000,.003,100,95,100,15,10],
             [10000,.003,100,95,1.5,15,10],
             [10000,.003,100,95,1,15,10000]]
    script = src + '\nconsole.log(JSON.stringify(' + json.dumps(cases) + '.map(a=>positionEstimate(...a)?.units??0)));'
    out = subprocess.run([node,'-e',script],capture_output=True,text=True,check=True,timeout=10)
    expected = [size_position(e,p,x,r,l,fee_bps=f,slippage_bps=s) for e,r,p,x,l,f,s in cases]
    assert json.loads(out.stdout) == expected
