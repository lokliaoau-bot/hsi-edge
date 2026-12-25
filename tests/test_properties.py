"""Rules that must hold for any prices, any order of runs and any moment, tried on many made-up cases.

hypothesis is needed for these tests only. It is not in requirements-lock.txt, so they are skipped in the daily deploy
and wherever it is not installed; the cases are the same on every run."""
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

pytest.importorskip('hypothesis', reason='only needed for tests: pip install hypothesis')
from hypothesis import given, settings, strategies as st  # noqa: E402

from edge import journal  # noqa: E402
from edge.backtest import simulate  # noqa: E402
from edge.calendar import calendar, half_days, journal_window, last_completed, sessions, snapshot_window  # noqa: E402
from edge.data import adjust_dividends  # noqa: E402
from edge.strategy import Config, clean, features_from_closes, repair_volume_defects, signals  # noqa: E402

many = lambda n: settings(max_examples=n, deadline=None, derandomize=True, database=None)
OHLC = ['open', 'high', 'low', 'close']
seeds = st.integers(0, 2**32 - 1)
WIDE = Config(min_stop_pct=1e-6, max_stop_pct=.9, reward_r=2)


def bars(seed, n=30, vol=3.):
    """Daily bars in steps of 1/64, so that adding, subtracting and halving them is exact. Some days have no trade."""
    rng = np.random.default_rng(seed)
    step = lambda x: np.round(x * 64) / 64
    c = step(100 + np.clip(np.cumsum(rng.normal(0, vol / 2, n)), -25, 25))
    o = step(c + rng.normal(0, vol / 2, n))
    f = pd.DataFrame(dict(open=o, high=np.maximum(o, c) + step(rng.exponential(vol / 3, n)),
                          low=np.minimum(o, c) - step(rng.exponential(vol / 3, n)), close=c,
                          volume=rng.integers(1, 9, n) * 1e6), index=sessions('2025-02-03', '2025-06-30')[:n])
    f.loc[rng.random(n) < .05, 'volume'] = 0
    return f


def orders(f, seed, n):
    rng = np.random.default_rng([seed, 1])
    at = np.sort(rng.choice(len(f), n, replace=False))
    side = rng.choice(['LONG', 'SHORT'], n)
    stop = f.close.to_numpy()[at] - np.where(side == 'LONG', 1, -1) * rng.integers(16, 480, n) / 64
    return pd.DataFrame(dict(date=f.index[at], side=side, score=80, state='READY', close=f.close.to_numpy()[at], stop=stop))


@many(300)
@given(seeds, st.integers(1, 25), st.integers(1, 8), st.floats(0, 60), st.floats(0, 60), st.floats(0, .3), st.sampled_from([1., 2., 3., 5.]))
def test_every_trade_can_be_paid_out_from_its_own_day(seed, horizon, n, fee, slip, carry, reward):
    f = bars(seed)
    cfg = Config(min_stop_pct=.002, max_stop_pct=.12, reward_r=reward)
    out = simulate(f, orders(f, seed, n), cfg, horizon, fee_bps=fee, slippage_bps=slip, annual_carry=carry)
    free = pd.Timestamp.min
    for t in out.itertuples():
        side, entered, left = 1 if t.side == 'LONG' else -1, f.loc[t.entry_date], f.loc[t.exit_date]
        assert t.entry_date == f.index[f.index > t.signal_date][0] and free < t.entry_date <= t.exit_date   # one position at a time
        free = t.exit_date
        assert side * (t.entry - entered.open) >= 0                                       # never in at a better price than the open
        quote = t.exit / (1 - side * slip / 10000)
        best, worst = (left.high, left.low) if side == 1 else (left.low, left.high)
        assert side * (quote - best) <= 1e-9 and (side * (quote - worst) >= -1e-9 or t.reason == 'TARGET')   # an opening beyond the target pays only the target
        held = f.index.get_loc(t.exit_date) - f.index.get_loc(t.entry_date) + 1
        assert held <= horizon or t.reason in ('DEFERRED_TIME', 'STOP_GAP', 'TARGET') and f.volume[t.entry_date:t.exit_date].iloc[horizon - 1] == 0
        # Money: buy or borrow so many shares that the stop costs 1,000, pay fees and interest, count what is left.
        shares = 1000 / abs(t.entry - t.stop)
        paid, got = shares * t.entry, shares * t.exit
        left_over = side * (got - paid) - (paid + got) * fee / 10000 - paid * carry * ((t.exit_date - t.entry_date).days + 1) / 365
        assert left_over == pytest.approx(1000 * t.net_r, abs=1e-6) and left_over / paid == pytest.approx(t.net_return, abs=1e-9)
        if t.reason == 'STOP':
            assert t.net_r <= -1 + 1e-9
    log = out.attrs['audit']
    assert len(log) == n and log.status.eq('CLOSED').sum() == len(out) and log.status.eq('UNRESOLVED').sum() <= 1


@many(200)
@given(seeds, st.integers(1, 25), st.integers(1, 8), st.sampled_from(['fixed', 'ma10']))
def test_mirrored_prices_give_the_mirrored_trades(seed, horizon, n, rule):
    """What a long does on some prices, a short does on the same prices turned upside down."""
    f = bars(seed)
    sig = orders(f, seed, n)
    f['ma10'] = np.round(f.close.rolling(10, min_periods=1).mean() * 64) / 64 + 1 / 128      # never exactly on a close
    g, other = f.copy(), sig.copy()
    g[['open', 'high', 'low', 'close', 'ma10']] = 256 - f[['open', 'low', 'high', 'close', 'ma10']].to_numpy()
    other[['close', 'stop']] = 256 - sig[['close', 'stop']]
    other['side'] = sig.side.map({'LONG': 'SHORT', 'SHORT': 'LONG'})
    free = dict(fee_bps=0., slippage_bps=0., annual_carry=0., max_gap_pct=.9, exit_rule=rule)
    a, b = simulate(f, sig, WIDE, horizon, **free), simulate(g, other, WIDE, horizon, **free)
    same = ['signal_date', 'status', 'reason', 'entry_date']
    pd.testing.assert_frame_equal(a.attrs['audit'][same], b.attrs['audit'][same])
    np.testing.assert_allclose(a.net_r.astype(float), b.net_r.astype(float), rtol=1e-12, atol=1e-12)
    np.testing.assert_array_equal(a.exit.astype(float), 256 - b.exit.astype(float))
    assert list(a.exit_date) == list(b.exit_date)


def yahoo(seed, n=170):
    """Raw rows as Yahoo sends them: prices in cents, a dividend, a day without volume, a few suspended or broken ones."""
    rng = np.random.default_rng(seed)
    c = 40 * np.exp(np.cumsum(rng.normal(.0005, .016, n)))
    o = c * np.exp(rng.normal(0, .006, n))
    f = pd.DataFrame(dict(open=o, high=np.maximum(o, c) * (1 + rng.exponential(.006, n)), low=np.minimum(o, c) * (1 - rng.exponential(.006, n)),
                          close=c), index=sessions('2025-01-02', '2026-06-30')[:n]).round(2)
    f['volume'] = rng.integers(500, 6000, n) * 1024. * np.where(rng.random(n) < .1, 3, 1)
    flat = rng.choice(np.arange(30, n), 3, replace=False)
    f.loc[f.index[flat], ['open', 'high', 'low']] = np.tile(f.close.to_numpy()[flat, None], 3)
    f.loc[f.index[flat], 'volume'] = 0
    f['adj close'] = f.close * np.where(f.index < f.index[rng.integers(5, n)], 1 - rng.uniform(0, .04), 1.)
    return f


BENCH = pd.Series(20000. + 100 * np.sin(np.arange(400)), index=sessions('2025-01-02', '2026-08-31')[:400])
LOOSE = Config(volume_multiple=1.1, pullback_volume_ratio=1., zone_atr=2., min_score=30, min_stop_pct=.002, max_stop_pct=.3)


@many(60)
@given(seeds, st.sampled_from([2, 4, 1 / 2]), st.sampled_from([Config(), LOOSE]))
def test_a_share_split_changes_no_signal(seed, parts, cfg):
    """Twice as many shares at half the price is the same company: the same days, sides, states, scores and percentages."""
    raw = yahoo(seed)
    split = raw.copy()
    split[[*OHLC, 'adj close']] /= parts
    split['volume'] *= parts
    # Yahoo's rounding to 0.0001 is a real (tiny) difference between the two; leave it out to compare the rules alone.
    with pytest.MonkeyPatch.context() as m:
        m.setattr('edge.data.PRICE_DECIMALS', 12)
        one, two = adjust_dividends(raw), adjust_dividends(split)
    np.testing.assert_allclose(two[OHLC] * parts, one[OHLC], rtol=1e-9)
    f, g = features_from_closes(one, BENCH, cfg), features_from_closes(one.assign(**{c: one[c] / parts for c in [*OHLC, 'close_raw']}, volume=one.volume * parts), BENCH, cfg)
    a, b = signals(f, cfg), signals(g, cfg)
    price = ['close', 'stop', 'anchor', 'target']
    pd.testing.assert_frame_equal(a.drop(columns=price), b.drop(columns=price), check_exact=True)
    np.testing.assert_array_equal(a[price].astype(float), b[price].astype(float) * parts)


@many(100)
@given(seeds)
def test_adjusting_and_repairing_keep_what_is_known(seed):
    raw = yahoo(seed)
    f = clean(adjust_dividends(raw))
    assert f.index.equals(raw.index) and (f.close_raw == raw.close).all()
    np.testing.assert_allclose(f.close, raw['adj close'], atol=5.1e-5)
    after = raw['adj close'] == raw.close
    np.testing.assert_array_equal(f.loc[after, OHLC], raw.loc[after, OHLC])              # nothing after the last ex-date moves
    fixed = repair_volume_defects(f, half_days())
    est = fixed.est_bar
    pd.testing.assert_frame_equal(fixed.loc[~est, f.columns], f.loc[~est], check_dtype=False)
    assert (fixed.close == f.close).all() and f.volume[est].eq(0).all() and not (fixed.est_uncertain & ~est).any()
    assert fixed.volume[est].gt(0).all() and (fixed.high >= fixed.close).all() and (fixed.low <= fixed.close).all() and fixed.low.gt(0).all()
    known = f.volume > 0
    for day in f.index[est]:                                                             # half a normal day, never an unusual one
        before = f.volume[known & (f.index < day)][-20:]
        assert before.min() / 2 <= fixed.volume[day] <= before.max() / 2


moments = st.datetimes(datetime(2012, 1, 1), datetime(2030, 12, 31)).map(lambda t: pd.Timestamp(t, tz='UTC'))


@many(300)
@given(moments, st.timedeltas(timedelta(0), timedelta(days=20)), st.sampled_from(['UTC', 'Australia/Sydney', 'America/Los_Angeles']))
def test_the_last_finished_session_is_really_finished_and_the_last(now, more, zone):
    cal, day = calendar(), last_completed(now)
    ready = lambda d: cal.session_close(d) + pd.Timedelta(minutes=30)
    assert ready(day) <= now < ready(cal.next_session(day))
    assert last_completed(now.tz_convert(zone)) == day <= last_completed(now + more)
    window, label = journal_window(day), snapshot_window(day)
    close, cutoff = pd.Timestamp(window['session_close_utc']), pd.Timestamp(window['cutoff_utc'])
    opens, closes = pd.Timestamp(label['next_open_utc']), pd.Timestamp(label['next_close_utc'])
    assert close < cutoff < opens < closes and close.tz_convert('Asia/Hong_Kong').date() == day.date()
    assert label['next_session'] == str(opens.tz_convert('Asia/Hong_Kong').date()) == str(sessions(day + pd.Timedelta(days=1), day + pd.Timedelta(days=15))[0].date())


@many(200)
@given(st.dates(datetime(2012, 1, 1).date(), datetime(2030, 6, 30).date()), st.integers(0, 90), st.integers(0, 90))
def test_sessions_of_two_periods_add_up(first, a, b):
    start = pd.Timestamp(first)
    middle, end = start + pd.Timedelta(days=a), start + pd.Timedelta(days=a + b)
    whole = sessions(start, end)
    assert whole.equals(sessions(start, middle).append(sessions(middle + pd.Timedelta(days=1), end)))
    assert whole.is_unique and whole.is_monotonic_increasing and (whole.dayofweek < 5).all()
    assert whole.tz is None and whole.equals(whole.normalize())


DAYS = [str(d.date()) for d in sessions('2026-12-14', '2027-01-08')]


@many(120)
@given(st.lists(st.tuples(st.integers(0, len(DAYS) - 1), st.integers(0, 70 * 60), st.integers(0, 3)), max_size=14))
def test_any_order_of_runs_records_each_day_once(runs):
    """Repeated, late and out-of-order runs: every run is logged, a day is recorded once, and no old byte changes."""
    with tempfile.TemporaryDirectory() as folder:
        folder, expected, log = Path(folder), {}, []
        before = {'signals.csv': b'', 'runs.csv': b''}
        for i, minutes, n in runs:
            day, window = DAYS[i], journal_window(DAYS[i])
            now = datetime.fromisoformat(window['session_close_utc']) + timedelta(minutes=minutes)
            data = dict(data_date=day, built_utc=window['session_close_utc'], mode='live', strategy_version='B3', code_sha='a', requested=95,
                        covered=95, **window, candidates=[dict(dict.fromkeys(journal.ROW_KEYS, 1), ticker=f'{k:04d}.HK', gates='', side='SHORT',
                                                               state='WATCH' if k else 'READY') for k in range(n)])
            status = journal.append(data, folder, now=now)
            too_late = now + timedelta(minutes=35) >= datetime.fromisoformat(snapshot_window(day)['next_open_utc'])
            assert status == ('duplicate' if day in expected else 'stale' if expected and day < max(expected) else 'late' if too_late else 'recorded')
            if status == 'recorded':
                expected[day] = n
            log.append((day, status))
            for name, old in before.items():
                new = (folder / name).read_bytes() if (folder / name).exists() else b''
                assert new.startswith(old)
                before[name] = new
        assert [(r['data_date'], r['status']) for r in journal._read(folder / 'runs.csv')] == log and journal.problems(folder) == []
        rows = [r['data_date'] for r in journal._read(folder / 'signals.csv')]
        assert {d: rows.count(d) for d in expected} == expected and len(rows) == sum(expected.values())
        assert (journal.summary(folder) or dict(days=0))['days'] == len(expected)
