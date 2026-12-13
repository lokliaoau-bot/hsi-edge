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
