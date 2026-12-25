"""A research run is spent once it is reserved, so a dropped connection must not lose the reservation or the result."""
import json
from types import SimpleNamespace

import pytest

from edge import ledger
from edge.ledger import Ledger, LedgerError
from test_h07_runner import META, make_remote, runner


def drop_reply(monkeypatch, deliver=True, times=1):
    """`git push` reports an error `times` times; the remote has (deliver) or has not accepted the commit."""
    real, left = ledger._git, [times]

    def flaky(cwd, *args, check=True):
        if args[0] == 'push' and left[0]:
            left[0] -= 1
            if deliver:
                real(cwd, *args, check=False)
            return SimpleNamespace(returncode=1, stdout='', stderr='connection reset')
        return real(cwd, *args, check=check)
    monkeypatch.setattr(ledger, '_git', flaky)


@pytest.mark.parametrize('deliver', [True, False])
def test_dropped_push_neither_burns_nor_doubles_the_locked_test(tmp_path, monkeypatch, deliver):
    _, work = make_remote(tmp_path)
    led = Ledger(work)
    drop_reply(monkeypatch, deliver)
    rid = led.reserve('H07', 'test', META)
    assert [r['run_id'] for r in led.rows()] == [rid]
    drop_reply(monkeypatch, deliver)
    led.complete(rid, {'x': 1}, 'done')
    assert [r['status'] for r in led.rows()] == ['reserved', 'completed'] and led.result(rid)[1] == {'x': 1}
    with pytest.raises(LedgerError, match='只能跑一次'):
        led.reserve('H07', 'test', META)


def test_a_landed_push_is_recognised_even_if_the_next_read_fails(tmp_path, monkeypatch):
    """The reservation arrived, but neither the reply nor the check right after it got through."""
    _, work = make_remote(tmp_path)
    led, real, lost = Ledger(work), ledger._git, []

    def flaky(cwd, *args, check=True):
        if args[0] == 'push' and not lost:
            real(cwd, *args, check=False)
            lost.append('reply')
            return SimpleNamespace(returncode=1, stdout='', stderr='connection reset')
        if args[0] == 'fetch' and lost == ['reply']:
            lost.append('check')
            return SimpleNamespace(returncode=128, stdout='', stderr='could not resolve host')
        return real(cwd, *args, check=check)
    monkeypatch.setattr(ledger, '_git', flaky)
    rid = led.reserve('H07', 'test', META)
    assert lost == ['reply', 'check'] and [r['run_id'] for r in led.rows()] == [rid]


@pytest.mark.parametrize('outage', [2, 3])
def test_a_short_outage_after_the_push_does_not_spend_the_locked_test(tmp_path, monkeypatch, outage):
    """The reservation arrived, the reply did not, and the next `outage` reads fail too. Giving up at once would spend
    the only locked test without reading a price; if the ledger stays away, the message must say what may have happened."""
    _, work = make_remote(tmp_path)
    led, real, failed = Ledger(work), ledger._git, []

    def flaky(cwd, *args, check=True):
        if args[0] == 'push' and not failed:
            real(cwd, *args, check=False)
            failed.append('push')
            return SimpleNamespace(returncode=1, stdout='', stderr='connection reset')
        if args[0] == 'fetch' and 0 < len(failed) <= outage:
            failed.append('fetch')
            return SimpleNamespace(returncode=128, stdout='', stderr='could not resolve host')
        return real(cwd, *args, check=check)
    monkeypatch.setattr(ledger, '_git', flaky)
    monkeypatch.setattr(ledger, 'PAUSE', 0, raising=False)
    if outage == 2:
        rid = led.reserve('H07', 'test', META)
        assert [r['run_id'] for r in led.rows()] == [rid]
    else:
        with pytest.raises(LedgerError, match='可能已经写进去'):
            led.reserve('H07', 'test', META)
        assert len(led.rows()) == 1


def test_result_is_kept_when_the_ledger_cannot_be_reached(tmp_path, monkeypatch, capsys):
    _, work = make_remote(tmp_path)
    led = Ledger(work)
    results = tmp_path / 'results'
    monkeypatch.setattr(runner, 'RESULTS', results)
    monkeypatch.setattr(runner, 'TRIALS', tmp_path / 'TRIALS.csv')
    monkeypatch.setattr(runner, 'verify_preregistration', lambda *a, **k: dict(main_sha='x', prereg_sha256='p' * 64))
    real = runner.load_prefix

    def load(mode, period, refresh):
        data = real('demo', 'test', tickers=['0700.HK', '9988.HK'])
        drop_reply(monkeypatch, deliver=False, times=99)           # the network goes down after the reservation
        return data
    monkeypatch.setattr(runner, 'load_prefix', load)
    monkeypatch.setattr(runner.h07, 'plain_summary', lambda res: '摘要')
    with pytest.raises(LedgerError):
        runner.main(['--period', 'dev'], ledger=led)
    (kept,) = results.iterdir()                                   # not named like a registered record
    assert kept.name.startswith('unregistered-H07-dev-') and json.loads(kept.read_text(encoding='utf-8'))['variants']
    assert kept.name in capsys.readouterr().err and not (tmp_path / 'TRIALS.csv').exists()


def test_the_workflow_uploads_an_unregistered_result():
    text = (runner.ROOT / '.github' / 'workflows' / 'research.yml').read_text(encoding='utf-8')
    assert 'research/results/unregistered-*.json' in text


@pytest.mark.parametrize('damage', ['delete', 'rewrite', 'restore'])
def test_locked_reservation_survives_non_force_history_damage(tmp_path, damage):
    """A regular append-only Git commit must not hide a previous reservation."""
    from test_h07_runner import clone, sh

    bare, work = make_remote(tmp_path)
    led = Ledger(work)
    led.reserve('H07', 'test', META)
    other = clone(tmp_path, bare, 'tamper')
    sh(other, 'checkout', '-q', 'research-ledger')
    path = other / 'trials.csv'
    original = path.read_bytes()
    if damage == 'delete':
        path.unlink()
    else:
        path.write_bytes(original.replace(b',H07,test,', b',H07,dev,'))
    sh(other, 'add', '-A')
    sh(other, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'damaged trials')
    if damage == 'restore':
        path.write_bytes(original)
        sh(other, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qam', 'put it back')
    sh(other, 'push', '-q', 'origin', 'research-ledger')
    before = sh(other, 'rev-parse', 'HEAD').strip()
    # The HEAD CSV alone is not a proof of append-only history, even after the original is restored.
    with pytest.raises(LedgerError, match='历史'):
        led.reserve('H07', 'test', META)
    assert sh(work, 'ls-remote', 'origin', 'refs/heads/research-ledger').split()[0] == before


def test_shallow_main_checkout_can_verify_full_ledger(tmp_path):
    # The Actions checkout is depth 1 on main, not on the separate ledger history.
    from test_h07_runner import sh

    bare, work = make_remote(tmp_path)
    led = Ledger(work)
    rid = led.reserve('H07', 'dev', META)
    led.complete(rid, {'x': 1}, 'done')
    ci = tmp_path / 'ci'
    sh(tmp_path, 'clone', '-q', '--depth', '1', '--branch', 'main', bare.as_uri(), str(ci))
    assert Ledger(ci).result(rid)[1] == {'x': 1}
    Ledger(ci).reserve('H07', 'test', META)


def test_shallow_ledger_history_is_not_proof_of_a_unique_reservation(tmp_path):
    from test_h07_runner import sh

    bare, work = make_remote(tmp_path)
    led = Ledger(work)
    rid = led.reserve('H07', 'test', META)
    led.fail(rid, 'failed')
    shallow = tmp_path / 'shallow'
    sh(tmp_path, 'clone', '-q', '--depth', '1', '--branch', 'research-ledger', bare.as_uri(), str(shallow))
    with pytest.raises(LedgerError, match='历史不完整'):
        Ledger(shallow).rows()


def test_a_later_append_cannot_close_a_malformed_historical_quote(tmp_path):
    """Both Git commits append bytes, but HEAD alone hides a test row in a multiline summary."""
    from test_h07_runner import clone, sh

    bare, work = make_remote(tmp_path)
    led = Ledger(work)
    led.reserve('H07', 'dev', META)
    first = led.rows()[0]
    other = clone(tmp_path, bare, 'tamper')
    sh(other, 'checkout', '-q', 'research-ledger')
    path = other / 'trials.csv'
    failed = ledger.to_csv([dict(first, status='failed', summary='unfinished')]).splitlines(keepends=True)[1]
    hidden = ledger.to_csv([dict(first, period='test', run_id='H07-test-hidden')]).splitlines(keepends=True)[1]
    with path.open('ab') as fh:
        fh.write(failed.replace('unfinished', '"unfinished').encode())
        fh.write(hidden.encode())
    sh(other, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qam', 'incomplete quoted record')
    with path.open('ab') as fh:
        fh.write(b'"\r\n')
    sh(other, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qam', 'close quote')
    sh(other, 'push', '-q', 'origin', 'research-ledger')
    # Strict CSV parsing at HEAD accepts this, but the prior incomplete record is invalid.
    with pytest.raises(LedgerError, match='历史'):
        led.reserve('H07', 'test', META)


def test_an_append_cannot_finish_a_run_without_a_matching_reservation(tmp_path):
    from test_h07_runner import clone, sh

    bare, work = make_remote(tmp_path)
    led = Ledger(work)
    led.reserve('H07', 'dev', META)
    first = led.rows()[0]
    other = clone(tmp_path, bare, 'tamper')
    sh(other, 'checkout', '-q', 'research-ledger')
    row = dict(first, run_id='H07-dev-unknown', status='failed', summary='no reservation exists')
    with (other / 'trials.csv').open('ab') as fh:
        fh.write(ledger.to_csv([row]).splitlines(keepends=True)[1].encode())
    sh(other, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qam', 'orphan finish')
    sh(other, 'push', '-q', 'origin', 'research-ledger')
    with pytest.raises(LedgerError, match='历史'):
        led.reserve('H07', 'test', META)


def test_complete_multiline_reason_is_valid_in_each_historical_commit(tmp_path):
    _, work = make_remote(tmp_path)
    led = Ledger(work)
    led.reserve('H07', 'dev', META)
    reason = 'line one\nline two, "quoted"'
    rid = led.reserve('H07', 'dev', META, reason)
    led.fail(rid, 'stopped')
    assert [r['reason'] for r in led.rows() if r['run_id'] == rid] == [reason, reason]


def push_history(tmp_path, bare, change, name='tamper'):
    """One more ordinary (not forced) commit on the ledger branch."""
    from test_h07_runner import clone, sh
    other = clone(tmp_path, bare, name)
    sh(other, 'checkout', '-q', 'research-ledger')
    change(other)
    sh(other, 'add', '-A')
    sh(other, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'changed')
    sh(other, 'push', '-q', 'origin', 'research-ledger')


def test_a_second_locked_reservation_in_the_file_is_noticed(tmp_path):
    bare, work = make_remote(tmp_path)
    led = Ledger(work)
    led.reserve('H07', 'test', META)
    first = led.rows()[0]

    def twice(other):
        row = dict(first, run_id='H07-test-again', reason='written by hand')
        with (other / 'trials.csv').open('ab') as fh:
            fh.write(ledger.to_csv([row]).splitlines(keepends=True)[1].encode())
    push_history(tmp_path, bare, twice)
    with pytest.raises(LedgerError, match='重复预约'):
        led.rows()


def test_an_unfinished_last_line_is_not_extended(tmp_path):
    bare, work = make_remote(tmp_path)
    led = Ledger(work)
    led.reserve('H07', 'dev', META)
    first = led.rows()[0]

    def cut(other):
        row = ledger.to_csv([dict(first, status='failed', summary='x')]).splitlines(keepends=True)[1].rstrip()
        with (other / 'trials.csv').open('ab') as fh:
            fh.write(row.encode())
    push_history(tmp_path, bare, cut)
    with pytest.raises(LedgerError, match='末行'):
        led.reserve('H07', 'dev', META, 'again')


def test_a_merge_commit_cannot_bring_in_another_history(tmp_path):
    from test_h07_runner import clone, sh
    bare, work = make_remote(tmp_path)
    led = Ledger(work)
    led.reserve('H07', 'dev', META)
    other = clone(tmp_path, bare, 'merge')
    sh(other, 'checkout', '-q', 'research-ledger')
    ident = ('-c', 'user.name=t', '-c', 'user.email=t@t')
    sh(other, 'checkout', '-qb', 'side')
    sh(other, *ident, 'commit', '-q', '--allow-empty', '-m', 'side')
    sh(other, 'checkout', '-q', 'research-ledger')
    sh(other, *ident, 'commit', '-q', '--allow-empty', '-m', 'main line')
    sh(other, *ident, 'merge', '-q', '--no-edit', 'side')
    sh(other, 'push', '-q', 'origin', 'research-ledger')
    with pytest.raises(LedgerError, match='线性'):
        led.rows()


@pytest.mark.parametrize('field, value', [('result_file', 'results/other.json'), ('result_sha256', 'abc')])
def test_a_finished_run_must_point_at_its_own_result(tmp_path, field, value):
    bare, work = make_remote(tmp_path)
    led = Ledger(work)
    rid = led.reserve('H07', 'dev', META)
    first = led.rows()[0]

    def finish(other):
        row = dict(first, status='completed', result_file=f'results/{rid}.json', result_sha256='0' * 64)
        with (other / 'trials.csv').open('ab') as fh:
            fh.write(ledger.to_csv([dict(row, **{field: value})]).splitlines(keepends=True)[1].encode())
    push_history(tmp_path, bare, finish)
    with pytest.raises(LedgerError, match='结果路径或哈希'):
        led.rows()


def test_the_test_repositories_ignore_the_git_settings_of_this_computer(tmp_path, monkeypatch):
    from test_h07_runner import sh
    (tmp_path / '.gitconfig').write_text('[commit]\n\tgpgsign = true\n[gpg]\n\tprogram = no-such-program\n', encoding='utf-8')
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('USERPROFILE', str(tmp_path))
    sh(tmp_path, 'init', '-q', 'repo')
    sh(tmp_path / 'repo', '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'unsigned')
