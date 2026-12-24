"""GitHub workflows: who may write what, when the daily build runs, and whether the owner hears about a failure."""
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
FLOWS = {p.stem: yaml.safe_load(p.read_text(encoding='utf-8')) for p in (ROOT / '.github' / 'workflows').glob('*.yml')}
DEPLOY = FLOWS['deploy']
ON = True                                                    # YAML 1.1 reads the key `on` as true


def write_access(flow, job):
    granted = job.get('permissions', flow.get('permissions'))
    return {k for k, v in granted.items() if v == 'write'}


def test_unmerged_branches_cannot_deploy_or_write_the_journal():
    # "Run workflow" offers every branch; deploy and journal both need build, so build is the gate.
    assert DEPLOY['jobs']['build']['if'] == "github.ref == 'refs/heads/main'"
    assert all('build' in (j['needs'] if isinstance(j['needs'], list) else [j['needs']])
               for name, j in DEPLOY['jobs'].items() if name != 'build')
    assert FLOWS['research']['jobs']['h07']['if'] == "github.ref == 'refs/heads/main'"


def test_each_deploy_job_has_only_the_write_access_it_uses():
    access = {name: write_access(DEPLOY, job) for name, job in DEPLOY['jobs'].items()}
    assert access.pop('build') == set()                      # runs every installed package and the tests
    assert access.pop('deploy') == {'pages', 'id-token'}
    assert access.pop('journal') == {'contents'}
    assert write_access(FLOWS['tests'], FLOWS['tests']['jobs']['test']) == set()


def test_shell_steps_never_paste_text_from_outside():
    for name, flow in FLOWS.items():
        for job in flow['jobs'].values():
            for step in job['steps']:
                assert not re.search(r'\$\{\{[^}]*(github\.event|inputs\.|head_ref)', step.get('run', '')), name
                owner = step.get('uses', 'actions/').split('/')[0]
                assert owner in ('actions', 'anthropics'), step['uses']
