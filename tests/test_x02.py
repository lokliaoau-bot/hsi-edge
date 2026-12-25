"""X02 (short positions): the SFC files, when they count as public, and the two numbers built on them. Invented data only."""
import numpy as np
import pandas as pd
import pytest

from edge import sfc, x01
from edge.calendar import half_days, sessions
from test_x01 import bars, runner, suspend  # noqa: F401  (fixture)

DAYS = sessions(x01.START, '2013-06-28')
REPORTED = sfc.reporting_days(DAYS[-1])
N = 40
E, D, T = map(pd.Timestamp, ('2013-02-08', '2013-03-08', '2013-03-22'))       # two files four weeks apart; D is public for sure at T


def panel():
    """Forty stocks at 50 dollars with 2 million shares a day: 100 million of turnover."""
    return x01.make_panel({f'S{j:02d}': bars(50., DAYS, 2e6) for j in range(N)}, DAYS)


def files(change=lambda day, f: None):
    out = {day: pd.Series(1e8 + 1e6 * np.arange(N), index=[f'S{j:02d}' for j in range(N)]) for day in REPORTED}
    for day, f in out.items():
        change(day, f)
    return out


def queues(positions, day, p=None):
    p = p or panel()
    study = x01.x02(positions, DAYS, REPORTED, sfc.KNOWN_AFTER, sfc.TOO_OLD)
    return study.queue(p, DAYS.get_loc(day), np.ones(N, bool))


# ---- the files ------------------------------------------------------------------------------------

HEAD = 'Date,Stock Code,Stock Name,Aggregated Reportable Short Positions (Shares),Aggregated Reportable Short Positions (HK$)\n'
ROWS = '18/12/2026,1,CKH HOLDINGS,38330722,2395670125\n18/12/2026,700,TENCENT,0,0\n'


def test_the_file_as_published():
    got = sfc.parse('\ufeff' + HEAD + ROWS, '2026-12-18')
    assert got.to_dict() == {'0001.HK': 2395670125., '0700.HK': 0.}
    assert sfc.URL.format(pd.Timestamp('2012-08-31')).endswith('/spr/2012/08/31/Short_Position_Reporting_Aggregated_Data_20120831.csv')


@pytest.mark.parametrize('text,why', [
    (HEAD + ROWS.replace('18/12', '11/12', 1), '日期'), (HEAD + ROWS + ROWS, '两次'), (HEAD + ROWS.replace(',0,0', ',0,-5'), '无效'),
    (HEAD + ROWS.replace(',0,0', ',0'), '缺栏'), (ROWS, '表头'), ('<html>Not found</html>', '表头'), (HEAD, '没有数据'), ('', '表头'),
    (HEAD + ROWS.replace(',0,0', ',0,2²'), '无效'), ('<html lang="' + 'x' * 140_000, '不是 CSV')])      # both used to stop the whole study
def test_a_file_that_does_not_fit_is_refused_whole(text, why):
    with pytest.raises(sfc.BadFile, match=why):
        sfc.parse(text, '2026-12-18')


def test_reporting_days_match_the_published_list():
    days = [str(d.date()) for d in sfc.reporting_days('2026-12-24')]
    assert days[:3] == ['2012-08-31', '2012-09-07', '2012-09-14'] and days[-1] == '2026-12-24'
    published = '2026-06-05 2026-05-29 2026-05-22 2026-05-15 2026-05-08 2026-04-30 2026-04-24 2026-04-17 2026-04-10 2026-04-02 2026-03-27'
    assert set(published.split()) <= set(days) and '2026-04-03' not in days                  # Good Friday
    assert str(sfc.reporting_days('2026-12-23')[-1].date()) == '2026-12-18'                  # the week is not over


def test_a_missing_file_a_lost_connection_and_a_good_answer(monkeypatch):
    import requests
    answers = []

    class Answer:
        def __init__(self, code, body=b''): self.status_code, self.content = code, body
        def raise_for_status(self):
            if self.status_code >= 400: raise requests.HTTPError(self.status_code)

    def get(url, **kw):
        a = answers.pop(0)
        if isinstance(a, Exception): raise a
        return a
    monkeypatch.setattr(requests, 'get', get)
    answers[:] = [Answer(404)]
    assert sfc.download('2026-12-18', pause=0) is None
    answers[:] = [requests.ConnectionError(), Answer(503), Answer(200, (HEAD + ROWS).encode())]
    assert len(sfc.download('2026-12-18', pause=0)) == 2
    answers[:] = [requests.ConnectionError()] * 4
    with pytest.raises(requests.ConnectionError):
        sfc.download('2026-12-18', pause=0)


# ---- the registered examples ----------------------------------------------------------------------

def test_example_1_a_file_counts_from_the_tenth_session_after_its_date():
    assert D in REPORTED and DAYS.get_loc(T) == DAYS.get_loc(D) + 10 and REPORTED.get_loc(D) == REPORTED.get_loc(E) + 4

    def crowd(day, f):
        if day == D: f['S00'] = 9e9
    assert queues(files(crowd), T)['W1'][1][0] == 0                    # the most crowded stock is last
    assert queues(files(crowd), DAYS[DAYS.get_loc(T) - 1])['W1'][1][0] == 1     # the day before, nobody could know


def test_example_2_days_to_cover():
    def two(day, f): f['S00'], f['S01'] = 3e8, 0.
    p = panel()
    seen = []
    original = x01.percentile
    x01.percentile = lambda v: seen.append(v) or original(v)
    try:
        who, pct = queues(files(two), T, p)['W1']
    finally:
        x01.percentile = original
    assert seen[0][:2].tolist() == [-3., 0.] and pct[1] == 1 and pct[0] == 0


def test_example_3_a_split_changes_nothing():
    """Ten for one between E and D. Yahoo's prices and volumes are on the new basis on both days; the file's value is not affected."""
    who, pct = queues(files(), T)['W2']
    assert len(who) == N and set(pct) == {.5}                              # nobody's position moved: everybody equal
    rising = queues(files(lambda day, f: f.__setitem__('S05', 1e8 + 1e6 * REPORTED.get_loc(day))), T)['W2'][1]
    falling = queues(files(lambda day, f: f.__setitem__('S05', 1e8 - 1e6 * REPORTED.get_loc(day))), T)['W2'][1]
    assert rising[5] == 0 and falling[5] == 1


def test_a_rising_price_alone_is_not_a_growing_position():
    p = panel()
    e, d = DAYS.get_loc(E), DAYS.get_loc(D)
    turnover = p.turnover.copy()
    turnover[e:, 7] *= np.linspace(1, 1.5, len(DAYS) - e)
    ratio = turnover[d, 7] / turnover[e, 7]
    q = x01.Panel(p.days, p.tickers, p.open, p.close, p.volume, turnover, p.valid, p.buyable, p.priced, {})

    def same_shares(day, f):
        if day == D: f['S07'] *= ratio
    assert np.allclose(queues(files(same_shares), T, q)['W2'][1], .5)


def test_example_4_later_files_change_nothing():
    t = DAYS[DAYS.get_loc(T) - 1]
    limit = DAYS[DAYS.get_loc(t) - sfc.KNOWN_AFTER]
    rng = np.random.default_rng(4)

    def scramble(day, f):
        if day > limit: f[:] = rng.random(N) * 1e9
    before, after = queues(files(), t), queues(files(scramble), t)
    assert all(np.array_equal(a, b) for v in before for a, b in zip(before[v], after[v]))


# ---- what is missing ------------------------------------------------------------------------------

def test_unknown_is_not_zero_and_old_is_not_used():
    known = files()
    for f in known.values(): f.drop('S03', inplace=True)
    assert 3 not in queues(known, T)['W1'][0]
    older = {d: f for d, f in files().items() if d != D}
    assert len(queues(older, T)['W1'][0]) == N                   # the file before it is used
    stale = {d: f for d, f in files().items() if d <= E}
    assert len(queues(stale, T)['W1'][0]) == 0                   # 27 sessions old
    gap = {d: f for d, f in files().items() if d != E}
    got = queues(gap, T)
    assert len(got['W1'][0]) == N and len(got['W2'][0]) == 0                # no file four weeks earlier


def test_suspended_on_the_position_day():
    d, e = DAYS.get_loc(D), DAYS.get_loc(E)
    got = queues(files(), T, suspend(suspend(panel(), d, 1), e, 2))
    assert 1 not in got['W1'][0] and 2 in got['W1'][0] and 2 not in got['W2'][0]


# ---- the runner -----------------------------------------------------------------------------------

def test_the_runner_reads_only_the_files_it_needs(runner):  # noqa: F811
    p, asked = runner.demo_panel('dev', stocks=40), []
    source = runner.demo_positions(p)

    def download(day):
        asked.append(day)
        if day == pd.Timestamp('2015-03-06'): return None
        if day == pd.Timestamp('2016-08-05'): raise sfc.BadFile('坏')
        return source(day)
    study, told = runner.load_positions(p, 'dev', download)
    assert len(asked) == len(set(asked)) <= 2 * 136 + 4 and max(asked) < pd.Timestamp('2023-12-29')
    assert told['files'] + len(told['missing_files']) == len(asked)
    cover = x01.coverage(study, p, half_days(), 'dev')
    assert (cover['planned'], cover['usable'], cover['before_2018']) == (136, 136, 63) and x01.enough(study, cover, 'dev')


def test_a_planted_short_edge_is_found(runner):  # noqa: F811
    p = runner.demo_panel('dev', stocks=60, seed=5)
    reported = sfc.reporting_days(p.days[-1])
    ahead = pd.DataFrame(p.close).shift(-40) / pd.DataFrame(p.close) - 1                     # shorts who know the next forty days
    level = np.exp(-6 * ahead.fillna(0)) * np.nanmedian(p.turnover, axis=0)
    knowing = {day: pd.Series(level.iloc[p.days.get_loc(day)].to_numpy(), index=p.tickers) for day in reported}
    res = x01.evaluate(x01.x02(knowing, p.days, reported, sfc.KNOWN_AFTER, sfc.TOO_OLD), p, half_days(), 'dev')
    assert res['variants']['W1']['informative'] and res['hypothesis'] == 'X02' and res['selected'] == 'W1'
