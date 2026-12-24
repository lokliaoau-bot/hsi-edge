"""A dividend rescales every earlier price. Signals, stops and the suspension rule must not notice."""
import numpy as np
import pandas as pd
import pytest

from edge.data import adjust_dividends, demo
from edge.scanner import exclusion_reason
from edge.strategy import Config, features, features_from_closes, signals
from test_sig_reference import BENCH, WIDE, path


@pytest.mark.parametrize('cfg', [Config(), WIDE], ids=['registered', 'wide'])
def test_a_later_dividend_only_rescales_stop_and_target(cfg):
    ready = 0
    for seed in range(20):
        f = path(np.random.default_rng(seed), n=200, grid=False, defects=False).assign(close_raw=lambda x: x.close)
        factor = 1 - .003 * (seed + 1)
        later = f.copy()
        later[['open', 'high', 'low', 'close']] *= factor
        now, then = signals(features(f, BENCH, cfg), cfg), signals(features(later, BENCH, cfg), cfg)
        same = ['date', 'side', 'state', 'score', 'failed_gates', 'break_date', 'liquid', 'weekly', 'reasons']
        pd.testing.assert_frame_equal(now[same], then[same])
        for column in ('close', 'stop', 'target', 'anchor'):
            np.testing.assert_allclose(then[column].astype(float), now[column].astype(float) * factor, rtol=1e-11)
        np.testing.assert_allclose(then.stop_pct.astype(float), now.stop_pct.astype(float), rtol=1e-9)
        ready += int(now.state.eq('READY').sum())
    assert ready >= 3


def traded(quote, ex_date=None, dividend=0., n=120):
    """Raw Yahoo rows whose last one is a flat bar without volume at `quote`, adjusted for one dividend."""
    f = demo('0700.HK').iloc[-n:].round(2)
    f.loc[f.index[-2], ['open', 'high', 'low', 'close']] = [50., 50.4, 49.6, 50.]
    f.loc[f.index[-1], ['open', 'high', 'low', 'close', 'volume']] = [quote] * 4 + [0]
    f['adj close'] = f.close * np.where(f.index < f.index[ex_date], 1 - dividend / 50., 1.) if ex_date else f.close
    f = features_from_closes(adjust_dividends(f), BENCH.close)
    return f, exclusion_reason(f, f.index[-1], BENCH.index)


def test_suspension_on_an_ex_dividend_date_is_still_a_suspension():
    # The adjusted close moves by the dividend although nobody traded; only the quoted price can show a trade.
    for ex_date in (None, -1):
        f, reason = traded(50., ex_date, dividend=1.5)
        assert not f.est_bar.iloc[-1] and f.volume.iloc[-1] == 0 and not f.calendar_complete.iloc[-1]
        assert '疑似停牌' in reason


def test_lost_bar_on_an_ex_dividend_date_is_still_a_trading_day():
    # The quoted price fell by exactly the dividend: a trade, although the adjusted close did not move.
    f, reason = traded(48.5, -1, dividend=1.5)
    assert f.close.iloc[-1] == f.close.iloc[-2]
    assert f.est_bar.iloc[-1] and not f.est_uncertain.iloc[-1] and f.volume.iloc[-1] > 0 and reason is None
