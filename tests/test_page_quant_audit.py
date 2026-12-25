"""Numbers on the phone page that were right but said the wrong thing (quantitative audit, 25 Dec 2026)."""
from dataclasses import replace

import numpy as np

import build_site
from edge.backtest import simulate
from edge.data import adjust_dividends
from edge.research import COSTS
from edge.strategy import Config
from test_phone_page import demo, live, phone  # noqa: F401  (fixtures)
from test_signal_plan import DAYS, bars, ready


def followed(n, dividend=6., ex=5):
    """Bought at 100 with the stop at 95; the quoted price falls by the dividend on day `ex` and nothing else happens."""
    quoted = np.where(np.arange(n) < ex, 100., 100. - dividend)
    raw = bars(quoted).assign(**{'adj close': np.where(np.arange(n) < ex, quoted * (1 - dividend / 100 if n > ex else 1), quoted)})
    f = adjust_dividends(raw).assign(est_bar=False, est_uncertain=False)
    tr = simulate(f, ready(f, (0, 'LONG', f.close.iloc[0], f.close.iloc[0] * .95)), replace(Config(), reward_r=3.), 20, session_index=f.index, **COSTS)
    return build_site.follow_up(f, tr)


def test_an_open_position_says_that_a_dividend_moved_its_prices(live, phone):  # noqa: F811
    before, after = followed(5), followed(7)
    # The rule still holds it: its own stop went down with the dividend. A stop order left at 95 would have been hit at 94.
    assert [r['status'] for r in before + after] == ['HELD', 'HELD']
    assert (before[0]['entry'], before[0]['stop']) == (100, 95) and (after[0]['entry'], after[0]['stop']) == (94, 89.3)
    said = []
    for rows in (before, after):
        live['stocks']['0700.HK']['follow'] = rows
        said.append(phone(live, "return seen('follow')"))
    assert '除过息' not in said[0] and '跌到 95.00' in said[0]
    assert '跌到 89.30' in said[1] and '除过息（约 6.0%）' in said[1] and '止损价和目标价' in said[1]


def test_a_finished_trade_does_not_talk_about_a_stop_at_the_broker(live, phone):  # noqa: F811
    """Bought at 100, ex-dividend 6 on day 5, sold on day 20 at 94: the entry was moved, the exit price is the real one."""
    done = followed(21)
    assert [(r['status'], r['entry'], r['exit'], r['paid']) for r in done] == [('CLOSED', 94, 94, .06)]
    live['stocks']['0700.HK']['follow'] = done
    said = phone(live, "return seen('follow')")
    assert '除息日以前的价格都已经减掉股息' in said and '券商' not in said


def test_a_dividend_on_the_day_of_the_purchase_is_named_too(live, phone):  # noqa: F811
    """The card of the evening before said "stop 95". The stock opened ex-dividend, and the page then said "falls to 89.30" without a reason."""
    row, = followed(3, ex=1)
    assert (row['status'], row['entry'], row['stop']) == ('HELD', 94, 89.3)           # bought at the real price of that day
    live['stocks']['0700.HK']['follow'] = [row]
    assert '信号出现以后除过息（约 6.0%）' in phone(live, "return seen('follow')")
    f = bars([100., *[94.] * 6]).assign(close_raw=[100., *[94.] * 6], open_unknown=False)
    f.loc[f.index[0], ['open', 'high', 'low', 'close']] = 94.                 # ex-dividend on the day of the purchase, stopped on day 4
    f.loc[f.index[4], 'low'] = 80.
    for unknown, status in ((False, 'CLOSED'), (True, 'UNSETTLED')):
        f.loc[f.index[4], 'open_unknown'] = unknown
        done, = build_site.follow_up(f, simulate(f, ready(f, (0, 'LONG', 94., 89.3)), replace(Config(), reward_r=3.), 20, session_index=f.index, **COSTS))
        assert (done['status'], done['paid']) == (status, .06)


def test_no_dividend_no_sentence():
    assert 'paid' not in followed(7, dividend=0.)[0]                      # nothing went ex
    f = bars([100] * 7)                                                    # synthetic prices have no quoted close
    tr = simulate(f, ready(f, (0, 'LONG', 100., 95.)), replace(Config(), reward_r=3.), 20, session_index=DAYS[:7], **COSTS)
    assert 'paid' not in build_site.follow_up(f, tr)[0]


def test_the_t_of_a_ranking_study_is_not_shown_as_the_t_of_the_average(live, phone):  # noqa: F811
    """The registered t belongs to the slope over all stocks. For W1 it is -0.71, while the average next to it has -1.66."""
    text = phone(live, "go('#research');return seen('ranking')")
    assert text.count('全部股票排名的 t') == 5 and '%· t' not in text.replace(' ', '').replace('全部股票排名的t', '#')


def test_the_direction_of_the_survivorship_bias_is_said(live, phone):  # noqa: F811
    """No-edge prices, today's 95 against the real list: buys read about 0.07R too good, shorts about 0.07R too bad, together 0."""
    said = phone(live, "go('#about');return seen('caveats')")
    assert '做多的成绩会偏好看，做空的会偏难看' in said


def test_what_the_record_assumes_about_short_sales_is_said(live, phone):  # noqa: F811
    """simulate() fills every short at the open less 10bp; the exchange takes no short order below the best ask."""
    f = bars([100, 98, 98])                                                # opens below the last close, and is still sold short there
    tr = simulate(f, ready(f, (0, 'SHORT', 100., 102.)), replace(Config(), reward_r=3.), 1, session_index=f.index, **COSTS)
    assert tr.entry.iloc[0] < 98
    assert '做空的战绩假设每只股票随时借得到、一开盘就能沽出' in phone(live, "go('#about');return seen('caveats')")
