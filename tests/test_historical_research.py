"""Historical membership and preregistered research comparison regression tests."""
import json
import pandas as pd
import pytest

from edge.history import DEFAULT, CoverageError, MembershipHistory
from edge.h07_protocol import paired_report, development_pass, select_variant


def test_official_membership_snapshots():
    h=MembershipHistory.load()
    a=h.at('2023-12-04'); b=h.at('2024-12-09')
    assert len(a.members)==82 and len(b.members)==83
    left={x.code for x in a.members}; right={x.code for x in b.members}
    assert {'02015','02359','00017'} <= left
    assert {'01024','09901'} <= right and '00017' not in right
    assert '01024' not in left and '09901' not in left
    assert next(x for x in b.members if x.code=='00700').ticker=='0700.HK'


@pytest.mark.parametrize('day',['2023-12-01','2023-12-05','2024-12-06','2024-12-10','2026-12-07'])
def test_membership_does_not_fill_unverified_dates(day):
    with pytest.raises(CoverageError):
        MembershipHistory.load().at(day)


def test_coverage_requires_every_scheduled_session():
    h=MembershipHistory.load()
    assert h.require_complete('2024-12-09','2024-12-09')['complete']
    r=h.coverage('2024-12-09','2024-12-10')
    assert r==dict(covered=1,missing=['2024-12-10'],complete=False)
    with pytest.raises(CoverageError):
        h.require_complete('2024-12-09','2024-12-10')
    assert not h.coverage('2024-12-07','2024-12-08')['complete']


@pytest.mark.parametrize('defect',['duplicate','overlap','future_publication','count','source'])
def test_bad_membership_data_is_rejected(tmp_path,defect):
    d=json.loads(DEFAULT.read_text(encoding='utf-8'))
    s=d['snapshots'][0]
    if defect=='duplicate':
        s['members'][1]=s['members'][0]
    elif defect=='overlap':
        s['verified_through']='2024-12-09'
    elif defect=='future_publication':
        s['published_date']='2023-12-05'
    elif defect=='count':
        s['expected_count']+=1
    else:
        s['source_url']='https://hsi.com.hk.invalid.example/x'
    p=tmp_path/'invalid.json'
    p.write_text(json.dumps(d),encoding='utf-8')
    with pytest.raises(ValueError):
        MembershipHistory.load(p)


def closed_trades():
    # Synthetic trade rows only. No price files or real-data queries.
    return pd.DataFrame([
        dict(ticker='A.HK',signal_date='2020-01-02',side='LONG',entry_date='2020-01-03',
             entry=100.,stop=97.,exit_date='2020-01-08',net_r=.1),
        dict(ticker='A.HK',signal_date='2022-02-07',side='SHORT',entry_date='2022-02-08',
             entry=100.,stop=103.,exit_date='2022-02-10',net_r=-.3),
        dict(ticker='B.HK',signal_date='2022-03-01',side='LONG',entry_date='2022-03-02',
             entry=100.,stop=97.,exit_date='2022-03-03',net_r=.5)])


def compare(a,b):
    return paired_report(a,b,start='2020-01-01',end='2023-12-31',exit_cutoff='2023-12-31')


def test_h07_paired_delta_and_unpaired_counts():
    a=closed_trades()
    b=a.iloc[[1,0]].copy()
    b['net_r'] += [.3,.2]
    r=compare(a,b)
    assert r['n']==2 and r['control_unpaired']==1 and r['variant_unpaired']==0
    assert r['mean']==pytest.approx(.25)
    assert r['subperiods']['2020_2021']==pytest.approx(.2)
    assert r['subperiods']['2022_2023']==pytest.approx(.3)


@pytest.mark.parametrize('column,value',[('entry',101.),('stop',96.),('entry_date','2020-01-06')])
def test_h07_rejects_changed_initial_execution(column,value):
    a=closed_trades(); b=a.copy()
    b.loc[0,column]=value
    with pytest.raises(ValueError,match='changed entry'):
        compare(a,b)


def test_h07_rejects_duplicate_keys_and_period_bleed():
    a=closed_trades()
    with pytest.raises(ValueError,match='duplicate'):
        compare(a,pd.concat([a,a.iloc[:1]],ignore_index=True))
    b=a.copy(); b.loc[0,'exit_date']='2024-01-02'
    with pytest.raises(ValueError,match='boundary'):
        compare(a,b)


def test_h07_no_match_is_not_zero_return():
    a=closed_trades(); b=a.copy(); b['ticker']='C.HK'
    r=compare(a,b)
    assert r['n']==0 and r['mean'] is None and r['t'] is None
    assert not development_pass(r,r)


def good(t=3.):
    return dict(n=200,mean=.1,t=t,subperiods={'2020_2021':.2,'2022_2023':.1})


@pytest.mark.parametrize('bad',[dict(n=199),dict(mean=.099),dict(t=2.39),dict(subperiods={'2020_2021':.1,'2022_2023':0})])
def test_h07_registered_development_thresholds(bad):
    a=good(); a.update(bad)
    assert not development_pass(a,dict(mean=.1))
    assert development_pass(good(),dict(mean=.1))
    assert not development_pass(good(),dict(mean=0))


def test_h07_fixed_selection_and_tie_order():
    x={k:(good(),dict(mean=.2)) for k in ('E02a','E02b','E02c')}
    assert select_variant(x)=='E02c'
    x['E02a']=(good(4.),dict(mean=.2))
    assert select_variant(x)=='E02a'
    x['E02a']=(good(4.),dict(mean=-.2))
    assert select_variant(x)=='E02c'
    with pytest.raises(ValueError):
        select_variant({'E02a':x['E02a']})
