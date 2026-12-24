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


def test_a_run_usually_starts_after_yahoo_refills_and_before_the_journal_cutoff():
    """On 23 Dec all 95 stocks were blank at 19:20 UTC and back by 23:38; the journal closes at 00:55 UTC."""
    delays = [4.7, 5.0, 5.8, 6.2, 6.3, 6.5, 7.0, 8.2, 8.2, 9.3, 9.4, 17.1, 18.2, 21.3, 21.3]    # hours, 14-23 Dec
    crons = [c['cron'].split() for c in DEPLOY[ON]['schedule']]
    hours = lambda days: [int(h) + int(m) / 60 for m, h, _, _, d in crons if d == days]
    in_time = max(sum(20 <= slot + late < 24.85 for late in delays) for slot in hours('1-5'))
    assert in_time >= 10                                     # 4 of 15 with the 09:17 and 12:47 slots alone
    # A Friday that failed has a last chance on Saturday, whatever the delay, before Monday's cutoff.
    assert max(hours('6')) + max(delays) < 48
    assert all(int(m) for m, *_ in crons)                    # the start of an hour is GitHub's busiest minute
