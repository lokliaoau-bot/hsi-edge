"""Guard exploration against calendar truncation, unstable sampling and overclaiming."""
import numpy as np
import pandas as pd
import pytest

from edge import research as r
from edge.backtest import simulate
from edge.strategy import Config
from test_codex_review_pr1 import short_history


def sample(n):
    scan = short_history(n)
    return scan, r.all_trades(scan, 20, Config())[0]


def test_last_possible_control_is_eligible_and_replacement_is_visible():
    scan, tr = sample(81)
    c = r.random_control(scan, tr, 20, Config(), reps=5, seed=1)
    assert len(c) == 5 and c.entry_date.nunique() == 1
    assert c.entry_date.iloc[0] == scan.features['X.HK'].index[61]
    assert c.attrs['audit']['distinct_fills'] == 1
    assert c.attrs['audit']['attempts'] == 5


def test_insufficient_sessions_have_explicit_reason():
    scan, tr = sample(80)
    c = r.random_control(scan, tr, 20, Config(), reps=5, seed=1)
    assert c.empty and c.attrs['audit']['no_window'] == 1


def test_calendar_window_counts_missing_bars_and_reports_rejections():
    scan, tr = sample(81)
    f = scan.features['X.HK']
    scan.features['X.HK'] = f.drop(f.index[61])
    c = r.random_control(scan, tr, 20, Config(), reps=2, seed=1)
    assert c.empty and c.attrs['audit']['no_window'] == 0
    assert c.attrs['audit']['rejected'] == {'MISSING_ENTRY_BAR': 6}


def test_controls_do_not_depend_on_scan_order_or_other_companies():
    scan, tr = sample(135)
    scan.features['Y.HK'] = scan.features['X.HK'].copy()
    both = pd.concat([tr, tr.assign(ticker='Y.HK')], ignore_index=True)
    def draws(t):
        c = r.random_control(scan, t, 20, Config(), reps=8, seed=4)
        return list(c.entry_date[c.ticker == 'X.HK'])
    assert draws(tr) == draws(both.iloc[::-1].reset_index(drop=True)) == draws(both)


@pytest.mark.parametrize('reps', [True, -1, 0.5])
def test_invalid_comparison_count(reps):
    with pytest.raises(ValueError):
        r.pooled(short_history(81), 20, 3., reps=reps)


def test_duplicate_pair_index_or_key_rejected():
    s, t = sample(81)
    for ignore in (False, True):
        with pytest.raises(ValueError):
            r.random_control(s, pd.concat([t,t], ignore_index=ignore), 20, Config(), 1, 1)


def test_cannot_drop_ready_from_audit(monkeypatch):
    s, t = sample(81)
    t.attrs['audit'] = pd.DataFrame(columns=['status','reason'])
    monkeypatch.setattr(r, 'simulate', lambda *a, **k: t)
    with pytest.raises(ValueError, match='audit'):
        r.all_trades(s, 20, Config())


@pytest.mark.parametrize('side', ['LONG','SHORT'])
@pytest.mark.parametrize('gap', [True,False])
def test_same_trade_friction_identity(side, gap):
    s = short_history(81)
    f = s.features['X.HK']
    sign = 1 if side == 'LONG' else -1
    sig = s.signals['X.HK'].assign(date=f.index[-3], side=side, stop=100-sign*3)
    if gap:
        f.loc[f.index[-1], ['open','high','low','close']] = 100-sign*6
    else:
        f.loc[f.index[-1], 'low'] = 99
    t = simulate(f, sig, horizon=2, **r.COSTS)
    assert t.reason.iloc[0] == ('STOP_GAP' if gap else 'TIME')
    d = r.friction_breakdown(t)
    assert d['n'] == 1
    assert d['quote_move_r'] == pytest.approx((-6 if gap else 0) / 3.1)
    assert min(d['fee_r'],d['slippage_r'],d['carry_r']) > 0
    assert d['quote_move_r']-d['fee_r']-d['slippage_r']-d['carry_r'] == pytest.approx(t.net_r.iloc[0])
    with pytest.raises(ValueError, match='reconcile'):
        r.friction_breakdown(t.assign(net_r=t.net_r + .01))


def test_pooled_costs_do_not_conflate_rerun():
    d = r.pooled(short_history(81), 20, 3, reps=2)
    assert d['same_trades']['all']['net_r'] == pytest.approx(d['all']['mean'])
    assert d['same_trades']['long']['n'] == 1 and d['same_trades']['short']['n'] == 0
    assert d['random_control_audit']['distinct_fills'] == 1


def positive():
    return dict(all=dict(n=100, mean=.5, t=3.),signal_minus_random=dict(n=95, mean=.4,t=3.))


@pytest.mark.parametrize('key,value', [('mean',np.inf),('mean',-.4),('t',float('nan')),('n',101)])
def test_bad_paired_statistics_do_not_promote(key, value):
    d = positive()
    d['signal_minus_random'][key] = value
    assert r.verdict(d)['level'] == 'none'


def test_unresolved_or_demo_cannot_promote():
    assert r.verdict(dict(positive(),unresolved=1))['level'] == 'none'
    assert r.verdict(positive(), mode='demo')['level'] == 'none'
    assert '合成' in r.verdict(positive(), mode='demo')['text']


def test_site_data_is_not_replaced_by_internal_build_stamp(tmp_path, monkeypatch):
    import build_site
    monkeypatch.setattr(build_site, 'OUT', tmp_path)
    out = build_site.write_site(dict(meta=dict(built_utc='2026-01-01T00:00:00Z'), label='A__BUILD_STAMP__B'))
    assert 'A__BUILD_STAMP__B' in out.read_text(encoding='utf-8')
    with pytest.raises(ValueError):
        build_site.page_json({'bad': np.nan})


def test_gap_by_side_uses_independent_denominators():
    d = r.pooled(short_history(81), 20, 3, reps=3)
    assert d['paired_by_side']['LONG']['gap'] == d['signal_minus_random']
    assert d['paired_by_side']['SHORT']['gap']['n'] == 0


def test_equal_counts_do_not_mask_wrong_signal(monkeypatch):
    s, _ = sample(81)
    t = simulate(s.features['X.HK'],s.signals['X.HK'])
    t.attrs['audit'].loc[0,'side'] = 'SHORT'
    monkeypatch.setattr(r,'simulate',lambda *a,**k:t)
    with pytest.raises(ValueError, match='ledger'):
        r.all_trades(s,20,Config())


def test_bar_outside_the_calendar_never_becomes_a_random_entry():
    """scan_market() refuses such stocks. Counting sessions from an unknown day would fill on an unrelated one."""
    scan, tr = sample(100)
    f = scan.features['X.HK']
    scan.features['X.HK'] = pd.concat([f, f.iloc[[61]].set_axis([f.index[61] + pd.offsets.Week(weekday=5)])]).sort_index()
    with pytest.raises(ValueError, match='calendar'):
        r.random_control(scan, tr, 20, Config(), reps=1, seed=1)
