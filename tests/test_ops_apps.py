"""What a person types: the packages README tells to install, and the command line scan."""
import ast
import json
from pathlib import Path
import sys

from packaging.requirements import Requirement

from edge.data import StaleDataError
import scan_cli

ROOT = Path(__file__).resolve().parents[1]


def test_the_core_list_has_every_package_the_code_and_the_tests_import():
    """README: install requirements-core.txt, then run pytest. Without requests that ended in 3 collection errors, and with an
    old yfinance (before 1.6) asking Yahoo again did not work."""
    names = {'yaml': 'pyyaml', 'exchange_calendars': 'exchange-calendars', 'starlette': 'fastapi', 'pydantic': 'fastapi', 'packaging': 'pytest'}
    apart = {'playwright', 'coverage', 'hypothesis'}                  # browser_smoke.py, mutate.py; skipped without
    files = [p for folder in ('.', 'edge', 'qa', 'research', 'scripts', 'tests') for p in (ROOT / folder).glob('*.py')]
    own = {p.stem for p in files} | {p.parent.name for p in files} | set(sys.stdlib_module_names)
    used = set()
    for path in files:
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                used |= {a.name.split('.')[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and not node.level:
                used.add(node.module.split('.')[0])
    core = {r.name: r.specifier for r in map(Requirement, listed('requirements-core.txt'))}
    assert {names.get(n, n) for n in used - own - apart} <= set(core)
    locked = dict(line.rstrip(' \\').split('==') for line in listed('requirements-lock.txt') if '==' in line)
    assert all(locked[name] in versions for name, versions in core.items())


def test_the_command_line_creates_the_folder_and_says_why_a_scan_failed(monkeypatch, capsys, tmp_path):
    """A missing folder was only noticed after the whole download, and a failed download ended in a traceback."""
    scan, out = scan_cli.scan_market, tmp_path / 'new' / 'folder' / 'scan.csv'
    monkeypatch.setattr(scan_cli, 'scan_market', lambda mode, refresh: scan(mode, ['0700.HK', '9988.HK'], refresh))
    monkeypatch.setattr(sys, 'argv', ['scan_cli.py', '--out', str(out)])
    assert scan_cli.main() == 0 and out.read_text(encoding='utf-8-sig').count('.HK') == 2
    assert json.loads(Path(f'{out}.quality.json').read_text(encoding='utf-8'))['covered'] == 2

    def offline(*_, **__):
        raise StaleDataError('读取恒指行情失败')
    monkeypatch.setattr(scan_cli, 'scan_market', offline)
    assert scan_cli.main() == 1 and capsys.readouterr().err == '扫描失败：读取恒指行情失败\n'


def listed(name):
    return [s for s in (ROOT / name).read_text(encoding='utf-8').splitlines() if s and s[0] not in '#- ']
