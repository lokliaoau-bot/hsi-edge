"""RULE_REGISTRY.yaml must describe the code that actually runs; METHODOLOGY.md must stay verbatim."""
import hashlib
import inspect
import re
from pathlib import Path

import yaml

from edge.backtest import simulate
from edge.research import COSTS
import build_site
from edge import data, scanner
from edge.strategy import STRATEGY_ID, STRATEGY_VERSION, Config

ROOT = Path(__file__).resolve().parents[1]
REG = yaml.safe_load((ROOT / 'RULE_REGISTRY.yaml').read_text(encoding='utf-8'))


def test_strategy_version_matches_code():
    assert REG['strategy']['id'] == STRATEGY_ID and REG['strategy']['version'] == STRATEGY_VERSION


def test_rules_complete_and_unique():
    ids = [r['id'] for r in REG['rules']]
    assert len(ids) == len(set(ids))
    for r in REG['rules']:
        assert {'id', 'name_zh', 'evidence', 'formula', 'params', 'code'} <= set(r), r.get('id')
        assert r['evidence'] in {'A', 'B', 'R', 'H', 'E'}, r['id']


def test_registered_parameters_equal_code_defaults():
    cfg, sim = Config(), inspect.signature(simulate).parameters
    checked = 0
    for r in REG['rules']:
        for name, p in (r['params'] or {}).items():
            src, value = p['source'], p['value']
            if src == 'config':
                actual = getattr(cfg, name)
            elif src == 'costs':
                actual = COSTS[name]
            elif src == 'simulate':
                actual = sim[name].default
            else:
                assert src == 'const', (r['id'], name, src)
                for module in (data, build_site, scanner):
                    if hasattr(module, name):
                        assert getattr(module, name) == value, f"{r['id']}.{name}"
                continue
            assert actual == value, f"{r['id']}.{name}: registry {value} != code {actual}"
            checked += 1
    assert checked >= 10


def test_every_config_field_is_registered():
    registered = {n for r in REG['rules'] for n, p in (r['params'] or {}).items() if p['source'] == 'config'}
    assert set(Config.__dataclass_fields__) == registered


def test_referenced_tests_exist():
    names = set(re.findall(r'^def (test_\w+)', '\n'.join(p.read_text(encoding='utf-8') for p in (ROOT / 'tests').glob('test_*.py')), re.M))
    for r in REG['rules']:
        for t in r.get('tests') or []:
            assert t in names, (r['id'], t)


def test_hypotheses_are_preregistered():
    prereg = (ROOT / 'research' / 'PREREGISTRATION.md').read_text(encoding='utf-8')
    for h in [f'H0{i}' for i in range(1, 10)] + [h for r in REG['rules'] for h in r.get('hypotheses') or []]:
        assert f'| {h} |' in prereg or f'| **{h}** |' in prereg, h


def test_methodology_body_is_verbatim():
    text = (ROOT / 'METHODOLOGY.md').read_text(encoding='utf-8')
    recorded = re.search(r'SHA-256 `([0-9a-f]{64})`', text).group(1)
    body = text.split('\n', 4)[4]                     # four header lines, then the original file
    assert hashlib.sha256(body.encode('utf-8')).hexdigest() == recorded
