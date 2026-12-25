"""qa/data_audit.py only runs on GitHub, against real sources: here it must at least run, and see a planted error."""
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from edge import data, scanner
from edge.calendar import last_completed, sessions
from edge.hkex import ReportUnavailable

PATH = Path(__file__).resolve().parents[1] / 'qa' / 'data_audit.py'


@pytest.mark.parametrize('emptied', [(), ('9988.HK',), 'all'])
def test_the_audit_runs_and_reports_a_planted_difference(monkeypatch, tmp_path, capsys, emptied):
    """`emptied`: stocks whose newest close Yahoo has blanked, as it does after midnight."""
    spec = importlib.util.spec_from_file_location('data_audit', PATH)
    audit = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(audit)
    stocks = data.universe()
    if emptied:                                                # all 95 once is enough
        stocks = stocks[stocks.ticker.isin(['0005.HK', '0700.HK', '9988.HK', '1088.HK', '0001.HK', '2318.HK'])]
        monkeypatch.setattr(data, 'universe', lambda: stocks)
        monkeypatch.setattr(scanner, 'universe', lambda: stocks)
    end = last_completed()
    idx = sessions(end - pd.Timedelta(days=170), end)

    def history(ticker, start, end, **_):
        rng = np.random.default_rng(int(''.join(filter(str.isdigit, ticker)) or 1))
        close = np.round(50 * np.exp(np.cumsum(rng.normal(0, .015, len(idx)))), 2)
        f = pd.DataFrame({'Open': close, 'High': close + .4, 'Low': close - .4, 'Close': close, 'Adj Close': close,
                          'Volume': 3e6 + np.arange(len(idx))}, index=idx)
        if ticker == '0700.HK':
            f.iloc[-5, 0] = f.High.iloc[-5] + .1               # an open outside the range
        return f.loc[start:pd.Timestamp(end) - pd.Timedelta(days=1)]

    def as_shown(ticker, **kw):
        f = history(ticker, **kw)
        if ticker != data.BENCHMARK and (emptied == 'all' or ticker in emptied):
            f.loc[idx[-1], ['Close', 'Adj Close']] = np.nan
        return f
    monkeypatch.setitem(sys.modules, 'yfinance', SimpleNamespace(
        Ticker=lambda t: SimpleNamespace(history=lambda **kw: as_shown(t, **kw))))
    monkeypatch.setattr(data, 'DB', tmp_path / 'prices.sqlite')
    monkeypatch.setattr(audit, 'PAUSE', 0)

    def quotes(day, codes):
        rows = {c: history(f'{c:04d}.HK', '2000-01-01', end + pd.Timedelta(days=1)).assign(before=lambda f: f.Close.shift()).loc[day] for c in codes}
        got = {c: dict(previous=r.before, close=r.Close, high=r.High, low=r.Low, volume=r.Volume, turnover=1.) for c, r in rows.items()}
        if day == idx[-2]:
            got[5]['close'] += .05
        return got
    monkeypatch.setattr(audit, 'stock_quotes', quotes)

    def offline(day, enough):
        raise ReportUnavailable('测试不联网')
    monkeypatch.setattr(audit, '_read', offline)
    if emptied:
        monkeypatch.setattr(scanner, 'stock_quotes', quotes)
        monkeypatch.setattr(scanner, 'hsi_close', lambda day: history(data.BENCHMARK, '2000-01-01', end + pd.Timedelta(days=1)).Close[day])
    monkeypatch.setattr(sys, 'argv', ['data_audit.py', '--recent', '3'])
    monkeypatch.setattr(audit, 'half_days', lambda: pd.DatetimeIndex([idx[-1]]))
    assert audit.main() == 0
    out = capsys.readouterr().out
    assert f'现在有成交量的 {len(stocks)} 只；以后会消失的信号：' in out and len(stocks) == (6 if emptied else 95)
    assert ('最新一天是官方日报补的' in out) == bool(emptied)
    if emptied == 'all':
        return
    assert "'开盘价不可信': 1" in out and ("'没有采用': 1" in out) == bool(emptied) and f'0700.HK {idx[-5].date()} 开盘' in out
    assert '不一致 1 处' in out and f'{idx[-2].date()} 0005.HK close' in out
