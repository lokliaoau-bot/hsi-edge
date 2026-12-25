"""The daily run evening by evening: two half-days, a cancelled session, late runs. Yahoo and HKEX answer as they really do.

What is checked each time: the build is refused only when it must be, the journal takes each session once, and a signal
or an open position of the last page is still named on the next one."""
import hashlib
import sys
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

import build_site
from edge import calendar, data, hkex, journal
from edge.scanner import scan_market as real_scan
from test_phone_page import phone  # noqa: F401  (fixture)

STORM = pd.Timestamp('2026-12-29')
# Seeds with a signal shortly before Christmas: 0322 is stopped out on the 24th, 1099 is bought and 1398 announced that day.
SEEDS = {'^HSI': 0, '0322.HK': 25, '1099.HK': 8, '1398.HK': 26, '2359.HK': 17, '3750.HK': 6}


def prices(ticker):
    days = calendar.sessions('2024-01-02', '2027-03-31')
    rng = np.random.default_rng(int.from_bytes(hashlib.sha256(f'{ticker}{SEEDS[ticker]}'.encode()).digest()[:4], 'little'))
    index, n = ticker == '^HSI', len(days)
    c = (22000 if index else 100) * np.exp(np.cumsum(rng.normal(.0004, .008 if index else .014, n)))
    o = c * np.exp(rng.normal(0, .004, n))
    f = pd.DataFrame(dict(Open=o, High=np.maximum(o, c) * 1.008, Low=np.minimum(o, c) * .992, Close=c), index=days).round(2)
    f['Volume'] = rng.integers(800_000, 4_000_000, n) * np.where(days.isin(calendar.half_days()), .4, 1.)
    return f.assign(**{'Adj Close': f.Close}).drop(STORM)


class World:
    """What both sources answer at `now` (Hong Kong time)."""
    def __init__(self):
        self.bars = {t: prices(t) for t in SEEDS}

    def history(self, ticker, start, end, interval, **_):
        half, today = calendar.half_days(), self.now.normalize()
        f = self.bars[ticker].loc[start:pd.Timestamp(end) - pd.Timedelta(days=1)]
        f = f[f.index + np.where(f.index.isin(half), pd.Timedelta(hours=12.2), pd.Timedelta(hours=16.2)) <= self.now].copy()
        if interval == '1h':
            f = f[~f.index.isin(half)]
            return f[['Close']].set_index((f.index + pd.Timedelta(hours=15.5)).tz_localize('Asia/Hong_Kong'))
        last, hours = f.index[-1], 49 if ticker == '^HSI' else 29.5 if f.index[-1] in half else 31.6
        if last < today and self.now < last + pd.Timedelta(hours=hours):      # after midnight the close is empty for a while
            f.loc[last, ['Close', 'Adj Close']] = np.nan                      # and the rest unfinished
            f['Volume'] = f.Volume.astype(float)
            f.loc[last, 'Volume'] *= 0 if ticker == '^HSI' else .97
        if ticker != '^HSI':                                 # then a half-day is one price, from before the closing auction
            old = f.index.isin(half) & (f.index + pd.Timedelta(hours=29.5) <= self.now)
            price = (f.Close * 1.002).round(2).clip(f.Low, f.High)[old]
            for c in ('Open', 'High', 'Low', 'Close', 'Adj Close'):
                f.loc[old, c] = price
            f.loc[old, 'Volume'] = 0
        return f

    def report(self, day, enough):
        index = self.bars['^HSI'].Close
        if day not in index or self.now < day + pd.Timedelta(hours=18):
            raise hkex.ReportUnavailable('HTTPError')
        close, before = index[day], index[index.index < day].iloc[-1]
        afternoon = '-' if day in calendar.half_days() else f'{close:.2f}'
        text = (f'DATE: {day.day} {hkex._MONTHS[day.month - 1]} {day.year}\n Morning  Afternoon  Prev  Change  %change\n Closing  Closing\n'
                f'HANG SENG INDEX {close:.2f} {afternoon} {before:.2f} {close - before:+.2f} {100 * (close - before) / before:+.{2 if day in calendar.half_days() else 3}f}\nPRV.CLO./\n')
        for t in list(SEEDS)[1:]:
            r, before = self.bars[t].loc[day], self.bars[t].Close.loc[:day].iloc[-2]
            text += (f'{int(t[:-3]):>6} STOCK            HKD {before:8.2f} {r.Close:8.2f} {r.High:8.2f} {r.Volume:20,.0f}\n'
                     f'                            {r.Close:8.2f} {r.Close:8.2f} {r.Low:8.2f} {1e6:20,.0f}\n')
        return text


@pytest.fixture
def evening(monkeypatch, tmp_path):
    world = World()
    monkeypatch.setitem(sys.modules, 'yfinance', SimpleNamespace(
        Ticker=lambda t: SimpleNamespace(history=lambda **kw: world.history(t, **kw))))
    monkeypatch.setattr(hkex, '_read', world.report)
    monkeypatch.setattr(data, 'DB', tmp_path / 'prices.sqlite')
    monkeypatch.setattr(data, 'last_completed', lambda now=None: calendar.last_completed(world.now.tz_localize('Asia/Hong_Kong')))
    monkeypatch.setattr(build_site, 'JOURNAL_DIR', tmp_path / 'journal')
    monkeypatch.setattr(build_site, 'HORIZONS', (build_site.PLAN_DAYS,))       # only what the first page shows: half the time
    monkeypatch.setattr(build_site, 'REWARDS', (build_site.PLAN_REWARD,))
    monkeypatch.setattr(build_site, 'scan_market', lambda mode, refresh: real_scan(mode, list(SEEDS)[1:], refresh))

    def run(at):
        """One workflow run in a fresh process: the payload and what the journal said; None twice when it is refused."""
        world.now = pd.Timestamp(at)
        if calendar.cancelled:                               # otherwise the calendar is as a new process builds it
            calendar.cancelled.clear()
            calendar.calendar.cache_clear()
        try:
            payload = build_site.build('live', True, 0)
        except data.StaleDataError:
            return None, None
        if build_site.release_problem(payload):
            return None, None
        stamp = world.now.tz_localize('Asia/Hong_Kong').tz_convert('UTC')
        payload['meta']['built_utc'] = stamp.isoformat()
        day = payload['meta']['data_date']
        return payload, journal.append({**journal.make_input(payload), **calendar.journal_window(day)}, tmp_path / 'journal', now=stamp + pd.Timedelta(minutes=3))
    yield run
    calendar.cancelled.clear()
    calendar.calendar.cache_clear()


def named(payload):
    follow = {**{t: s['follow'] for t, s in payload['stocks'].items()}, **payload['left_out']}
    return {(t, r['side'], r['signal_date']): r['status'] for t, rows in follow.items() for r in rows}


@pytest.mark.official_report
def test_christmas_new_year_and_a_cancelled_session(evening, phone):  # noqa: F811
    due, seen, recorded, kept = {}, {}, [], {}
    for at, expected in [('2026-12-22 19:30', 'recorded'), ('2026-12-23 19:30', 'recorded'),
                         ('2026-12-24 12:35', 'recorded'), ('2026-12-24 23:17', 'duplicate'),
                         ('2026-12-25 03:15', 'duplicate'), ('2026-12-25 05:45', 'duplicate'),     # an empty close, then one price
                         ('2026-12-26 17:17', 'duplicate'), ('2026-12-28 19:30', 'recorded'),
                         ('2026-12-29 19:30', None), ('2026-12-30 08:00', None),         # the storm: nothing new to show
                         ('2026-12-30 19:30', 'recorded'), ('2026-12-31 08:10', 'duplicate'),
                         ('2026-12-31 19:30', 'recorded'), ('2027-01-02 17:17', 'duplicate'), ('2027-01-04 19:30', 'recorded')]:
        payload, status = evening(at)
        assert status == expected, at
        if payload is None:
            continue
        day, rows = payload['meta']['data_date'], named(payload)
        new = {(r['ticker'], r['side'], day): 'READY' for r in payload['rank'] if r['state'] == 'READY'}
        for key, was in due.items():
            held = any(s == 'HELD' and k[0] == key[0] for k, s in rows.items())
            assert key in {**rows, **new} or was == 'READY' and held, (at, key, was)  # a second signal while the first is still held
        due = {**{k: s for k, s in rows.items() if s == 'HELD'}, **new}
        seen[at], kept[at] = rows, [(r['ticker'], r['side'], day) for r in payload['rank'] if r['kept']]
        if status == 'recorded':
            recorded.append(day)
        text = phone(payload, "return seen('v-radar')", now=payload['meta']['built_utc'])
        assert 'undefined' not in text and '显示不出来' not in text
        assert ('12 月 29 日港交所临时没有开市' in text) is (day > '2026-12-29')
    assert recorded == ['2026-12-22', '2026-12-23', '2026-12-24', '2026-12-28', '2026-12-30', '2026-12-31', '2027-01-04']
    stopped, bought, sold = ('0322.HK', 'SHORT', '2026-12-22'), ('1099.HK', 'LONG', '2026-12-23'), ('1398.HK', 'SHORT', '2026-12-24')
    assert [seen[f'2026-12-{at}'].get(stopped) for at in ('24 12:35', '26 17:17', '28 19:30')] == ['CLOSED', 'UNSETTLED', 'CLOSED']
    assert [seen[f'2026-12-{at}'].get(bought) for at in ('24 12:35', '26 17:17', '28 19:30')] == ['HELD', 'SKIPPED', 'NO_ENTRY']
    # The signal of the half-day itself lost its open overnight. It is still on the page before the next session, and followed after it.
    assert [kept.get(f'2026-12-{at}') for at in ('24 12:35', '24 23:17', '26 17:17', '28 19:30')] == [[], [], [sold], []]
    assert sold not in seen['2026-12-26 17:17'] and seen['2026-12-28 19:30'][sold] == 'SKIPPED'      # it opened too far from the stop
