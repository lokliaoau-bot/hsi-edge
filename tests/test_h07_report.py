"""Synthetic integration tests for H07 reporting, not a market study."""
import pandas as pd
import pytest

from edge.h07_report import development_demo
from edge.h07_protocol import paired_report
from test_h07_exits import fixture, run, bar


def test_paired_merge_preserves_original_execution_audit():
    f,s=fixture()
    a,_=run(f,s,'E01')
    b,_=run(f,s,'E02a')
    a=a.assign(ticker='X.HK')
    b=b.assign(ticker='X.HK')
    saved_a=a.attrs['audit'].copy(deep=True)
    saved_b=b.attrs['audit'].copy(deep=True)
    r=paired_report(a,b,start='2023-01-01',end='2023-07-02',exit_cutoff='2023-06-30')
    assert r['n']==1
    pd.testing.assert_frame_equal(a.attrs['audit'],saved_a)
    pd.testing.assert_frame_equal(b.attrs['audit'],saved_b)


def test_all_policies_and_cost_cases_report_same_candidates():
    f,s=fixture()
    bar(f,22,100.,110.,99.,100.)
    g,t=fixture('SHORT')
    # Two distinct synthetic instruments, with identical candidate dates.
    r=development_demo({'A.HK':(f,s),'B.HK':(g,t)})
    assert r['data_mode']=='synthetic' and not r['real_experiment_authorized']
    assert r['hypothetical_selection'] is None
    for group in r['results'].values():
        assert set(group)=={'E01','E02a','E02b','E02c'}
        for variant,item in group.items():
            assert item['candidate_counts']=={'ELIGIBLE':2}
            assert item['execution_counts']=={'CLOSED':2}
            assert item['n']==2 and item['top_5pct_n']==1
            if variant!='E01':
                assert item['paired_vs_E01']['n']==2
    assert r['results']['stress_1_5x']['E01']['mean'] < r['results']['normal']['E01']['mean']


def test_empty_and_unresolved_cases_are_not_counted_as_returns():
    f,s=fixture()
    # Both fixtures qualify by calendar; one cannot settle, one cannot enter.
    a=f.drop(f.index[22])
    b=f.copy()
    b.loc[b.index[21],'volume']=0
    r=development_demo({'A.HK':(a,s),'B.HK':(b,s)})
    for group in r['results'].values():
        for variant,item in group.items():
            assert item['n']==0 and item['total_net_r'] is None
            assert item['median_r'] is None and item['top_5pct_share'] is None
            assert item['execution_counts']=={'UNRESOLVED':1,'SKIPPED':1}
            if variant!='E01':
                assert item['paired_vs_E01']['n']==0


def test_zero_or_negative_total_has_no_profit_contribution_percentage():
    f,s=fixture()
    r=development_demo({'A.HK':(f,s)})
    assert r['results']['normal']['E01']['total_net_r'] < 0
    assert r['results']['normal']['E01']['top_5pct_share'] is None


def test_mixed_live_and_synthetic_input_refused():
    f,s=fixture()
    g=f.copy()
    g.attrs['data_mode']='live'
    with pytest.raises(ValueError,match='explicitly synthetic'):
        development_demo({'A.HK':(f,s),'B.HK':(g,s)})


def test_empty_fixture_mapping_refused():
    with pytest.raises(ValueError,match='nonempty'):
        development_demo({})


def evidence_inputs():
    dev = dict(n=200,mean=.15,t=2.5,subperiods={'2020_2021':.1,'2022_2023':.2})
    return dict(development_normal=dev,development_stress=dict(n=200,mean=.1),
                locked_normal=dict(n=80,mean=.1,t=1.5),
                development_absolute=dict(n=210,mean=.15,t=2.4),
                development_absolute_stress=dict(n=205,mean=.01),
                locked_absolute=dict(n=90,mean=.1,t=1.5),
                locked_absolute_stress=dict(n=80,mean=.01))


def test_two_evidence_tiers_never_authorize_production():
    from edge.h07_protocol import final_evidence
    r=final_evidence(**evidence_inputs())
    assert r['relative_hypothesis_pass'] and r['absolute_statistical_pass']
    assert not r['production_authorized']


@pytest.mark.parametrize('key,value', [
    ('locked_normal',dict(n=80,mean=.1,t=1.49)),
    ('locked_normal',dict(n=80,mean=-.1,t=-2.)),
    ('development_stress',dict(n=200,mean=0.)),
])
def test_relative_failure_blocks_absolute_tier(key,value):
    from edge.h07_protocol import final_evidence
    args=evidence_inputs();args[key]=value
    r=final_evidence(**args)
    assert not r['relative_hypothesis_pass'] and not r['absolute_statistical_pass']


@pytest.mark.parametrize('key,value', [
    ('development_absolute',dict(n=210,mean=-.1,t=-3.)),
    ('locked_absolute',dict(n=90,mean=.1,t=1.49)),
    ('locked_absolute_stress',dict(n=0,mean=.1)),
    ('development_absolute_stress',dict(n=205,mean=float('nan'))),
])
def test_relative_improvement_is_not_absolute_profit(key,value):
    from edge.h07_protocol import final_evidence
    args=evidence_inputs();args[key]=value
    r=final_evidence(**args)
    assert r['relative_hypothesis_pass'] and not r['absolute_statistical_pass']
