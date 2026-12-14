"""No network, ledger or price source is contacted."""
import pandas as pd
import pytest

from edge import h07
from edge.calendar import sessions
from research import h07_exits as runner


def sample():
    def stat():
        return dict(n=300, mean=.2, t=3.)
    def item():
        return dict(own=stat(), own_cost15=stat(), delta=stat(), delta_cost15=stat(),
                    delta_halves={k:stat() for k in h07.HALVES})
    return dict(period='dev', variants={v:item() for v in h07.VARIANTS})


@pytest.mark.parametrize('key,field,value', [('delta','t',float('inf')), ('delta','mean',float('inf')),
    ('delta','n',300.2), ('delta_cost15','mean',True), ('own_cost15','mean',float('inf')),
    ('own','t',float('inf')), ('own','n',-1)])
def test_invalid_statistics_cannot_promote_a_variant(key,field,value):
    res = sample()
    res['variants']['E02c'][key][field] = value
    with pytest.raises(ValueError):
        h07.decide(res)


@pytest.mark.parametrize('missing',['E01','E02a','E02c'])
def test_development_needs_all_registered_variants(missing):
    res = sample()
    del res['variants'][missing]
    with pytest.raises(ValueError):
        h07.decide(res)


def test_unknown_period_is_not_locked_test():
    with pytest.raises(ValueError):
        h07.decide(dict(sample(),period='out'))


def test_no_post_selection_switch():
    dev = h07.decide(sample())
    assert dev['selected'] == 'E02c'
    with pytest.raises(ValueError):
        h07.final_verdict(dev,dev,'E02a')


def test_final_must_use_two_distinct_phases():
    dev = h07.decide(sample())
    with pytest.raises(ValueError):
        h07.final_verdict(dev, dev, 'E02c')


def test_real_research_must_check_identical_code_and_lockfile():
    assert {'requirements-lock.txt','RULE_REGISTRY.yaml'} <= set(runner.CODE_FILES)


def test_malformed_remote_stops_before_remote_query(monkeypatch):
    def git(root,*args):
        assert args[0] == 'remote'
        return 'https://github.com/lokliaoau-bot/hsi-edge-other.git'
    monkeypatch.setattr(runner, 'git', git)
    with pytest.raises(runner.Refused):
        runner.verify_preregistration()


def prices():
    idx = sessions('2023-07-03','2023-12-29')
    return pd.DataFrame(dict(open=100.,close=100.,high=101.,low=99.,volume=10.),index=idx)


def test_invalid_benchmark_value_refused_before_features():
    f = prices()
    f.loc[f.index[-5],'high'] = 1.
    with pytest.raises(ValueError, match='恒指'):
        runner.load_prefix('live','dev',loader=lambda *_: f,tickers=['X'])


@pytest.mark.parametrize('bad',['weekend','duplicate','short_clean'])
def test_non_session_or_insufficient_stock_not_used(bad):
    f=prices()
    if bad=='weekend':
        f.loc[pd.Timestamp('2023-12-16')]=f.iloc[-1]
        f=f.sort_index()
    elif bad=='duplicate':
        f=pd.concat([f,f.tail(1)])
    else:
        f=f.tail(65).copy()
        f.loc[f.index[1],'close']=0.
    fs,ss,fail,_=runner.load_prefix('live','dev',loader=lambda t,*_:prices() if t=='^HSI' else f,tickers=['X'])
    assert 'X' in fail and not fs and not ss


@pytest.mark.parametrize('field',['code_sha','main_sha','prereg_sha256','code_hash','run_id'])
def test_result_identity_must_match_reservation(field):
    from types import SimpleNamespace
    meta = dict(code_sha='v',main_sha='v',prereg_sha256='s',code_hash='h')
    row = dict(meta, hypothesis='H07', period='dev', run_id='id')
    res = dict(sample(), **{k:v for k,v in row.items() if k!='period'},mode='live')
    res['decision']=h07.decide(res)
    ledger = SimpleNamespace(result=lambda _: (row,res))
    assert runner.trusted_dev(ledger,'id',meta)[0]=='E02c'
    res[field]='different'
    with pytest.raises(runner.Refused, match='身份'):
        runner.trusted_dev(ledger,'id',meta)


def test_locked_scope_checked_before_computing_variants(monkeypatch):
    monkeypatch.setattr(h07,'run_variant',lambda *a,**k:pytest.fail('must not start'))
    with pytest.raises(ValueError):
        h07.evaluate({}, {}, 'test', '2026-12-11')


def test_conflicting_flags_do_not_create_signal():
    failed=dict(hypothesis=False,signal=True)
    dev=dict(period='dev',selected='E02b',per_variant={'E02b':failed})
    test=dict(period='test',per_variant={'E02b':dict(hypothesis=True,signal=True)})
    assert not h07.final_verdict(dev,test,'E02b')['signal']
