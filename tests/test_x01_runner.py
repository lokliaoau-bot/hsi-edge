"""X01 runner: what it refuses, what it records, and how it reads prices. Yahoo and GitHub are stand-ins."""
import json
import subprocess
import sys

import numpy as np
import pandas as pd
import pytest
import yaml

from edge import data, x01
from edge.calendar import half_days, sessions
from edge.ledger import Ledger
from test_h07_runner import make_remote
from test_x01 import records, runner  # noqa: F401  (fixture)

META = dict(main_sha='a' * 40, code_sha='a' * 40, prereg_sha256='p' * 64, code_hash='c' * 64)
END = pd.Timestamp(x01.DEV_END)


@pytest.fixture
def desk(runner, tmp_path, monkeypatch):  # noqa: F811
    """The runner with a private remote, a private results folder and no way to reach a price."""
    _, work = make_remote(tmp_path)
    monkeypatch.setattr(runner, 'verify', lambda: dict(META))
    monkeypatch.setattr(runner.common, 'RESULTS', tmp_path / 'results')
    monkeypatch.setattr(runner.common, 'TRIALS', tmp_path / 'TRIALS.csv')
    monkeypatch.setattr(runner, 'load', lambda *a, **k: pytest.fail('a price was read'))
    monkeypatch.setattr(runner, 'ROOT', tmp_path)
    return runner, Ledger(work)


def finished(ledger, variants, **change):
    """A completed development run on the ledger, as the runner writes it."""
    res = x01.judge(variants, dict.fromkeys(variants, 0), 'dev')
    rid = ledger.reserve('X01', 'dev', META)
    ledger.complete(rid, dict(res, mode='live', run_id=rid, **META) | change, 'dev')
    return rid


GOOD = dict(V1=records(.05 + .1 * np.tile([1., -1], 75)), V2=records(.1 * np.tile([1., -1], 75)), V3=records(.1 * np.tile([1., -1], 75)))
BAD = dict(GOOD, V1=GOOD['V2'])


# ---- admission --------------------------------------------------------------------------------

def test_no_registration_on_main_reads_and_reserves_nothing(desk, monkeypatch, capsys):
    run, ledger = desk

    def refuse(): raise run.Refused('未运行：预注册合并以后才能跑真实数据')
    monkeypatch.setattr(run, 'verify', refuse)
    assert [run.main(['--period', p], ledger=ledger) for p in ('coverage', 'dev', 'test')] == [2, 2, 2]
    assert '预注册合并以后' in capsys.readouterr().err and ledger.rows() == []


def test_registration_must_carry_the_x01_section(runner, tmp_path):  # noqa: F811
    text = (runner.ROOT / 'research' / 'PREREGISTRATION.md').read_text(encoding='utf-8')
    ask = lambda work: runner.common.verify_preregistration(work, expect_repo=None, name='X01', marks=(runner.HEADING,), sections=runner.SECTIONS)
    (tmp_path / 'with').mkdir(), (tmp_path / 'without').mkdir()
    assert len(ask(make_remote(tmp_path / 'with', text)[1])['prereg_sha256']) == 64
    with pytest.raises(runner.Refused, match='X01'):
        ask(make_remote(tmp_path / 'without', text.replace(runner.HEADING, '## 别的'))[1])


def test_the_hash_covers_every_section_x01_relies_on(runner):  # noqa: F811
    text = (runner.ROOT / 'research' / 'PREREGISTRATION.md').read_text(encoding='utf-8')
    rules = lambda t: runner.common.h07_rules(t, runner.SECTIONS)
    for inside in ('t ≥ 2.4，Newey–West（滞后固定 3 期）', '无效天数 ≤ ⌊N/10⌋', '最多 3 个变体'):
        assert inside in text and rules(text.replace(inside, 'x')) != rules(text)
    assert rules(text + '\n## X02 以后再说\n内容\n') == rules(text)


def test_code_hash_covers_everything_the_runner_loads(runner):  # noqa: F811
    code = "import sys; sys.argv=['x']; import runpy; runpy.run_path('research/x01_rank.py', run_name='x'); " \
           "print('\\n'.join(sorted(m for m in sys.modules if m.startswith('edge.'))))"
    loaded = subprocess.run([sys.executable, '-c', code], cwd=runner.ROOT, capture_output=True, text=True, check=True).stdout.split()
    unused = {'edge.backtest', 'edge.research', 'edge.h07_protocol'}                     # loaded with edge.h07, never called by X01
    assert {m.replace('.', '/') + '.py' for m in set(loaded) - unused} <= set(runner.CODE_FILES)
    assert all((runner.ROOT / f).is_file() for f in runner.CODE_FILES)


@pytest.mark.parametrize('wrong', ['no id', 'unknown', 'nothing passed', 'demo', 'other rules', 'other program', 'claims another', 'edited records'])
def test_the_locked_test_opens_only_with_a_development_run_that_passed(desk, wrong, monkeypatch):
    run, ledger = desk
    change = {'demo': dict(mode='demo'), 'claims another': dict(selected='V2')}.get(wrong, {})
    rid = finished(ledger, BAD if wrong in ('nothing passed', 'edited records') else GOOD,
                   **change | (dict(selected='V1') if wrong == 'edited records' else {}))
    if wrong in ('other rules', 'other program'):
        monkeypatch.setattr(run, 'verify', lambda: META | {'prereg_sha256' if wrong == 'other rules' else 'code_hash': 'z' * 64})
    ask = {'no id': [], 'unknown': ['--dev-run-id', 'X01-dev-made-up']}.get(wrong, ['--dev-run-id', rid])
    assert run.main(['--period', 'test', *ask], ledger=ledger) == 2
    assert not any(r['period'] == 'test' for r in ledger.rows())


def test_the_locked_test_runs_the_selected_variant_once(desk, monkeypatch, capsys):
    run, ledger = desk
    rid, panel = finished(ledger, GOOD), run.demo_panel('test', stocks=40)
    monkeypatch.setattr(run, 'load', lambda period: (panel, {}))
    assert run.main(['--period', 'test', '--dev-run-id', rid], ledger=ledger) == 0
    done = ledger.rows()[-1]
    _, res = ledger.result(done['run_id'])
    assert list(res['variants']) == ['V1'] and res['final']['variant'] == 'V1' and res['dev_run_id'] == rid
    assert '锁定检验期' in capsys.readouterr().out
    assert run.main(['--period', 'test', '--dev-run-id', rid], ledger=ledger) == 3             # never twice


# ---- what is recorded ---------------------------------------------------------------------------

def test_coverage_counts_without_a_return_or_a_reservation(desk, monkeypatch, capsys):
    run, ledger = desk
    panel = run.demo_panel('dev', stocks=40)
    monkeypatch.setattr(run, 'load', lambda period: (panel, {'0001.HK': 'ValueError: 坏'}))
    monkeypatch.setattr(x01, 'outcomes', lambda *a: pytest.fail('a return was computed'))
    assert run.main(['--period', 'coverage'], ledger=ledger) == 0
    said = capsys.readouterr().out
    assert '没有计算任何收益' in said and '可以跑开发期' in said and '0001.HK' in said
    (kept,) = (run.common.RESULTS).iterdir()
    assert json.loads(kept.read_text(encoding='utf-8'))['usable'] == 159 and ledger.rows() == []


def test_development_run_is_reserved_first_and_recorded_whole(desk, monkeypatch):
    run, ledger = desk
    panel = run.demo_panel('dev', stocks=40)

    def load(period):
        assert [r['status'] for r in ledger.rows()] == ['reserved']
        return panel, {}
    monkeypatch.setattr(run, 'load', load)
    assert run.main(['--period', 'dev'], ledger=ledger) == 0
    row = ledger.rows()[-1]
    _, res = ledger.result(row['run_id'])
    assert row['status'] == 'completed' and len(res['variants']['V3']['periods']) == 159 and res['data_date'] == x01.DEV_END
    trials = pd.read_csv(run.common.TRIALS, dtype=str)
    assert trials.variant.tolist() == ['V1', 'V2', 'V3'] and set(trials.decision) <= {'pass', 'fail'} and trials.mean_r.isna().all()
    assert run.main(['--period', 'dev'], ledger=ledger) == 3                                    # a second look needs a reason


def test_too_few_stocks_ends_the_run_without_a_result(desk, monkeypatch):
    run, ledger = desk
    panel = run.demo_panel('dev', stocks=20)
    monkeypatch.setattr(run, 'load', lambda period: (panel, {}))
    with pytest.raises(x01.TooFewPeriods):
        run.main(['--period', 'dev'], ledger=ledger)
    assert [r['status'] for r in ledger.rows()] == ['reserved', 'failed'] and not (run.common.TRIALS).exists()


# ---- prices ---------------------------------------------------------------------------------------

def yahoo(monkeypatch, edit=lambda f: f):
    """A Yahoo stand-in that also sends rows after the requested end."""
    days = sessions('2010-01-04', '2024-02-29')
    f = pd.DataFrame(dict(Open=10., High=10.2, Low=9.8, Close=10., Volume=3e6), index=days.tz_localize('Asia/Hong_Kong'))
    f['Adj Close'] = f.Close
    asked = []

    class Ticker:
        def __init__(self, t): self.t = t
        def history(self, **kw):
            asked.append((self.t, kw['start'], kw['end']))
            return edit(f.copy())
    monkeypatch.setitem(sys.modules, 'yfinance', type('Y', (), dict(Ticker=Ticker)))
    return asked


def day(text): return pd.Timestamp(text, tz='Asia/Hong_Kong')


def test_history_is_long_cut_first_and_read_as_registered(monkeypatch, tmp_path):
    def edit(f):
        f.loc[day('2024-01-10'), 'Adj Close'] = 99.                      # after the cut: must not matter
        f.loc[day('2015-06-01'), 'Open'] = 10.4                          # 2% above the day's high: open unknown, day kept
        f.loc[day('2015-06-02'), 'Open'] = 11.                           # 8% above: day refused
        f.loc[f.index < day('2010-03-01'), 'Volume'] = 0                 # not listed yet
        f.loc[day('2012-07-02')] = [10., 10., 10., 10., 0., 10.]         # Yahoo's empty row on a holiday
        return f.sort_index()
    asked = yahoo(monkeypatch, edit)
    f = data.long_history('0700.HK', END, x01.START)
    assert asked == [('0700.HK', '2010-01-04', '2023-12-30')]
    assert f.index[0] == pd.Timestamp('2010-03-01') and f.index[-1] == END
    assert f.index[f.open_unknown].tolist() == [pd.Timestamp('2015-06-01')]
    assert pd.Timestamp('2015-06-02') not in f.index and pd.Timestamp('2012-07-02') not in f.index
    yahoo(monkeypatch, lambda f: pd.concat([f, f.iloc[[0]].set_axis([day('2012-07-02')])]).sort_index())
    with pytest.raises(ValueError, match='非交易日'):                     # trades on a closed day: calendar or data is wrong
        data.long_history('0700.HK', END, x01.START)


def one_bar_per_day(t=None, last=END):
    f = pd.DataFrame(dict(open=10., high=10.1, low=9.9, close=10., volume=3e6, close_raw=10.), index=sessions(x01.START, last))
    return f


def test_a_dropped_connection_is_tried_again_and_bad_data_is_recorded(runner):  # noqa: F811
    seen = {}

    def loader(t):
        seen[t] = seen.get(t, 0) + 1
        if t == '0005.HK' and seen[t] < 3: raise ConnectionError('Yahoo')
        if t == '0700.HK': raise ValueError('复权因子异常')
        return one_bar_per_day()
    panel, failures = runner.load('dev', loader, pause=0)
    assert len(panel.tickers) == 94 and seen['0005.HK'] == 3 and seen['0700.HK'] == 1
    assert list(failures) == ['0700.HK'] and panel.tickers == [t for t in data.universe().ticker if t != '0700.HK']
    assert panel.sectors['0005.HK'] == '金融'


def test_a_stock_that_never_answers_stops_the_run(runner):  # noqa: F811
    def loader(t):
        if t == '0005.HK': raise TimeoutError
        return one_bar_per_day()
    with pytest.raises(RuntimeError, match='残缺的名单'):
        runner.load('dev', loader, pause=0)


def test_half_days_and_later_rows_in_the_panel(runner):  # noqa: F811
    eve = pd.Timestamp('2015-12-24')

    def loader(t):
        f = one_bar_per_day(last=pd.Timestamp('2024-03-01'))
        f.loc[eve, ['open', 'high', 'low', 'close', 'close_raw', 'volume']] = [10.5] * 5 + [0.]        # one flat price, no volume
        return f
    panel, _ = runner.load('dev', loader, pause=0)
    i = panel.days.get_loc(eve)
    assert panel.days[-1] == END and eve in half_days()
    assert not panel.valid[i].any() and not panel.buyable[i].any() and panel.priced[i].all()


@pytest.mark.parametrize('late,fine', [(2, True), (3, False)])
def test_locked_test_waits_for_the_latest_session(runner, monkeypatch, late, fine):  # noqa: F811
    last = pd.Timestamp('2026-12-23')
    monkeypatch.setattr(runner, 'last_completed', lambda now: last)
    behind = set(data.universe().ticker[:late])
    loader = lambda t: one_bar_per_day(last=last - pd.Timedelta(days=1) if t in behind else last)
    if fine:
        assert runner.load('test', loader, pause=0)[0].days[-1] == last
    else:
        with pytest.raises(RuntimeError, match='没有更新完'):
            runner.load('test', loader, pause=0)


def test_the_workflow_can_run_both_studies_and_keeps_their_results(runner):  # noqa: F811
    text = (runner.ROOT / '.github' / 'workflows' / 'research.yml').read_text(encoding='utf-8')
    flow = yaml.safe_load(text)
    assert flow[True]['workflow_dispatch']['inputs']['study']['options'] == ['X01', 'H07']
    assert 'research/results/X01-*.json' in text and 'research/results/H07-*.json' in text
    step = next(s for s in flow['jobs']['study']['steps'] if 'STUDY' in s.get('env', {}))
    for script in ('research/x01_rank.py', 'research/h07_exits.py'):
        assert script in step['run'] and (runner.ROOT / script).is_file()
