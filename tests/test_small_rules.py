"""Small rules that no other test would miss: each one was broken on purpose (qa/mutate.py) and every test still passed."""
import inspect
import sqlite3
import sys
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from edge import data, hkex, journal
from edge.backtest import entry_range, metrics, simulate, size_position
from edge.calendar import journal_window, last_completed, sessions, snapshot_window
from edge.data import demo
from edge.research import COSTS, verdict
from edge.scanner import scan_market
from edge.strategy import Config, repair_volume_defects
from test_edge import sample
from test_hsi_close import DAY, REPORT
from test_ops_journal import CANDIDATE, add, inp


@pytest.mark.parametrize('field, allowed, refused', [
    ('breakout_window', [2], [1]), ('max_age', [3], [2]), ('volume_multiple', [.01], [0., -1.]), ('pullback_volume_ratio', [.01, 1.], [0., 1.01]),
    ('zone_atr', [.01], [0.]), ('min_score', [0, 100], [-1, 101]), ('min_stop_pct', [.001, .06], [0., .0601]), ('max_stop_pct', [.015, .99], [.0149, 1.]),
    ('min_turnover', [0.], [-1.]), ('risk_fraction', [.0001, 1.], [0., 1.01]), ('reward_r', [.1], [0.])])
def test_each_setting_has_its_range(field, allowed, refused):
    for value in allowed:
        assert getattr(Config(**{field: value}), field) == value
    for value in refused:
        with pytest.raises(ValueError, match='Invalid strategy configuration'):
            Config(**{field: value})


def result(*net_r):
    return pd.DataFrame(dict(net_r=list(net_r)))


def test_the_summary_of_one_stock_is_right():
    got = metrics(result(3., -1., -1., 0., 2.))
    assert (got['trades'], got['win_rate'], got['mean_r'], got['profit_factor']) == (5, .4, pytest.approx(.6), 2.5)       # a zero is not a win
    assert metrics(result(1., 2.))['profit_factor'] is None                                                              # no loss: no ratio
    assert [metrics(result(*[1.] * n))['small_sample'] for n in (29, 30)] == [True, False]
    assert metrics(result())['win_rate'] is None


def test_of_two_signals_on_one_day_the_better_score_is_taken():
    f, s = sample()
    both = pd.concat([s.assign(score=80), s.assign(side='SHORT', stop=103., score=90)])
    for order in (both, both.iloc[::-1]):
        log = simulate(f, order, horizon=3).attrs['audit']
        assert list(zip(log.side, log.reason)) == [('SHORT', 'TIME'), ('LONG', 'OVERLAP')]


def test_a_signal_without_a_day_or_a_side_is_not_traded():
    f, s = sample()
    for wrong, cal in ((s.assign(side='HOLD'), None), (s.assign(date=pd.Timestamp('2026-01-04')), None), (s.assign(date=pd.NaT), None), (s, f.index)):
        frame = f.drop(f.index[0]) if cal is not None else f                                    # a session without a bar of this stock
        out = simulate(frame, wrong, session_index=cal)
        assert out.empty and out.attrs['audit'].reason.tolist() == ['INVALID_SIGNAL']


@pytest.mark.parametrize('average', [np.nan, 0., -1., np.inf])
def test_an_average_that_is_no_price_leaves_the_trade_unresolved(average):
    f, s = sample()
    f['ma10'] = 90.
    f.loc[f.index[2], 'ma10'] = average
    out = simulate(f, s, horizon=4, exit_rule='ma10')
    assert out.empty and out.attrs['unsettled']['reason'] == 'INVALID_TREND_MA' and out.attrs['unsettled']['date'] == f.index[2]


def test_the_sizing_default_is_the_registered_risk():
    assert size_position(1_000_000, 100, 90) == int(1_000_000 * Config().risk_fraction / 10) == 300


def test_costs_left_out_of_a_call_are_the_registered_ones():
    for call in (simulate, entry_range):
        given = inspect.signature(call).parameters
        assert {k: v for k, v in COSTS.items() if k in given} == {k: given[k].default for k in COSTS if k in given}


def test_a_calendar_that_repeats_or_goes_back_is_refused():
    f, s = sample()
    for index in (f.index[[0, 1, 1, 2]], f.index[::-1]):
        with pytest.raises(ValueError, match='Invalid session index'):
            simulate(f, s, session_index=index)


def test_only_a_flat_bar_without_any_trade_is_repaired():
    f = demo('0700.HK').iloc[:40].astype(float)
    flat = f.copy()
    flat.iloc[-1, :4] = f.close.iloc[-1]
    for volume, repaired in ((0., True), (1., False)):
        flat.iloc[-1, 4] = volume
        assert repair_volume_defects(flat).est_bar.iloc[-1] == repaired
    flat.iloc[-1, 4] = 0.
    flat.iloc[-21:-1, 4] = 0.                                    # moved, but never a share: there is no usual volume to estimate from
    assert not repair_volume_defects(flat).est_bar.any()


# ---------- the scan ----------

def short_scan(ticker, bars, bench=None):
    return scan_market(tickers=[ticker], loader=lambda t, *a: (demo(t).iloc[-bars:] if t == ticker else demo(t) if bench is None else demo(t).iloc[-bench:]))


def test_a_newly_listed_stock_is_called_new_not_incomplete():
    assert short_scan('0700.HK', 64).errors == {'0700.HK': '历史不足（64 根日线，至少需要 65 根）'}
    assert short_scan('0700.HK', 65).errors == {}


def test_a_suspended_stock_is_named_with_its_days():
    full = demo('0700.HK').astype(float)

    def without_trade(*days):
        f = full.copy()
        f.iloc[list(days), 4] = 0
        return scan_market(tickers=['0700.HK'], loader=lambda t, *a: f if t == '0700.HK' else demo(t)).errors.get('0700.HK')
    date = lambda i: str(full.index[i].date())
    assert without_trade(-1) == f'{date(-1)} 成交量为 0（疑似停牌）'
    assert without_trade(-70, -40, -7) == f'近 61 个交易日有 2 天零成交（疑似停牌）：{date(-40)}、{date(-7)}'     # 70 days ago is over
    assert without_trade(-62) is None and without_trade(-61) == f'近 61 个交易日有 1 天零成交（疑似停牌）：{date(-61)}'


def test_a_scan_needs_an_index_history_and_a_stock():
    with pytest.raises(ValueError, match='Benchmark history insufficient'):
        short_scan('0700.HK', 200, bench=60)
    with pytest.raises(ValueError, match='没有选择股票'):
        scan_market(tickers=[], loader=lambda t, *a: demo(t))


def test_the_reason_names_at_most_five_missing_days():
    full = demo('0700.HK')
    scan = scan_market(tickers=['0700.HK'], loader=lambda t, *a: full.drop(full.index[-30:-23]) if t == '0700.HK' else demo(t))
    assert scan.errors['0700.HK'] == '近 61 个交易日缺 7 天行情（数据源漏数据，不代表走弱）：' + '、'.join(str(d.date()) for d in full.index[-30:-25])


# ---------- prices ----------

def test_the_tests_themselves_stay_offline():
    yf, requests = pytest.importorskip('yfinance'), pytest.importorskip('requests')
    with pytest.raises(requests.exceptions.ProxyError, match='127.0.0.1'):
        requests.get('https://www.hkex.com.hk/', timeout=5)
    with pytest.raises(Exception, match='over proxy 127.0.0.1'):
        yf.Ticker('0700.HK').history(period='5d', raise_errors=True, timeout=5)


def test_an_unknown_mode_never_gives_prices(tmp_path):
    for read in (lambda: data.get_prices('0700.HK', 'Live', db_path=tmp_path / 'p.sqlite'), lambda: data.get_history('0700.HK', '2026-01-05', mode='test')):
        with pytest.raises(ValueError, match='Unknown data mode'):
            read()


def test_a_review_month_that_starts_on_a_saturday():
    """March 2025: the first Friday is the 7th, so the review took effect on Monday the 10th, not on the 3rd."""
    assert str(data.next_review('2024-12-09').date()) == '2025-03-10'


def test_a_stock_without_one_usable_row_is_reported_as_such(monkeypatch):
    days = sessions('2020-01-02', '2020-03-31')
    empty = pd.DataFrame(np.nan, index=days, columns=['Open', 'High', 'Low', 'Close', 'Adj Close', 'Volume'])
    monkeypatch.setitem(sys.modules, 'yfinance', SimpleNamespace(Ticker=lambda t: SimpleNamespace(history=lambda **kw: empty.copy())))
    with pytest.raises(data.StaleDataError, match='以前没有可用行情'):
        data.long_history('0700.HK', '2020-03-31', '2020-01-01')


def test_the_hourly_close_asks_for_the_day_itself(monkeypatch):
    """Yahoo leaves out the day named as the end: asking until `day` would never return `day`."""
    day, asked = pd.Timestamp('2026-12-15'), {}
    days = sessions('2026-12-01', day)

    def history(start, end, **_):
        asked.update(start=pd.Timestamp(start), end=pd.Timestamp(end))
        shown = days[(days >= asked['start']) & (days < asked['end'])]
        return pd.DataFrame(dict(Close=22000. + shown.day), index=(shown + pd.Timedelta(hours=15.5)).tz_localize('Asia/Hong_Kong'))
    monkeypatch.setitem(sys.modules, 'yfinance', SimpleNamespace(Ticker=lambda t: SimpleNamespace(history=history)))
    known = pd.Series(22000. + days[:-1].day, index=days[:-1])
    assert data._hourly_close(day, known) == 22015. and asked['start'] <= day - pd.Timedelta(days=7)      # a week, even over a holiday


def test_research_does_not_read_a_cache_on_another_price_basis(monkeypatch, tmp_path):
    f = demo('0700.HK').iloc[:80].round(2)
    asked = []

    def history(**_):
        asked.append(1)
        return f.assign(**{'Adj Close': f.close})
    monkeypatch.setitem(sys.modules, 'yfinance', SimpleNamespace(Ticker=lambda t: SimpleNamespace(history=history)))
    db, end = tmp_path / 'p.sqlite', f.index[-1]
    data.get_prices('0700.HK', 'live', now=f'{end.date()}T18:00:00+08:00', db_path=db)
    data.get_history('0700.HK', end, db_path=db)
    assert len(asked) == 1                                             # the same basis: nothing is downloaded again
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE cache_metadata SET basis='unadjusted'")
    data.get_history('0700.HK', end, db_path=db)
    assert len(asked) == 2


def test_an_empty_row_of_a_cancelled_day_is_dropped_whatever_its_volume_says(monkeypatch):
    days = sessions('2026-12-14', '2026-12-18')
    monkeypatch.setattr(data, 'unplanned', lambda: [days[2]])
    for volume, kept in ((0., 4), (np.nan, 4), (5., 5)):
        raw = pd.DataFrame(dict(close=100., volume=[1., 1., volume, 1., 1.]), index=days)
        assert len(data._opened(raw)) == kept


@pytest.mark.parametrize('line', ['0.00 0.00 22332.37 -22332.37 -100.000', '22126.36 22126.36 0.00 +22126.36 +100.000', '0.00 0.00 0.00 +0.00 +0.000'])
def test_an_index_level_of_zero_is_a_contradiction(line):
    text = REPORT.replace('22056.41 22126.36 22332.37   -206.01  -0.922', line)
    with pytest.raises(hkex.ReportMismatch):
        hkex._parse_close(text, DAY)


# ---------- the calendar and the journal ----------

def test_a_day_the_exchange_is_closed_has_no_window():
    for window, words in ((journal_window, 'Journal date'), (snapshot_window, 'Snapshot date')):
        for closed in ('2026-12-12', '2026-12-25'):
            with pytest.raises(ValueError, match=words):
                window(closed)


def test_a_clock_without_a_time_zone_is_refused():
    with pytest.raises(ValueError, match='timezone-aware'):
        last_completed('2026-12-11 18:00')


def test_a_period_that_ends_before_it_starts_has_no_sessions():
    assert len(sessions('2026-12-11', '2026-12-10')) == 0 and len(sessions('2026-12-11', '2026-12-11')) == 1


def test_a_damaged_journal_does_not_say_when_the_last_page_was_built(tmp_path):
    add(tmp_path)
    assert journal.last_built(tmp_path, '2026-12-16') == '2026-12-15' and journal.last_built(tmp_path, '2026-12-15') is None
    path = tmp_path / 'runs.csv'
    path.write_bytes(path.read_bytes()[:-1])
    assert journal.last_built(tmp_path, '2026-12-16') is None


# ---------- the sentence about the track record ----------

def stat(n=100, mean=-.2, t=-1.):
    return dict(n=n, mean=mean, t=t, clusters=20, win_rate=.3)


@pytest.mark.parametrize('all_, gap, level, title', [
    (stat(t=-2.), stat(mean=-.1), 'bad', '过去不赚钱'), (stat(t=-1.99), stat(mean=-.1), 'none', '看不出靠得住'),
    (stat(), stat(mean=-.1, t=-2.), 'bad', '还不如随便挑日子'), (stat(), stat(mean=-.1, t=-1.99), 'none', '看不出靠得住'),
    (stat(mean=.2, t=2.), stat(mean=.1, t=2.), 'good', '过去赚钱，但仍可能是巧合'), (stat(mean=.2, t=1.99), stat(mean=.1, t=2.), 'mixed', '比随便挑日子好，但没可靠地赚到钱'),
    (stat(mean=.2, t=2.), stat(mean=.1, t=1.99), 'none', '看不出靠得住'), (stat(mean=.2, t=3.), stat(n=29, mean=.1, t=3.), 'none', '还不能判断'),
    (stat(t=-2.), {}, 'bad', '过去不赚钱'), (stat(t=-1.99), {}, 'none', '还不能判断'), (stat(n=29), {}, 'none', '次数太少，还不能判断'), (stat(n=30), {}, 'none', '还不能判断'),
    ({}, {}, 'none', '还没有成绩'), (dict(n=0), {}, 'none', '还没有成绩')])
def test_the_verdict_changes_exactly_at_its_thresholds(all_, gap, level, title):
    got = verdict({'all': all_, 'signal_minus_random': gap})
    assert (got['level'], got['title']) == (level, title) and '随机' in got['text'] + '随机' * (not gap)


@pytest.mark.parametrize('broken', [dict(n=0, mean=.1, t=None), dict(n=0, mean=None, t=2.), dict(n=100, mean=None, t=2.), dict(n=100, mean=True, t=2.), dict(n=100, mean='.1', t=2.),
                                    dict(n=100, mean=np.inf, t=2.), dict(n=100, mean=.1, t=np.nan), dict(n=100, mean=.1, t=-2.), dict(n=100, mean=-.1, t=2.), dict(n=-1), dict(n=True, mean=.1, t=2.), dict(n=99.5, mean=.1, t=2.)])
def test_numbers_that_cannot_be_true_get_no_verdict(broken):
    good = stat(mean=.2, t=3.)
    for all_, gap in ((broken, {}), (good, broken)):
        assert verdict({'all': all_, 'signal_minus_random': gap})['title'] == '统计有问题，先不判断'
    assert verdict({'all': good, 'signal_minus_random': stat(n=101, mean=.1, t=3.)})['title'] == '统计有问题，先不判断'      # more pairs than trades
    assert verdict({'all': good, 'signal_minus_random': good, 'unresolved': -1})['title'] == '统计有问题，先不判断'


def test_an_open_result_forbids_only_a_favourable_verdict():
    good, bad = stat(mean=.2, t=3.), stat(t=-3.)
    assert verdict({'all': good, 'signal_minus_random': good, 'unresolved': 1})['title'] == '还不能判断'
    assert verdict({'all': bad, 'signal_minus_random': bad, 'unresolved': 1})['title'] == '过去不赚钱'


def test_one_stock_cannot_be_recorded_twice_on_a_side(tmp_path):
    day = inp()
    for more, fine in ((dict(CANDIDATE, ticker='0001.HK', side='SHORT'), True), (dict(CANDIDATE, ticker='0001.HK', score=71), False)):
        data_ = dict(day, candidates=[*day['candidates'], more])
        folder = tmp_path / str(fine)
        if fine:
            assert journal.append(data_, folder, now=pd.Timestamp(day['built_utc']).to_pydatetime()) == 'recorded'
        else:
            with pytest.raises(ValueError, match='duplicate journal candidate'):
                journal.append(data_, folder, now=pd.Timestamp(day['built_utc']).to_pydatetime())
            assert not (folder / 'signals.csv').exists()


def test_the_plain_sentence_names_the_right_comparison():
    says = lambda all_, gap: verdict({'all': all_, 'signal_minus_random': gap})['plain']
    assert says(stat(t=-3.), stat(mean=-.1, t=-2.5)).endswith('照着做过 100 次，每 100 次约有 30 次赚钱。要是每次最多准备亏 1,000 港元，算上手续费平均每次亏 200 港元，还不如随便挑日子进场。')
    assert says(stat(t=-3.), stat(mean=-.1)).endswith('平均每次亏 200 港元，和随便挑日子进场没有可靠差别。')
    assert '平均每次赚 200 港元' in says(stat(mean=.2, t=3.), stat(mean=.1, t=3.)) and '也比随便挑日子进场好' in says(stat(mean=.2, t=3.), stat(mean=.1, t=3.))
