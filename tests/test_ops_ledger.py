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
