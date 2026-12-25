"""Real errors that no test runs into: see ruff.toml for what is looked for. ruff is not in requirements-lock.txt, so the
first test is skipped in the daily deploy; the second needs nothing."""
import ast
import importlib.util
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_ruff_finds_no_real_error():
    beside = Path(sys.executable).with_name('ruff')
    ruff = [sys.executable, '-m', 'ruff'] if importlib.util.find_spec('ruff') else [str(beside)] if beside.exists() else [shutil.which('ruff')]
    if not ruff[0]:
        pytest.skip('only needed for tests: pip install ruff==0.17.8')
    r = subprocess.run([*ruff, 'check', '--no-cache', '--output-format', 'concise', '.'], cwd=ROOT, capture_output=True, encoding='utf-8')
    assert r.returncode == 0, r.stdout + r.stderr


def test_no_test_replaces_another_of_the_same_name():
    """The second definition wins and the first is never run, without a word from pytest."""
    for path in ROOT.glob('tests/test_*.py'):
        names = Counter(n.name for n in ast.parse(path.read_text(encoding='utf-8')).body if isinstance(n, ast.FunctionDef))
        assert not [n for n, times in names.items() if times > 1], path.name
