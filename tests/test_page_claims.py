"""Sentences on the phone page checked against what the rule really did, on synthetic prices."""
import copy
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

import build_site
from edge.backtest import simulate
from edge.data import get_prices, universe
from edge.research import COSTS
from edge.scanner import scan_market as real_scan
from edge.strategy import Config
from test_phone_page import DAY, EVENING, candidate, demo, live, phone  # noqa: F401  (fixtures)
from test_signal_plan import bars, ready


def test_no_breakout_is_only_said_when_there_was_none(demo, live, phone):
    """2,085 of 55,414 synthetic stock-days without a setup had a breakout within 15 days that the rule had given up."""
    cfg, seen = Config(), {True: 0, False: 0}
    scan = real_scan('demo', tickers=universe().ticker.tolist()[:20])
    for t, f in scan.features.items():
        sig, watched = scan.signals[t], set(scan.signals[t].date)
        for i in range(400, len(f), 7):
            if f.index[i] in watched:
                continue
            got = build_site.dropped(f.iloc[:i + 1], sig[sig.date <= f.index[i]])
            window = f.iloc[i - cfg.max_age:i + 1]
            broke = window.long_break | window.short_break
            assert (got is not None) is bool(broke.any()), (t, f.index[i])
            seen[got is not None] += 1
            if got:                                       # the reason given on the page is the real one
                side, after = (1 if got['side'] == 'LONG' else -1), f.loc[got['date']:f.index[i]].iloc[1:]
                assert (side * (after.close - got['level']) < -cfg.zone_atr * after.atr).any()
                assert got['date'] == str(broke[broke].index[-1].date())
    assert seen[True] >= 20 and seen[False] >= 200
    live['rank'] = [candidate('0700.HK', '—', 'NO_SETUP', gates=['no active setup'], dropped=None),
                    candidate('9988.HK', '—', 'NO_SETUP', gates=['no active setup'], dropped=dict(date='2026-12-17', side='LONG', level=140.07)),
                    candidate('1088.HK', '—', 'NO_SETUP', gates=['no active setup'], dropped=dict(date='2026-12-18', side='SHORT', level=30.5))]
    none, up, down = phone(live, "return['0700','9988','1088'].map(t=>{go('#stock-'+t);return seen('setup')})")
    assert '没有“放量突破”，也没有“放量跌破”' in none
    assert '12 月 17 日放量涨破过 140.07，但后来跌回这个价以下太多，这一次不算了' in up and '没有“放量突破”' not in up
    assert '12 月 18 日放量跌破过 30.50，但后来涨回这个价以上太多，这一次不算了' in down
    assert all(('dropped' in r) and (r['state'] == 'NO_SETUP' or r['dropped'] is None) for r in demo['rank'])
