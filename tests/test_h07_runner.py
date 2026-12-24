"""H07 real-data runner guards (Codex review of PR #13, P0-1..P0-4).

Every test uses a local bare git repository as the remote; nothing touches GitHub or Yahoo.
"""
import functools
import hashlib
import importlib.util
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from edge import h07
from edge.calendar import sessions
from edge.ledger import Ledger, LedgerError

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('h07_exits_runner', ROOT / 'research' / 'h07_exits.py')
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)

PREREG_OK = '# 预注册\n\n## 通用设定\n门槛……\n\n## 假设清单\n表……\n\n## H07 趋势离场（登记）\n\n### H07 数据隔离与口径补充\n规则……\n'


def sh(cwd, *args):
    # The test repositories must not depend on this computer's line-ending settings.
    return subprocess.run(['git', '-c', 'core.autocrlf=false', *args], cwd=cwd, check=True, capture_output=True,
                          encoding='utf-8').stdout


@functools.cache
def seeded_remote(prereg):
    """The bare repository of make_remote(). Seven git processes per test took longer than the tests."""
    folder = tempfile.TemporaryDirectory(prefix='h07-remote-', ignore_cleanup_errors=True)   # lives as long as the cache
    bare, seed = Path(folder.name) / 'origin.git', Path(folder.name) / 'seed'
    sh(folder.name, 'init', '-q', '--bare', '-b', 'main', str(bare))
    sh(folder.name, 'init', '-q', '-b', 'main', str(seed))
    (seed / 'research').mkdir()
    (seed / 'research' / 'PREREGISTRATION.md').write_bytes(prereg.encode())
    sh(seed, 'add', '-A')
    sh(seed, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'seed')
    sh(seed, 'remote', 'add', 'origin', str(bare))
    sh(seed, 'push', '-q', 'origin', 'main')
    return folder, bare


def make_remote(tmp_path, prereg=PREREG_OK):
    """Bare 'origin' with main holding research/PREREGISTRATION.md, plus one clone of it."""
    bare = Path(shutil.copytree(seeded_remote(prereg)[1], tmp_path / 'origin.git'))
    return bare, clone(tmp_path, bare, 'work')


def clone(tmp_path, bare, name):
    path = tmp_path / name
    sh(tmp_path, 'clone', '-q', str(bare), str(path))
    return path


# ---------- P0-2: pre-registration verified against the live remote main ----------

def test_verified_prereg_returns_main_sha_and_hash(tmp_path):
    _, work = make_remote(tmp_path)
    meta = runner.verify_preregistration(work, expect_repo=None)
    assert meta['main_sha'] == sh(work, 'rev-parse', 'origin/main').strip()
    assert meta['prereg_file_sha256'] == hashlib.sha256(PREREG_OK.encode()).hexdigest()
    assert meta['prereg_sha256'] == hashlib.sha256(runner.h07_rules(PREREG_OK).encode()).hexdigest()


def test_stale_remote_tracking_ref_is_refused(tmp_path):
    bare, work = make_remote(tmp_path)
    other = clone(tmp_path, bare, 'other')
    (other / 'x.txt').write_text('later', encoding='utf-8')
    sh(other, 'add', '-A')
    sh(other, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'later')
    sh(other, 'push', '-q', 'origin', 'main')                 # work's origin/main is now stale
    with pytest.raises(runner.Refused, match='git fetch'):
        runner.verify_preregistration(work, expect_repo=None)


def test_unfetched_main_is_refused(tmp_path):
    _, work = make_remote(tmp_path)
    sh(work, 'update-ref', '-d', 'refs/remotes/origin/main')
    with pytest.raises(runner.Refused):
        runner.verify_preregistration(work, expect_repo=None)


def test_locally_altered_prereg_is_refused(tmp_path):
    _, work = make_remote(tmp_path)
    (work / 'research' / 'PREREGISTRATION.md').write_text(PREREG_OK.replace('规则', '放宽的规则'), encoding='utf-8')
    with pytest.raises(runner.Refused, match='不一致'):
        runner.verify_preregistration(work, expect_repo=None)


def test_main_without_isolation_section_is_refused(tmp_path):
    _, work = make_remote(tmp_path, prereg='# 预注册\n\n## 通用设定\n门槛……\n\n## H07 趋势离场（登记）\n同标题，不同条款\n')
    with pytest.raises(runner.Refused, match='预注册合并以后'):
        runner.verify_preregistration(work, expect_repo=None)


def test_wrong_remote_repository_is_refused(tmp_path):
    _, work = make_remote(tmp_path)
    with pytest.raises(runner.Refused, match='不是'):
        runner.verify_preregistration(work, expect_repo='github.com/lokliaoau-bot/hsi-edge')


# ---------- P0-3: shared, atomic, append-only ledger ----------

META = dict(code_sha='abc', main_sha='def', prereg_sha256='p' * 64, code_hash='c' * 64)


def test_locked_test_period_can_be_reserved_once_ever(tmp_path):
    _, work = make_remote(tmp_path)
    led = Ledger(work)
    rid = led.reserve('H07', 'test', META)
    led.fail(rid, 'crashed')                                     # a failed attempt still counts
    with pytest.raises(LedgerError, match='只能跑一次'):
        led.reserve('H07', 'test', META)


def test_two_machines_racing_for_the_test_period_only_one_wins(tmp_path):
    bare, work = make_remote(tmp_path)
    a, b = Ledger(work), Ledger(clone(tmp_path, bare, 'machine-b'))
    a.reserve('H07', 'test', META)
    with pytest.raises(LedgerError):                              # b fetches first, sees a's row
        b.reserve('H07', 'test', META)
    rows = Ledger(clone(tmp_path, bare, 'auditor')).rows()
    assert [r['period'] for r in rows] == ['test']


def test_lost_push_race_rechecks_the_rules(tmp_path, monkeypatch):
    """b read the ledger before a pushed; b's push is rejected, b re-reads and must refuse."""
    bare, work = make_remote(tmp_path)
    a, b = Ledger(work), Ledger(clone(tmp_path, bare, 'machine-b'))
    state = {'first': True}
    # a reserves between b's read and b's push: emulate by letting b read an empty ledger once
    original_checkout = Ledger._checkout

    def checkout_and_interleave(self, tmp):
        w = original_checkout(self, tmp)
        if self is b and state['first']:
            state['first'] = False
            a.reserve('H07', 'test', META)                        # lands on the remote now
        return w
    monkeypatch.setattr(Ledger, '_checkout', checkout_and_interleave)
    with pytest.raises(LedgerError, match='只能跑一次'):
        b.reserve('H07', 'test', META)
    assert [r['run_id'][:8] for r in Ledger(clone(tmp_path, bare, 'auditor')).rows()] == ['H07-test']


def test_dev_rerun_needs_a_reason_and_records_it(tmp_path):
    _, work = make_remote(tmp_path)
    led = Ledger(work)
    led.reserve('H07', 'dev', META)
    with pytest.raises(LedgerError, match='理由'):
        led.reserve('H07', 'dev', META)
    rid = led.reserve('H07', 'dev', META, reason='修了 X 的 bug')
    assert [r['reason'] for r in led.rows() if r['run_id'] == rid] == ['修了 X 的 bug']


def test_results_are_written_once_and_hash_checked(tmp_path):
    bare, work = make_remote(tmp_path)
    led = Ledger(work)
    rid = led.reserve('H07', 'dev', META)
    led.complete(rid, {'hypothesis': 'H07', 'x': 1}, 'done')
    row, res = led.result(rid)
    assert res == {'hypothesis': 'H07', 'x': 1} and row['status'] == 'completed'
    with pytest.raises(LedgerError, match='已经结束'):
        led.complete(rid, {'x': 2}, 'again')
    # tamper with the stored result on the remote: the hash check must refuse it
    other = clone(tmp_path, bare, 'tamper')
    sh(other, 'checkout', '-q', 'research-ledger')
    (other / row['result_file']).write_text('{"hypothesis": "H07", "x": 99}', encoding='utf-8')
    sh(other, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qam', 'tamper')
    sh(other, 'push', '-q', 'origin', 'research-ledger')
    with pytest.raises(LedgerError, match='哈希'):
        led.result(rid)


# ---------- P0-4: test period only from a trusted, re-derived development result ----------

def stats(n, mean, t):
    return dict(n=n, mean=mean, t=t)


def dev_result(selected_pass=True):
    good = dict(delta=stats(250, .15, 3.0), delta_cost15=stats(250, .12, 2.6), own=stats(400, .05, 1.0),
                own_cost15=stats(400, .02, .4), delta_halves={h: stats(120, .1, 2) for h in h07.HALVES})
    bad = dict(good, delta=stats(250, .01, .1))
    res = dict(hypothesis='H07', period='dev', mode='live',
               variants={'E01': dict(own=stats(400, -.2, -3)), 'E02a': bad, 'E02b': good if selected_pass else bad, 'E02c': bad})
    res['decision'] = h07.decide(res)
    return res


def ledger_with_dev(tmp_path, res, meta=META):
    _, work = make_remote(tmp_path)
    led = Ledger(work)
    # A run produced by the verified runner binds its own identity to the reservation.
    meta = dict(meta, code_sha=meta['main_sha'])
    rid = led.reserve('H07', 'dev', meta)
    led.complete(rid, dict(res, run_id=rid, **meta), 'dev')
    return led, rid


def test_trusted_dev_returns_the_recomputed_selection(tmp_path):
    led, rid = ledger_with_dev(tmp_path, dev_result())
    selected, decision = runner.trusted_dev(led, rid, META)
    assert selected == 'E02b' and decision['per_variant']['E02b']['hypothesis']


@pytest.mark.parametrize('forge', ['claims_E01', 'claims_failed_variant', 'other_prereg', 'other_code', 'not_live', 'no_pass'])
def test_forged_or_mismatched_dev_result_cannot_unlock_the_test_period(tmp_path, forge):
    res, meta = dev_result(), dict(META)
    if forge == 'claims_E01':
        res['decision'] = dict(res['decision'], selected='E01')
    elif forge == 'claims_failed_variant':
        res['decision'] = dict(res['decision'], selected='E02a')
    elif forge == 'not_live':
        res['mode'] = 'demo'
    elif forge == 'no_pass':
        res = dev_result(selected_pass=False)
    led, rid = ledger_with_dev(tmp_path, res)
    if forge == 'other_prereg':
        meta['prereg_sha256'] = 'q' * 64
    if forge == 'other_code':
        meta['code_hash'] = 'd' * 64
    with pytest.raises(runner.Refused):
        runner.trusted_dev(led, rid, meta)


def test_a_json_file_alone_cannot_unlock_the_test_period(tmp_path, monkeypatch, capsys):
    _, work = make_remote(tmp_path)
    monkeypatch.setattr(runner, 'verify_preregistration', lambda *a, **k: dict(main_sha='x', prereg_sha256='p' * 64))
    monkeypatch.setattr(runner, 'load_prefix', lambda *a, **k: pytest.fail('must not read data'))
    assert runner.main(['--period', 'test', '--dev-run-id', 'H07-dev-made-up'], ledger=Ledger(work)) == 2
    assert Ledger(work).rows() == []                              # nothing reserved


def test_unverified_prereg_reads_no_data_and_reserves_nothing(tmp_path, monkeypatch, capsys):
    _, work = make_remote(tmp_path)

    def refuse(*a, **k):
        raise runner.Refused('未运行：远端 main 上的预注册还没有 H07。预注册合并以后才能跑真实数据。')
    monkeypatch.setattr(runner, 'verify_preregistration', refuse)
    monkeypatch.setattr(runner, 'load_prefix', lambda *a, **k: pytest.fail('must not read data'))
    assert runner.main(['--period', 'dev'], ledger=Ledger(work)) == 2
    assert '预注册合并以后' in capsys.readouterr().err and Ledger(work).rows() == []


def test_reservation_comes_before_data_and_a_crash_is_recorded(tmp_path, monkeypatch):
    _, work = make_remote(tmp_path)
    led = Ledger(work)
    monkeypatch.setattr(runner, 'verify_preregistration', lambda *a, **k: dict(main_sha='x', prereg_sha256='p' * 64))

    def crash(*a, **k):
        assert [r['status'] for r in led.rows()] == ['reserved']  # reserved BEFORE any data is read
        raise RuntimeError('download died')
    monkeypatch.setattr(runner, 'load_prefix', crash)
    with pytest.raises(RuntimeError):
        runner.main(['--period', 'dev'], ledger=led)
    assert [r['status'] for r in led.rows()] == ['reserved', 'failed']


# ---------- P0-1: data enters the development period only as a pre-cutoff prefix ----------

def synth(ticker, end='2026-12-11', start='2019-01-02'):
    idx = sessions(start, end)
    rng = np.random.default_rng(int.from_bytes(hashlib.sha256(ticker.encode()).digest()[:4], 'little'))
    c = 100 * np.exp(np.cumsum(rng.normal(.0004, .014, len(idx))))
    o = c * np.exp(rng.normal(0, .004, len(idx)))
    return pd.DataFrame({'open': o, 'high': np.maximum(o, c) * 1.008, 'low': np.minimum(o, c) * .992, 'close': c,
                         'volume': rng.integers(800_000, 4_000_000, len(idx)).astype(float)}, index=idx)


def loader_factory(break_2026=None):
    def load(t, mode, refresh):
        f = synth(t)
        if t == '9988.HK' and break_2026 == 'missing_last':
            f = f.iloc[:-1]                                       # latest 2026 bar missing
        elif t == '9988.HK' and break_2026 == 'suspended':
            f.loc[f.index > '2026-10-01', 'volume'] = 0.          # suspended for months in 2026
        elif t == '9988.HK' and break_2026 == 'garbage_2026':
            f.loc[f.index > '2026-01-01', ['open', 'high', 'low', 'close']] *= 7
        return f
    return load


@pytest.mark.parametrize('break_2026', ['missing_last', 'suspended', 'garbage_2026'])
def test_2026_data_problems_cannot_change_the_development_sample(break_2026):
    tickers = ['0700.HK', '9988.HK', '0005.HK']
    base = runner.load_prefix('live', 'dev', loader=loader_factory(), tickers=tickers)
    other = runner.load_prefix('live', 'dev', loader=loader_factory(break_2026), tickers=tickers)
    assert sorted(base[0]) == sorted(other[0]) == sorted(tickers) and base[2] == other[2] == {}
    for t in tickers:
        assert base[0][t].index[-1] <= pd.Timestamp('2023-12-31')
        pd.testing.assert_frame_equal(base[0][t], other[0][t])
        pd.testing.assert_frame_equal(base[1][t], other[1][t])


def test_failed_stocks_are_recorded_not_silently_dropped():
    def load(t, mode, refresh):
        if t == '9988.HK':
            raise TimeoutError('yahoo timeout')
        return synth(t)
    feats, sigs, failures, _ = runner.load_prefix('live', 'dev', loader=load, tickers=['0700.HK', '9988.HK'])
    assert list(feats) == ['0700.HK'] and 'TimeoutError' in failures['9988.HK']


def test_benchmark_is_cut_before_features():
    seen = {}

    def load(t, mode, refresh):
        f = synth(t)
        if t == '^HSI':
            seen['bench_last'] = f.index[-1]
        return f
    feats, _, _, data_date = runner.load_prefix('live', 'dev', loader=load, tickers=['0700.HK'])
    assert seen['bench_last'] > pd.Timestamp('2024-01-01')          # the loader returned 2026 rows ...
    assert data_date == pd.Timestamp('2023-12-29') == feats['0700.HK'].index[-1]   # ... none were used


# ---------- the real Yahoo read path (only yfinance is faked) ----------

class FakeYahoo:
    """Stands in for the yfinance module. `ignore_end` returns rows after the requested end too."""
    def __init__(self, anomaly=None, ignore_end=True):
        self.anomaly, self.ignore_end, self.calls = anomaly, ignore_end, []

    def Ticker(self, ticker):
        fake = self

        class T:
            def history(self, start, end, **kw):
                fake.calls.append((ticker, end))
                f = synth(ticker)
                out = pd.DataFrame({'Open': f.open.to_numpy(), 'High': f.high.to_numpy(), 'Low': f.low.to_numpy(),
                                    'Close': f.close.to_numpy(), 'Adj Close': f.close.to_numpy(),
                                    'Volume': f.volume.to_numpy()}, index=f.index.tz_localize('Asia/Hong_Kong'))
                d = pd.Timestamp('2026-06-01', tz='Asia/Hong_Kong')
                if fake.anomaly == 'bad_factor':
                    out.loc[d, 'Adj Close'] = out.loc[d, 'Close'] * 2      # factor 2: adjust_dividends would refuse
                elif fake.anomaly == 'non_session':
                    out.loc[pd.Timestamp('2026-06-06', tz='Asia/Hong_Kong')] = out.loc[d]   # a Saturday bar
                    out = out.sort_index()
                elif fake.anomaly == 'nan_2026':
                    out.loc[d, ['Open', 'Close', 'Adj Close']] = np.nan
                if not fake.ignore_end:
                    out = out.loc[:pd.Timestamp(end, tz='Asia/Hong_Kong') - pd.Timedelta(days=1)]
                return out
        return T()


@pytest.mark.parametrize('anomaly', ['bad_factor', 'non_session', 'nan_2026'])
def test_real_read_path_ignores_bad_2026_rows(monkeypatch, tmp_path, anomaly):
    import sys
    from edge.data import get_history
    monkeypatch.setitem(sys.modules, 'yfinance', FakeYahoo())
    clean_hist = get_history('9988.HK', '2023-12-29', refresh=True, db_path=tmp_path / 'p.sqlite')
    monkeypatch.setitem(sys.modules, 'yfinance', FakeYahoo(anomaly))
    bad_hist = get_history('9988.HK', '2023-12-29', refresh=True, db_path=tmp_path / 'p.sqlite')
    pd.testing.assert_frame_equal(clean_hist, bad_hist)
    assert bad_hist.index[-1] == pd.Timestamp('2023-12-29')
    # the scanner path still refuses the same source: the protection is specific to research reads
    from edge.data import get_prices
    if anomaly == 'bad_factor':
        with pytest.raises(ValueError):
            get_prices('9988.HK', 'live', True, now=pd.Timestamp('2026-12-12', tz='UTC'), db_path=tmp_path / 'q.sqlite')


def test_research_download_asks_only_up_to_the_cutoff_and_writes_no_cache(monkeypatch, tmp_path):
    import sys
    from edge.data import get_history
    fake = FakeYahoo(ignore_end=False)
    monkeypatch.setitem(sys.modules, 'yfinance', fake)
    db = tmp_path / 'p.sqlite'
    get_history('0700.HK', '2023-12-29', refresh=True, db_path=db)
    assert fake.calls == [('0700.HK', '2023-12-30')] and not db.exists()


def test_load_prefix_default_path_uses_research_reads(monkeypatch, tmp_path):
    import sys
    monkeypatch.setitem(sys.modules, 'yfinance', FakeYahoo('bad_factor'))
    feats, sigs, failures, data_date = runner.load_prefix('live', 'dev', True, tickers=['0700.HK', '9988.HK'],
                                                          db_path=tmp_path / 'p.sqlite')
    assert failures == {} and sorted(feats) == ['0700.HK', '9988.HK'] and data_date == pd.Timestamp('2023-12-29')


def test_code_hash_covers_costs_data_list_and_ledger():
    for rel in ('edge/research.py', 'edge/data.py', 'edge/ledger.py', 'data/hsi_constituents.csv', 'edge/h07.py'):
        assert rel in runner.CODE_FILES
    assert len(runner.code_hash()) == 64


@pytest.mark.parametrize('gap', ['same_day_gap', 'missing_last_day', 'extra_saturday'])
def test_incomplete_benchmark_refuses_the_run(gap):
    """Codex bot P1 on 19bedcb: ^HSI and a stock both missing 2023-06-01 must not let the stock pass
    its 61-session completeness gate; the run is refused, like the scanner refuses such a benchmark."""
    def load(t, mode, refresh):
        f = synth(t)
        if gap == 'same_day_gap':
            f = f.drop(pd.Timestamp('2023-06-01'))
        elif gap == 'missing_last_day' and t == '^HSI':
            f = f.drop(pd.Timestamp('2023-12-29'))
        elif gap == 'extra_saturday' and t == '^HSI':
            f.loc[pd.Timestamp('2023-06-03')] = f.loc[pd.Timestamp('2023-06-02')]
            f = f.sort_index()
        return f
    with pytest.raises(ValueError, match='恒指'):
        runner.load_prefix('live', 'dev', loader=load, tickers=['0700.HK'])


def test_later_preregistrations_do_not_lock_h07_out_but_rule_changes_do():
    """The locked test run is bound to the H07 rules (general settings + H07 sections) only."""
    base = runner.h07_rules(PREREG_OK)
    later = PREREG_OK + '\n## S01-v1 首次回调形态\n新策略的规则……\n'          # e.g. PR #15 merged later
    assert runner.h07_rules(later) == base
    assert runner.h07_rules(PREREG_OK.replace('规则……', '放宽的规则……')) != base
    assert runner.h07_rules(PREREG_OK.replace('门槛……', '放宽的门槛……')) != base
    assert runner.h07_rules(PREREG_OK.replace('表……', '表（改了）……')) == base   # the overview table is not a rule
    with pytest.raises(runner.Refused):
        runner.h07_rules('# 预注册\n\n## H07 趋势离场\n只有 H07\n')


def test_real_preregistration_has_the_h07_rule_sections():
    text = (ROOT / 'research' / 'PREREGISTRATION.md').read_text(encoding='utf-8')
    rules = runner.h07_rules(text)
    assert h07.ISOLATION_MARK in rules and '两级结论' in rules and '## 假设清单' not in rules
