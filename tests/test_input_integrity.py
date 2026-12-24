"""Provider anomalies must not silently change the historical sample."""
import sqlite3
import sys
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from edge import data
from edge.scanner import scan_market
from edge.strategy import Config, clean, features


def raw():
    f = data.demo('0700.HK').tail(100)
    return f.assign(**{'adj close': f.close})


def provider(monkeypatch, rows):
    calls = []
    def history(**kwargs):
        calls.append(kwargs['end'])
        if isinstance(rows, Exception):
            raise rows
        return rows.copy()
    monkeypatch.setitem(sys.modules, 'yfinance', SimpleNamespace(Ticker=lambda _: SimpleNamespace(history=history)))
    return calls


@pytest.mark.parametrize('via', ['clean', 'provider'])
@pytest.mark.parametrize('offset', [0, 2])
def test_duplicate_hk_day_is_not_silently_replaced(via, offset):
    f = raw()
    other = f.tail(1).copy()
    other.index += pd.Timedelta(hours=offset)
    other['volume'] = 99
    with pytest.raises(ValueError, match='duplicate'):
        (clean if via == 'clean' else data.adjust_dividends)(pd.concat([f, other]))


@pytest.mark.parametrize('via', [clean, data.adjust_dividends])
def test_bars_stamped_in_another_time_zone_keep_their_hong_kong_day(via):
    """Midnight in Hong Kong is 16:00 UTC on the day before."""
    f = raw()
    shifted = f.set_axis(f.index.tz_localize('Asia/Hong_Kong').tz_convert('UTC').rename('Date'))
    out = via(shifted)
    assert out.index.equals(f.index) and out.index.tz is None and out.index.name is None


def test_after_cutoff_duplicate_is_not_a_development_filter(monkeypatch,tmp_path):
    f = raw()
    provider(monkeypatch, pd.concat([f, f.tail(1).assign(volume=0)]))
    upto = f.index[-2]
    out = data.get_history('0700.HK',upto,db_path=tmp_path/'none.sqlite')
    assert out.index.equals(f.index[:-1])


def test_duplicate_stock_never_produces_a_ranking():
    def load(t,*args):
        f = data.demo(t)
        return f if t == data.BENCHMARK else pd.concat([f, f.tail(1)])
    s = scan_market(tickers=['0700.HK'],loader=load)
    assert not s.features and s.ranking.empty and '0700.HK' in s.errors


@pytest.mark.parametrize('bad',[0,-1,False])
def test_invalid_raw_close_cannot_fund_turnover(bad):
    f = raw().assign(close_raw=lambda x:x.close.astype(object))
    f.loc[f.index[-1],'close_raw'] = bad
    assert f.index[-1] not in clean(f).index


def test_features_detect_an_aligned_missing_day():
    # Both sources lost the same day. Counting observed rows alone would mask the gap.
    f=raw()
    short=f.drop(f.index[-10])
    out=features(short,short)
    assert not out.calendar_complete.iloc[-1]


def test_cache_cannot_end_the_research_sample_early(tmp_path,monkeypatch):
    f=raw()
    db=tmp_path/'cache.sqlite'
    provider(monkeypatch,f.iloc[:-4])
    data.get_prices('0700.HK','live',now=str(f.index[-5].date())+'T17:00:00+08:00',db_path=db)
    calls=provider(monkeypatch,f)
    out=data.get_history('0700.HK',f.index[-1],db_path=db)
    assert len(calls)==1 and out.index[-1]==f.index[-1]
    with sqlite3.connect(db) as dbh:
        assert dbh.execute('select max(date) from bars').fetchone()[0]==str(f.index[-5].date())


def test_short_research_cache_never_substitutes_for_download_failure(tmp_path,monkeypatch):
    f=raw()
    db=tmp_path/'cache.sqlite'
    provider(monkeypatch,f.iloc[:-4])
    data.get_prices('0700.HK','live',now=str(f.index[-5].date())+'T17:00:00+08:00',db_path=db)
    provider(monkeypatch,TimeoutError('offline'))
    with pytest.raises(TimeoutError):
        data.get_history('0700.HK',f.index[-1],db_path=db)


def test_cache_miss_does_not_migrate_an_unrelated_research_database(monkeypatch,tmp_path):
    f=raw()
    db=tmp_path/'other.sqlite'
    with sqlite3.connect(db) as conn:
        conn.execute('create table other (n integer)')
    before=db.read_bytes()
    provider(monkeypatch,f)
    data.get_history('0700.HK',f.index[-1],db_path=db)
    assert db.read_bytes()==before


@pytest.mark.parametrize('bad',[dict(breakout_window=3.5),dict(max_age=True),dict(reward_r=np.inf),
    dict(min_score=False),dict(min_turnover=np.inf),dict(zone_atr=np.inf),dict(volume_multiple='1.5')])
def test_invalid_configuration_fails_at_boundary(bad):
    with pytest.raises(ValueError):
        Config(**bad)


def test_complete_cache_prefix_reused_without_network(tmp_path,monkeypatch):
    f=raw()
    db=tmp_path/'cache.sqlite'
    provider(monkeypatch,f)
    data.get_prices('0700.HK','live',now=str(f.index[-1].date())+'T17:00:00+08:00',db_path=db)
    calls=provider(monkeypatch,AssertionError('unexpected download'))
    h=data.get_history('0700.HK',f.index[-4],db_path=db)
    assert not calls and h.index[-1]==f.index[-4]
    assert h.attrs['cutoff']==str(f.index[-4].date())


@pytest.mark.parametrize('col',['volume','close_raw','open'])
def test_boolean_is_not_a_price_or_volume(col):
    f=raw().assign(close_raw=lambda x:x.close)
    f[col]=f[col].astype(object)
    f.loc[f.index[-1],col]=True
    assert f.index[-1] not in clean(f).index
