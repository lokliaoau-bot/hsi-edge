from research import h07_exits as runner


def test_demo_cannot_print_a_locked_result(monkeypatch,capsys):
    monkeypatch.setattr(runner,'load_prefix',lambda *a: ({},{},{},'2026-12-11'))
    monkeypatch.setattr(runner.h07,'evaluate',lambda *a,**k: dict(variants={'E01':dict(own={'n':5})}))
    monkeypatch.setattr(runner.h07,'plain_summary',lambda *a:'锁定检验期结论')
    assert runner.main(['--mode','demo','--period','test']) == 0
    output=capsys.readouterr().out
    assert output.startswith('合成') and '锁定检验期结论' not in output
    assert 'E01' in output and '5' in output
