"""The Streamlit page must describe the prices the scanner actually uses (edge.data.BASIS)."""
import ast
import json
from pathlib import Path
import sys

from packaging.requirements import Requirement
import pytest

from edge.data import BASIS, StaleDataError
import scan_cli

ROOT = Path(__file__).resolve().parents[1]


def test_streamlit_page_says_prices_are_dividend_adjusted():
    text = (ROOT / 'app.py').read_text(encoding='utf-8')
    assert BASIS.startswith('dividend_adjusted') and '已按分红复权' in text and '未做股息复权' not in text


def test_streamlit_page_works_with_the_newest_streamlit_and_says_the_record():
    text = (ROOT / 'app.py').read_text(encoding='utf-8')
    assert 'use_container_width' not in text            # Streamlit removes it "after 2025-12-31"; full width is the default now
    assert '不是买卖建议' in text and '过去是亏钱的' in text and '扣成本后平均每笔亏 0.30R' in text and '做多的成绩会偏好看，做空的会偏难看' in text


def test_streamlit_page_runs(monkeypatch):
    """Skipped in the cloud, which installs no Streamlit. A slippage of 10,000 bps or more ended in a traceback."""
    testing = pytest.importorskip('streamlit.testing.v1')
    monkeypatch.chdir(ROOT)
    at = testing.AppTest.from_file(str(ROOT / 'app.py'), default_timeout=120).run()
    at.sidebar.radio[1].set_value('自选股票').run()
    at.sidebar.button[0].click().run()
    assert not at.exception and '成功 4/4' in at.markdown[0].value and at.json
    costs = [n for n in at.number_input if n.label.startswith(('单边', '年化'))]
    assert [n.max for n in costs] == [1000, 1000, 100]
    for n in costs:
        n.set_value(n.max)
    assert not at.run().exception


def test_the_core_list_has_every_package_the_code_and_the_tests_import():
    """README: install requirements-core.txt, then run pytest. Without requests that ended in 3 collection errors, and with an
    old yfinance (before 1.6) asking Yahoo again did not work."""
    names = {'yaml': 'pyyaml', 'exchange_calendars': 'exchange-calendars', 'starlette': 'fastapi', 'pydantic': 'fastapi', 'packaging': 'pytest'}
    apart = {'streamlit', 'plotly', 'playwright', 'coverage', 'hypothesis'}     # app.py, browser_smoke.py, mutate.py; skipped without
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
    assert '-r requirements-core.txt' in (ROOT / 'requirements.txt').read_text(encoding='utf-8').splitlines()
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
