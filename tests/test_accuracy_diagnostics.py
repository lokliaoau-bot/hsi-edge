from types import SimpleNamespace

import pandas as pd
import pytest

from edge.accuracy import explain_setup, quality_report, reconcile
from edge.calendar import sessions


def fixture():
    idx = sessions('2023-04-03','2023-09-29')
    f = pd.DataFrame(dict(open=100.,high=101.,low=99.,close=100.,volume=100.,
                          prev_high=100.,prev_low=99.,atr=2.,ma10=100.,ma20=96.,
                          ema20=100.,rs20=.1,est_bar=False),index=idx)
    b,c=idx[-10],idx[-6]
    f.loc[b,'high']=105.
    f.loc[b,'volume']=200.
    f.loc[idx[-9]:c,'volume']=60.
    f.loc[c,'volume']=500.
    return f,SimpleNamespace(date=c,break_date=b,side='LONG',anchor=100.,stop=95.5,state='WATCH')


def test_confirmation_volume_confound_and_unmatched_stop():
    f,s=fixture()
    d=explain_setup('X',f,s)
    assert d['phase_quiet'] and not d['b3_quiet'] and d['phase_days']==3
    assert d['rs_conflict'] and d['ma_hits']==['ma10','ema20']
    assert d['unmatched_ma_driver'] and d['stop_driver']==['ma20']


def test_prefix_and_future_perturbation():
    f,s=fixture()
    base=explain_setup('X',f.loc[:s.date],s)
    f.loc[f.index>s.date,['high','low','close','volume']]=1e9
    assert explain_setup('X',f,s)==base


def test_empty_pullback_is_unknown():
    f,s=fixture()
    f.loc[f.index[-7],'high']=108.
    assert explain_setup('X',f,s)['phase_quiet'] is None


@pytest.mark.parametrize('issue',['missing','estimated','zero'])
def test_no_inference_from_defects(issue):
    f,s=fixture()
    if issue=='missing':
        f=f.drop(f.index[-9])
    elif issue=='zero':
        f.loc[f.index[-9],'volume']=0
    else:
        f.loc[f.index[-9],'est_bar']=True
    a=explain_setup('X',f,s)
    assert a['evidence_status']=='UNKNOWN' and a['phase_quiet'] is None


@pytest.mark.parametrize('field',['stop','anchor'])
def test_claimed_structure_must_match(field):
    f,s=fixture()
    setattr(s,field,110.)
    with pytest.raises(ValueError):
        explain_setup('X',f,s)


def trades():
    f=pd.DataFrame(dict(ticker=['X','Y','Z'],signal_date=['2023-01-03','2023-01-03','2023-02-01'],
        entry_date=['2023-01-04','2023-01-04','2023-02-02'],exit_date=['2023-01-05','2023-01-06','2023-02-03'],
        side=['LONG']*3,net_r=[-1.,-.2,3.]))
    return f


def test_win_rate_bounds_and_month_concentration():
    d=quality_report(trades(),1)
    assert d['win_fraction_bounds']==[.25,.5] and d['win_fraction']==1/3
    assert d['net_r']['mean']==pytest.approx(.6)
    assert d['worst_leave_one_month_mean']==pytest.approx(-.6)
    assert d['mean_without_best']==pytest.approx(-.6)
    assert not d['verified_signal']


def test_no_fills_no_win_rate():
    d=quality_report(trades().iloc[:0],0)
    assert d['win_fraction_bounds'] is None and d['net_r']['mean'] is None
    assert quality_report(trades().iloc[:0],2)['win_fraction_bounds']==[0,1]


def test_duplicate_trade_not_counted():
    f=trades()
    with pytest.raises(ValueError):
        quality_report(pd.concat([f,f]))


@pytest.mark.parametrize('bad',['orphan','status','entry','duplicate'])
def test_ledger_reconciles_exactly_once(bad):
    f=trades().iloc[:1].copy()
    sig=f.rename(columns={'signal_date':'date'}).assign(state='READY')
    audit=f[['signal_date','side','entry_date']].assign(status='CLOSED')
    f.attrs['audit']=audit
    assert reconcile(sig,f)['CLOSED']==1
    if bad=='orphan':
        sig=sig.iloc[:0]
    if bad=='status':
        audit.loc[0,'status']='SKIPPED'
    if bad=='entry':
        audit.loc[0,'entry_date']='2023-01-05'
    if bad=='duplicate':
        sig=pd.concat([sig,sig])
    with pytest.raises(ValueError):
        reconcile(sig,f)


def blind():
    a=pd.DataFrame(dict(case_id=list('abcdefg'),ticker=list('ABCDEFG'),side='LONG',asof='2023-01-04'))
    b=pd.DataFrame(dict(case_id=a.case_id,review_a=['YES','YES','NO','NO','YES','YES','UNKNOWN'],
                        review_b=['YES','YES','NO','NO','NO','YES','YES']))
    c=pd.DataFrame(dict(case_id=a.case_id,call=['YES','NO','YES','NO','YES','UNKNOWN','NO']))
    return a,b,c


def test_hand_labels_are_not_profit_labels():
    from edge.accuracy import blind_agreement
    a,b,c=blind()
    d=blind_agreement(a,b,c.iloc[::-1])
    assert d['agreed']==5 and d['prediction_coverage']==.8
    assert d['precision']==.5 and d['recall_including_abstentions']==1/3
    assert d['abstained']==d['disagreement']==d['reviewer_unknown']==d['precision_unscored_yes']==1


def test_abstaining_cannot_fake_perfect_precision():
    from edge.accuracy import blind_agreement
    a,b,c=blind()
    d=blind_agreement(a,b,c.assign(call='UNKNOWN'))
    assert d['precision'] is None and d['prediction_coverage']==0 and d['recall_including_abstentions']==0


@pytest.mark.parametrize('issue',['missing','future','duplicate','bad_label'])
def test_blind_evaluation_refuses_silent_selection(issue):
    from edge.accuracy import blind_agreement
    a,b,c=blind()
    if issue=='missing':
        c=c.iloc[1:]
    if issue=='future':
        b['net_r']=10.
    if issue=='duplicate':
        a.loc[0,'ticker']='B'
    if issue=='bad_label':
        c.loc[0,'call']='SKIP'
    with pytest.raises(ValueError):
        blind_agreement(a,b,c)
