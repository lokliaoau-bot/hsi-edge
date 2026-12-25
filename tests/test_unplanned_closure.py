"""HKEX cancels a planned session (typhoons did so six times from 2020 to 2024). No calendar can know that in advance."""
import numpy as np
import pandas as pd
import pytest

from edge import calendar, data
from test_hsi_close import DAY as LAST, REPORT, feed, prices  # noqa: F401  (fixture)
from test_phone_page import demo, live, phone  # noqa: F401  (fixtures)

STORM, AFTER = pd.Timestamp('2026-12-16'), pd.Timestamp('2026-12-17')      # Wednesday, Thursday
EVENING = '2026-12-17T19:30:00+08:00'


def report(day, close, previous):
    change = close - previous
    return (REPORT.replace('15 DEC', f'{day.day} DEC')
            .replace('22126.36 22332.37   -206.01  -0.922', f'{close:.2f} {previous:.2f} {change:+.2f} {100 * change / previous:+.3f}'))


@pytest.fixture(autouse=True)
def storm(feed):  # noqa: F811
    """No bar and no report for 16 December, and a normal session on the 17th."""
    feed.raw.loc[LAST] = [22300, 22400, 22000, 22126.36, 1e6, 22126.36]
    feed.raw.loc[AFTER] = [22100, 22500, 21900, 22200, 1e6, 22200]
    feed.report = {'d261217': report(AFTER, 22200, 22126.36)}
    yield
    calendar.cancelled.clear()
    calendar.calendar.cache_clear()


def test_a_cancelled_session_leaves_the_calendar_once_the_next_report_proves_it(feed):  # noqa: F811
    """The gap could never be filled, so no later evening had an update until somebody changed the program."""
    result = prices(now=EVENING)
    assert STORM not in result.index and result.index[-1] == AFTER and result.close.iloc[-1] == 22200
    assert calendar.unplanned() == [STORM]
    assert calendar.snapshot_window(LAST)['next_session'] == '2026-12-17'
    assert calendar.journal_window(LAST)['cutoff_utc'] == '2026-12-17T01:00:00+00:00'
    assert list(calendar.sessions(LAST, AFTER)) == [LAST, AFTER]


@pytest.mark.parametrize('now', ['2026-12-16T19:30:00+08:00', '2026-12-17T08:00:00+08:00'])
def test_on_the_day_itself_it_cannot_be_told_from_a_late_source(feed, now):  # noqa: F811
    feed.raw = feed.raw.drop(AFTER)
    with pytest.raises(data.StaleDataError, match='2026-12-16.*会自动恢复'):
        prices(now=now)
    assert calendar.unplanned() == []


@pytest.mark.parametrize('answer', [None, report(AFTER, 22200, 22180.)])
def test_a_missing_day_is_not_called_a_closure_without_proof(feed, answer):  # noqa: F811
    """No report yet, or one that names another last close: 16 December was a session that Yahoo lost."""
    feed.report = {'d261217': answer} if answer else {}
    with pytest.raises(data.StaleDataError, match='2026-12-16'):
        prices(now=EVENING)
    assert calendar.unplanned() == []


def test_a_late_run_finds_the_closure_and_the_blank_index_row_together(feed):  # noqa: F811
    feed.raw.loc[AFTER, ['close', 'Adj Close']] = np.nan           # Yahoo empties the row after midnight
    feed.raw.loc[STORM] = np.nan
    result = prices(now='2026-12-18T04:00:00+08:00')
    assert STORM not in result.index and result.at[AFTER, 'close'] == 22200
    assert result.attrs['index_repairs'] == {'2026-12-17': 'HKEX'}


def test_a_row_that_repeats_the_last_close_is_a_missing_day_too(feed):  # noqa: F811
    """Taken for a session, it left all 95 stocks with a day without trades: no page for the next 61 sessions."""
    feed.raw.loc[STORM] = [22126.36] * 4 + [0, 22126.36]
    result = prices(now=EVENING)
    assert STORM not in result.index and result.index[-1] == AFTER and calendar.unplanned() == [STORM]


def test_a_close_that_the_report_repeats_as_well_is_a_session(feed):  # noqa: F811
    feed.raw.loc[STORM] = [22126.36] * 4 + [0, 22126.36]
    feed.report['d261216'] = report(STORM, 22126.36, 22126.36)
    result = prices(now=EVENING)
    assert result.close[STORM] == 22126.36 and result.attrs['index_repairs'] == {'2026-12-16': 'HKEX'} and calendar.unplanned() == []


def test_two_cancelled_days_in_a_row(feed):  # noqa: F811
    friday = pd.Timestamp('2026-12-18')
    feed.raw = feed.raw.rename(index={AFTER: friday})
    feed.report = {'d261218': report(friday, 22200, 22126.36)}
    prices(now='2026-12-18T19:30:00+08:00')
    assert calendar.unplanned() == [STORM, AFTER]


def test_an_empty_stock_row_of_a_cancelled_day_does_not_block_the_retry(feed, monkeypatch):  # noqa: F811
    monkeypatch.setattr(calendar, 'UNPLANNED', ('2026-12-16',))    # the same from the list in the program
    calendar.calendar.cache_clear()
    full = feed.raw.copy()
    full.loc[STORM] = np.nan
    late = full.copy()
    late.loc[AFTER] = np.nan
    answers = iter([late.sort_index(), full.sort_index().loc['2026-12-01':]])
    feed.raw = type('Answers', (), {'copy': lambda self: next(answers)})()
    result = prices('0700.HK', now='2026-12-18T04:00:00+08:00')
    assert result.index[-1] == AFTER and STORM not in result.index and result.attrs['daily_retry'] == ['2026-12-17']


def test_the_page_says_so_and_asks_to_write_it_down(live, phone):  # noqa: F811
    assert '临时没有开市' not in phone(live, "return seen('headline')")
    live['quality']['cancelled'] = ['2026-12-16']
    text = phone(live, "return seen('headline')")
    assert '12 月 16 日港交所临时没有开市' in text and 'UNPLANNED' in text
