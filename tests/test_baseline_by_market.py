import importlib.util
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

from edge.calendar import sessions
from test_sig_scan import demo_scan

spec = importlib.util.spec_from_file_location('by_market', Path(__file__).resolve().parents[1] / 'qa' / 'baseline_by_market.py')
by_market = importlib.util.module_from_spec(spec)
spec.loader.exec_module(by_market)
DAYS = sessions('2020-01-02', '2023-12-29')


def test_states_of_plain_markets():
    line = np.linspace(100, 200, len(DAYS))
    for close, state in ((line, 'up'), (line[::-1], 'down'), (np.full(len(DAYS), 100.), 'sideways')):
        s = by_market.market_states(pd.Series(close, index=DAYS)).state
        assert set(s.iloc[219:]) == {state} and set(s.iloc[:219]) == {'unknown'}


def test_the_state_of_a_day_does_not_know_the_next_one():
    rng = np.random.default_rng(1)
    close = pd.Series(100 * np.exp(np.cumsum(.02 * rng.standard_normal(len(DAYS)))), index=DAYS)
    full = by_market.market_states(close)
    assert {'up', 'down', 'sideways'} <= set(full.state) and full.extreme.any() and not full.extreme.all()
    for i in (230, 500, 900):
        pd.testing.assert_series_equal(by_market.market_states(close.iloc[:i + 1]).iloc[-1], full.iloc[i])


def test_drawdown_counts_from_the_start_and_from_a_peak():
    def trades(*r): return pd.DataFrame(dict(exit_date=DAYS[:len(r)], ticker='S', net_r=r))
    assert by_market.drawdown(trades(-1., -1., 3., -.5)) == -2 and by_market.drawdown(trades(3., -1., -1., 5.)) == -2
    assert by_market.drawdown(trades(1., 2.)) == 0


def test_every_trade_is_in_exactly_one_state(monkeypatch, capsys):
    monkeypatch.setattr(by_market, 'scan_market', lambda mode: {'demo': demo_scan}[mode]())
    assert by_market.main(['--mode', 'demo']) == 0
    out = capsys.readouterr().out
    totals = [int(x.split()[1]) for x in out.splitlines() if x.startswith('合计')]
    assert sum(totals[:4]) == int(next(x for x in out.splitlines() if x.startswith('全部')).split()[1]) and '合成数据' in out


def test_without_a_finished_trade_it_says_so(capsys):
    """KeyError: 'signal_date', e.g. for one stock without a signal."""
    assert by_market.report(SimpleNamespace(features={}, signals={}), pd.Series(100., index=DAYS)).empty
    assert '没有做完的交易' in capsys.readouterr().out
