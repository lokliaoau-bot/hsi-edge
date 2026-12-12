"""Forward journal: append-only, first record of a trading day wins, synthetic data refused."""
import pytest

from edge import journal


def payload(date='2026-12-11', mode='live', states=('READY', 'WATCH', 'NO_SETUP')):
    rank = [dict(ticker=f'{i:04d}.HK', code=f'{i:05d}', side='LONG', state=s, score=80, close=10.0 + i, stop=9.5,
                 target=11.5, stop_pct=0.05, anchor=9.8, break_date='2026-12-01', gates=['trigger', 'score'] if s == 'WATCH' else [])
            for i, s in enumerate(states, start=1)]
    return dict(meta=dict(data_date=date, built_utc=f'{date}T10:45:00+00:00', mode=mode, code='abc1234',
                          strategy=dict(id='B3', version='B3-v0.2-r3')),
                quality=dict(requested=95, covered=92), rank=rank)


def lines(path):
    return path.read_text(encoding='utf-8').splitlines()


def test_make_input_keeps_only_candidates():
    inp = journal.make_input(payload())
    assert [c['state'] for c in inp['candidates']] == ['READY', 'WATCH']
    assert inp['candidates'][1]['gates'] == 'trigger;score'
    assert inp['strategy_version'] == 'B3-v0.2-r3' and inp['mode'] == 'live'


def test_first_record_wins_and_files_only_grow(tmp_path):
    assert journal.append(journal.make_input(payload()), tmp_path) == 'recorded'
    signals = (tmp_path / 'signals.csv').read_bytes()
    # second run on the same trading day (the 21:40 retry) with different candidates: not recorded
    assert journal.append(journal.make_input(payload(states=('READY', 'READY'))), tmp_path) == 'duplicate'
    assert (tmp_path / 'signals.csv').read_bytes() == signals
    assert journal.append(journal.make_input(payload('2026-12-14')), tmp_path) == 'recorded'
    after = (tmp_path / 'signals.csv').read_bytes()
    assert after.startswith(signals) and len(lines(tmp_path / 'signals.csv')) == 1 + 2 + 2
    runs = lines(tmp_path / 'runs.csv')
    assert len(runs) == 1 + 3 and runs[2].endswith(',duplicate')


def test_day_without_candidates_is_recorded_once(tmp_path):
    empty = journal.make_input(payload(states=('NO_SETUP',)))
    assert journal.append(empty, tmp_path) == 'recorded'
    assert journal.append(empty, tmp_path) == 'duplicate'
    assert journal.summary(tmp_path) == dict(days=1, first='2026-12-11', last='2026-12-11', ready=0, watch=0)


def test_older_trading_day_is_stale(tmp_path):
    journal.append(journal.make_input(payload('2026-12-14')), tmp_path)
    assert journal.append(journal.make_input(payload('2026-12-11')), tmp_path) == 'stale'
    assert journal.summary(tmp_path)['days'] == 1


def test_demo_data_and_bad_input_refused(tmp_path):
    with pytest.raises(ValueError, match='only live'):
        journal.append(journal.make_input(payload(mode='demo')), tmp_path)
    bad = journal.make_input(payload())
    bad['strategy_version'] = None
    with pytest.raises(ValueError, match='strategy_version'):
        journal.append(bad, tmp_path)
    assert not (tmp_path / 'runs.csv').exists()


def test_summary_counts(tmp_path):
    assert journal.summary(tmp_path) is None
    journal.append(journal.make_input(payload()), tmp_path)
    journal.append(journal.make_input(payload('2026-12-14', states=('READY', 'READY', 'WATCH'))), tmp_path)
    assert journal.summary(tmp_path) == dict(days=2, first='2026-12-11', last='2026-12-14', ready=3, watch=2)


def test_cli_append_and_summary(tmp_path, capsys):
    import json
    src = tmp_path / 'in.json'
    src.write_text(json.dumps(journal.make_input(payload())), encoding='utf-8')
    assert journal.main(['append', str(src), str(tmp_path / 'j')]) == 0
    assert journal.main(['summary', str(tmp_path / 'j')]) == 0
    assert '"days": 1' in capsys.readouterr().out
