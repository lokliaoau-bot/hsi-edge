"""GitHub workflows: who may write what, when the daily build runs, and whether the owner hears about a failure."""
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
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
    assert FLOWS['research']['jobs']['study']['if'] == "github.ref == 'refs/heads/main'"


def test_each_deploy_job_has_only_the_write_access_it_uses():
    access = {name: write_access(DEPLOY, job) for name, job in DEPLOY['jobs'].items()}
    assert access.pop('build') == set()                      # runs every installed package and the tests
    assert access.pop('deploy') == {'pages', 'id-token'}
    assert access.pop('journal') == {'contents'}
    assert all(granted <= {'issues'} for granted in access.values())
    assert write_access(FLOWS['tests'], FLOWS['tests']['jobs']['test']) == set()


def test_shell_steps_never_paste_text_from_outside():
    for name, flow in FLOWS.items():
        for job in flow['jobs'].values():
            for step in job['steps']:
                assert not re.search(r'\$\{\{[^}]*(github\.event|inputs\.|head_ref)', step.get('run', '')), name
                owner = step.get('uses', 'actions/').split('/')[0]
                assert owner in ('actions', 'anthropics'), step['uses']


def test_actions_are_pinned_to_a_commit():
    """A tag can be moved to other code; what runs with our tokens must be a commit somebody has looked at."""
    for path in (ROOT / '.github' / 'workflows').glob('*.yml'):
        for line in path.read_text(encoding='utf-8').splitlines():
            if re.search(r'\buses:', line):
                assert re.search(r'uses: [\w./-]+@[0-9a-f]{40}  # v\d+\.\d+\.\d+$', line), f'{path.name}: {line.strip()}'


def test_every_installed_package_is_checked_against_a_hash():
    """With hashes pip also refuses a package that is not listed, so nothing is installed that nobody has seen."""
    for listed, least in (('requirements-lock.txt', 40), ('requirements-test.txt', 2)):
        lines = [x for x in (ROOT / listed).read_text(encoding='utf-8').splitlines() if x and not x.startswith('#')]
        names = [i for i, x in enumerate(lines) if not x.startswith(' ')]
        assert len(names) >= least and all(re.fullmatch(r'[\w.-]+==[\w.]+ \\', lines[i]) for i in names)
        assert all(re.fullmatch(r'    --hash=sha256:[0-9a-f]{64}( \\)?', x) for i, x in enumerate(lines) if i not in names)
    for name, flow in FLOWS.items():
        for step in (s for job in flow['jobs'].values() for s in job['steps']):
            if 'pip install' in step.get('run', ''):          # the test tools never reach a job that publishes or writes
                allowed = {'pip install -r requirements-lock.txt'} | ({'pip install -r requirements-test.txt'} if name == 'tests' else set())
                assert step['run'].strip() in allowed, name
    assert FLOWS['tests']['permissions'] == {'contents': 'read'}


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


def test_claude_never_runs_code_from_a_fork_with_write_access():
    jobs = FLOWS['claude']['jobs']
    assert "author_association == 'OWNER'" in jobs['mention']['if']
    assert 'head.repo.full_name == github.repository' in jobs['review']['if']
    first = jobs['mention']['steps'][0]                      # a comment event does not say where the PR comes from
    assert first['if'] == 'github.event.issue.pull_request' and '.head.repo.full_name' in first['run']
    assert not any(ON in f and 'pull_request_target' in f[ON] for f in FLOWS.values())


def test_claude_with_write_access_never_reads_what_a_stranger_wrote():
    """Everybody can comment on a public issue. The action's own filter passes every author when the list is empty."""
    job = FLOWS['claude']['jobs']['mention']
    assert "github.event.issue.author_association == 'OWNER' || github.event.issue.user.login == 'github-actions[bot]'" in job['if']
    action = next(s for s in job['steps'] if s.get('uses', '').startswith('anthropics/'))
    readers = action['with']['include_comments_by_actor'].split(',')
    assert readers == ['${{ github.repository_owner }}', 'chatgpt-codex-connector[bot]', 'github-actions[bot]', 'claude[bot]']


# ---------- a failed build must reach the owner (12 failures from 16 to 22 December did not) ----------

FAKE_GH = """import json, os, sys
with open(os.environ['GH_LOG'], 'a', encoding='utf-8') as log:
    log.write(json.dumps(sys.argv[1:]) + chr(10))
if sys.argv[1] == 'api' and '/comments' in sys.argv[2]:
    print(os.environ['OWN_COMMENTS'])
elif sys.argv[1] == 'api' and os.environ['OPEN_ISSUE']:
    number, created = os.environ['OPEN_ISSUE'].split()
    print(number, created if 'created_at' in sys.argv[-1] else os.environ['LAST_ACTIVITY'] or created)
"""
HOURS_AGO = lambda n: (datetime.now(timezone.utc) - timedelta(hours=n)).strftime('%Y-%m-%dT%H:%M:%SZ')


def alert(tmp_path, site, journal, open_issue='', own_comments=0, last_activity=''):
    """Run the workflow's own shell step with a stand-in for `gh`; returns the calls that change something."""
    (tmp_path / 'fake_gh.py').write_text(FAKE_GH, encoding='utf-8')
    gh = tmp_path / 'gh'
    gh.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{tmp_path / "fake_gh.py"}" "$@"\n', encoding='utf-8')
    gh.chmod(0o755)
    step = DEPLOY['jobs']['alert']['steps'][0]
    env = dict(os.environ, PATH=f'{tmp_path}{os.pathsep}{os.environ["PATH"]}', GH_LOG=str(tmp_path / 'log'), OPEN_ISSUE=open_issue,
               OWN_COMMENTS=str(own_comments), LAST_ACTIVITY=last_activity,
               GH_REPO='o/r', OWNER='o', RUN='https://run', TITLE=step['env']['TITLE'], SITE=site, JOURNAL=journal)
    subprocess.run(['bash', '-e', '-c', step['run']], env=env, check=True, capture_output=True)
    calls = [json.loads(line) for line in (tmp_path / 'log').read_text(encoding='utf-8').splitlines()]
    return [c for c in calls if c[0] != 'api']


posix = pytest.mark.skipif(os.name == 'nt', reason='the step runs on GitHub\'s Linux machines')


@posix
@pytest.mark.parametrize('site', ['failure skipped', 'cancelled skipped', 'success failure'])   # a timeout is "cancelled"
def test_failure_opens_one_issue_assigned_to_the_owner(tmp_path, site):
    (call,) = alert(tmp_path, site, 'skipped')
    assert call[:2] == ['issue', 'create'] and call[call.index('--assignee') + 1] == 'o'
    assert '没有更新' in call[-1] and 'https://run' in call[-1]
    assert 'blob/main/docs/RUNBOOK.md' in call[-1] and (ROOT / 'docs' / 'RUNBOOK.md').is_file()


@posix
def test_open_issue_is_repeated_at_most_daily_and_closed_on_recovery(tmp_path):
    assert alert(tmp_path, 'failure skipped', 'skipped', f'7 {HOURS_AGO(6)}') == []
    (call,) = alert(tmp_path, 'failure skipped', 'skipped', f'7 {HOURS_AGO(21)}')
    assert call[:3] == ['issue', 'comment', '7']
    call = alert(tmp_path, 'success success', 'success', f'7 {HOURS_AGO(1)}')[-1]
    assert call[:3] == ['issue', 'close', '7']


@posix
def test_a_comment_from_anybody_does_not_silence_the_reminder(tmp_path):
    """The issue is public. A remark on it every day kept `updated_at` fresh, and the owner heard nothing more."""
    (call,) = alert(tmp_path, 'failure skipped', 'skipped', f'7 {HOURS_AGO(120)}', last_activity=HOURS_AGO(1))
    assert call[:3] == ['issue', 'comment', '7']
    (tmp_path / 'log').unlink()
    assert alert(tmp_path, 'failure skipped', 'skipped', f'7 {HOURS_AGO(120)}', own_comments=1) == []
    calls = [json.loads(line) for line in (tmp_path / 'log').read_text(encoding='utf-8').splitlines()]
    assert '/issues/7/comments?since=20' in calls[-1][1] and '.user.login == "github-actions[bot]"' in calls[-1][-1]


@posix
def test_healthy_run_is_silent_and_a_journal_failure_is_not(tmp_path):
    assert alert(tmp_path, 'success success', 'success') == []
    (call,) = alert(tmp_path, 'success success', 'failure')
    assert '前瞻记录' in call[-1] and '手机版已经更新' in call[-1]


def test_alert_runs_after_any_failure_unless_the_session_is_already_online():
    job = DEPLOY['jobs']['alert']
    assert set(job['needs']) == {'build', 'deploy', 'journal'} and job['if'].startswith('always()')
    assert "needs.build.outputs.overdue != 'false'" in job['if']
    steps = DEPLOY['jobs']['build']['steps']
    overdue = next(s for s in steps if s.get('id') == 'overdue')
    assert overdue['if'] == "failure() && github.event_name != 'push'"   # a failed merge always alerts
    assert 'build_site.py' in steps[steps.index(overdue) - 1]['run']


def test_old_journal_lines_are_checked_after_todays_record_is_safe():
    steps = DEPLOY['jobs']['journal']['steps']
    run = [s.get('run', '') for s in steps]
    push = next(i for i, r in enumerate(run) if 'git push' in r)
    assert 'edge.journal append' in run[push - 1] and 'edge.journal verify' in run[push + 1]
    assert next(s for s in steps if (s.get('with') or {}).get('ref') == 'journal')['with']['fetch-depth'] == 0


@posix
@pytest.mark.parametrize('failures, code, waits', [(0, 0, []), (2, 0, ['10', '30']), (3, 1, ['10', '30', '0'])])
def test_a_dropped_connection_does_not_lose_todays_record(tmp_path, failures, code, waits):
    """One failed push at the last slot of a day lost that day for good: a later run may not add it."""
    git = lambda cwd, *args: subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True)
    remote, work = tmp_path / 'remote.git', tmp_path / 'work'
    git(tmp_path, 'init', '-q', '--bare', '-b', 'journal', str(remote))
    git(tmp_path, 'clone', '-q', str(remote), 'work')
    (work / 'runs.csv').write_text('run_utc,data_date,status\n2026-12-28T10:00:00+00:00,2026-12-28,recorded\n', encoding='utf-8')
    tools = tmp_path / 'tools'
    tools.mkdir()
    real = shutil.which('git')
    (tools / 'git').write_text(f'#!/bin/sh\nif [ "$1" = push ]; then echo x >> "{tmp_path}/tries"; '
                               f'[ "$(wc -l < "{tmp_path}/tries")" -gt {failures} ] || exit 128; fi\nexec "{real}" "$@"\n', encoding='utf-8')
    (tools / 'sleep').write_text(f'#!/bin/sh\necho "$1" >> "{tmp_path}/slept"\n', encoding='utf-8')
    for tool in tools.iterdir():
        tool.chmod(0o755)
    step = next(s for s in DEPLOY['jobs']['journal']['steps'] if 'git push' in s.get('run', ''))
    run = subprocess.run(['bash', '-e', '-c', step['run']], cwd=work, capture_output=True,
                         env=dict(os.environ, PATH=f'{tools}{os.pathsep}{os.environ["PATH"]}'))
    slept = tmp_path / 'slept'
    assert run.returncode == code and (slept.read_text().split() if slept.exists() else []) == waits
    saved = subprocess.run([real, 'log', '--format=%s', 'journal'], cwd=remote, capture_output=True, text=True).stdout
    assert ('journal: 2026-12-28 recorded' in saved) == (code == 0)


def test_both_append_only_branches_can_be_restored_from_the_daily_backup(tmp_path):
    """They exist only as unprotected branches: a wrong push or a deleted branch would have lost them for good."""
    def git(cwd, *args):
        return subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t', *args], cwd=cwd, check=True,
                              capture_output=True, text=True).stdout.strip()
    steps = DEPLOY['jobs']['journal']['steps']
    at = next(i for i, s in enumerate(steps) if 'git bundle' in s.get('run', ''))
    assert 'edge.journal verify' in steps[at - 1]['run'] and steps[at + 1]['with']['path'] == 'build/records.bundle'
    assert steps[at + 1]['with']['retention-days'] == 90
    for name in ('remote', 'build', 'journal', 'rescue'):
        (tmp_path / name).mkdir()
    remote = tmp_path / 'remote'
    git(remote, 'init', '-q')
    for branch in ('main', 'journal', 'research-ledger'):
        git(remote, 'checkout', '-q', '--orphan', branch)
        for day in ('1', '2'):
            (remote / 'runs.csv').write_text(branch + day, encoding='utf-8')
            git(remote, 'add', '-A')
            git(remote, 'commit', '-qm', branch + day)
    git(tmp_path, 'clone', '-q', '--branch', 'journal', str(remote), 'journal')      # like checkout with fetch-depth 0
    (tmp_path / 'journal' / 'runs.csv').write_text('journal3', encoding='utf-8')     # today's record, pushed a moment ago
    git(tmp_path / 'journal', 'commit', '-qam', 'today')
    git(tmp_path / 'journal', 'push', '-q', 'origin', 'HEAD:journal')
    subprocess.run(['bash', '-e', '-c', steps[at]['run']], cwd=tmp_path / steps[at]['working-directory'], check=True, capture_output=True)
    git(tmp_path / 'rescue', 'init', '-q')
    git(tmp_path / 'rescue', 'fetch', '-q', '../build/records.bundle', 'refs/remotes/origin/*:refs/heads/*')
    for branch, last in (('journal', 'journal3'), ('research-ledger', 'research-ledger2')):
        assert git(tmp_path / 'rescue', 'rev-parse', branch) == git(remote, 'rev-parse', branch)
        assert git(tmp_path / 'rescue', 'show', f'{branch}:runs.csv') == last
