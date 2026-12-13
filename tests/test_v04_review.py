"""Release safety and evidence reporting regressions for the v0.4 review."""
import pandas as pd
import pytest

import build_site
from edge import scanner
from edge.research import verdict
from test_round3_claude import synthetic


def test_provider_errors_count_towards_stale_gate():
    tickers = ['0700.HK', '9988.HK', '1088.HK', '0005.HK']
    def load(t, *args):
        if t in tickers[1:]:
            raise TimeoutError('upstream request timed out')
        return synthetic(t, end='2026-12-11')
    progress = []
    scan = scanner.scan_market(tickers=tickers, loader=load, progress=progress.append)
    assert set(scan.stale) == set(tickers[1:])
    assert not scan.failed and set(scan.features) == {tickers[0]}
    assert len(progress) == len(tickers) and progress[-1] == 1
    payload = dict(meta=dict(mode='live', data_date='2026-12-11'),
                   quality=dict(covered=len(scan.features), stale=scan.stale, failed=scan.failed))
    assert build_site.release_problem(payload) is not None


def test_empty_provider_result_is_stale():
    def load(t, *args):
        f = synthetic(t, end='2026-12-11')
        return f.iloc[:0] if t == '9988.HK' else f
    scan = scanner.scan_market(tickers=['0700.HK', '9988.HK'], loader=load)
    assert scan.stale == ['9988.HK']


def test_processing_failure_blocks_publication_without_partial_coverage(monkeypatch):
    real_signals = scanner.signals
    calls = 0
    def signals(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError('unexpected computation failure')
        return real_signals(*args, **kwargs)
    monkeypatch.setattr(scanner, 'signals', signals)
    scan = scanner.scan_market(tickers=['0700.HK', '9988.HK'],
                               loader=lambda t, *a: synthetic(t, end='2026-12-11'))
    assert scan.failed == ['9988.HK'] and not scan.stale
    assert set(scan.features) == set(scan.signals) == {'0700.HK'}
    assert set(scan.ranking.ticker) == {'0700.HK'}
    payload = dict(meta=dict(mode='live', data_date='2026-12-11'),
                   quality=dict(covered=1, stale=[], failed=scan.failed))
    assert build_site.release_problem(payload) is not None


@pytest.mark.parametrize('paired_n', [2, 29])
def test_small_matched_sample_cannot_claim_timing_advantage(paired_n):
    v = verdict({'all': dict(n=100, mean=.5, t=3.0),
                 'signal_minus_random': dict(n=paired_n, mean=.4, t=4.0)})
    assert v['level'] == 'none' and '配对样本太少' in v['text']


def test_significantly_worse_timing_reported_as_worse():
    v = verdict({'all': dict(n=100, mean=.1, t=1.0),
                 'signal_minus_random': dict(n=80, mean=-.4, t=-3.0)})
    assert v['level'] == 'bad' and '明显差于随机进场' in v['text']
    assert '80/100' in v['text']


def test_positive_matched_evidence_retains_existing_thresholds():
    v = verdict({'all': dict(n=100, mean=.5, t=3.0),
                 'signal_minus_random': dict(n=30, mean=.4, t=4.0)})
    assert v['level'] == 'good' and '30/100' in v['text']


def test_pooled_reports_pending_and_audit_totals():
    from types import SimpleNamespace
    from edge.research import pooled
    from edge.calendar import sessions
    idx = sessions('2026-11-01', '2026-12-11')
    f = pd.DataFrame(dict(open=100., high=101., low=99., close=100., volume=1e6), index=idx)
    sig = pd.DataFrame([dict(date=idx[-1], side='LONG', score=90, state='READY', close=100., stop=97.)])
    scan = SimpleNamespace(features={'X.HK': f}, signals={'X.HK': sig})
    res = pooled(scan, 5, 3., reps=0)
    assert res['ready'] == 1 and res['pending'] == 1
    assert res['all']['n'] == 0 and res['unresolved'] == 0 and not res['skipped']


def test_pooled_reports_requested_and_completed_controls(monkeypatch):
    from types import SimpleNamespace
    from edge import research
    from test_codex_review_pr1 import short_history
    scan = short_history(66)
    monkeypatch.setattr(research, 'random_control', lambda *a, **k: pd.DataFrame())
    res = research.pooled(scan, 20, 3., reps=5)
    assert res['all']['n'] == 1 and res['ready'] == 1
    assert res['random_control_requested'] == 5
    assert res['random_control_completed'] == 0 and res['random_control_missing'] == 1


def test_zero_variance_is_not_misreported_as_too_few_months():
    v = verdict({'all': dict(n=100, mean=.5, t=None, clusters=12)})
    assert v['level'] == 'none' and '无法得到有效的聚类标准误' in v['text']
    assert '独立的月份太少' not in v['text']


def test_mobile_does_not_misattribute_costs_or_hide_audit():
    html = build_site.TEMPLATE.read_text(encoding='utf-8')
    assert '均值差不是同一笔交易的成本' in html
    assert '平均每笔吃掉约' not in html
    assert '待下一交易日' in html and 'random_control_requested' in html
