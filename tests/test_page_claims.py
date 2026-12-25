"""Sentences on the phone page checked against what the rule really did, on synthetic prices."""
import json
import re
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

import build_site
from edge import calendar, scanner
from edge.backtest import simulate
from edge.calendar import sessions
from edge.data import get_prices, universe
from edge.research import COSTS, verdict
from edge.scanner import scan_market as real_scan
from edge.strategy import Config
from test_phone_page import candidate, demo, live, phone  # noqa: F401  (fixtures)
from test_signal_plan import bars, ready


def test_no_breakout_is_only_said_when_there_was_none(demo, live, phone):
    """2,085 of 55,414 synthetic stock-days without a setup had a breakout within 15 days that the rule had given up."""
    cfg, seen = Config(), {True: 0, False: 0}
    scan = real_scan('demo', tickers=universe().ticker.tolist()[:20])
    for t, f in scan.features.items():
        sig, watched = scan.signals[t], set(scan.signals[t].date)
        for i in range(400, len(f), 7):
            if f.index[i] in watched:
                continue
            got = build_site.dropped(f.iloc[:i + 1], sig[sig.date <= f.index[i]])
            window = f.iloc[i - cfg.max_age:i + 1]
            broke = window.long_break | window.short_break
            assert (got is not None) is bool(broke.any()), (t, f.index[i])
            seen[got is not None] += 1
            if got:                                       # the reason given on the page is the real one
                side, after = (1 if got['side'] == 'LONG' else -1), f.loc[got['date']:f.index[i]].iloc[1:]
                assert (side * (after.close - got['level']) < -cfg.zone_atr * after.atr).any()
                assert got['date'] == str(broke[broke].index[-1].date())
    assert seen[True] >= 20 and seen[False] >= 200
    live['rank'] = [candidate('0700.HK', '—', 'NO_SETUP', gates=['no active setup'], dropped=None),
                    candidate('9988.HK', '—', 'NO_SETUP', gates=['no active setup'], dropped=dict(date='2026-12-17', side='LONG', level=140.07)),
                    candidate('1088.HK', '—', 'NO_SETUP', gates=['no active setup'], dropped=dict(date='2026-12-18', side='SHORT', level=30.5))]
    none, up, down = phone(live, "return['0700','9988','1088'].map(t=>{go('#stock-'+t);return seen('setup')})")
    assert '没有“放量突破”，也没有“放量跌破”' in none
    assert '12 月 17 日放量涨破过 140.07，但后来跌回这个价以下太多，这一次不算了' in up and '没有“放量突破”' not in up
    assert '12 月 18 日放量跌破过 30.50，但后来涨回这个价以上太多，这一次不算了' in down
    assert all(('dropped' in r) and (r['state'] == 'NO_SETUP' or r['dropped'] is None) for r in demo['rank'])


GAP = bars([100, 104])                                                  # opens 4% higher: over the limit of 3%, not bought
STOPPED = bars([100, 100], low=[99, 96])                                # bought and stopped out on the same day
HOLE = bars([100, 100, 100, 100, 100]).drop(bars([100] * 3).index[2])   # a held day without prices: never settled


@pytest.mark.parametrize('f,days,says,not_says', [
    (GAP, (0, 1), ('那次没成交：开盘价跳得太多（超过 3%）。', '战绩会按这次算'), '不会算'),
    (STOPPED, (0, 1), ('规则手上没有这只股票，战绩会按这次算',), '没成交'),
    (HOLE, (0, 3, 4), ('规则有一笔旧的因为缺行情没法结算，战绩不会算这一次',), '会按这次算')])
def test_repeated_signal_says_whether_the_record_takes_it(live, phone, f, days, says, not_says):
    """The page said "战绩按第一次出现算" on every second day, also when the rule holds nothing and enters tomorrow."""
    cal = bars([100] * (days[-1] + 1)).index
    sig = ready(bars([100] * len(cal)), *((i, 'LONG', 100., 97.) for i in days))
    sig['close'] = f.close.reindex(sig.date).to_numpy()
    sig['stop'] = sig.close * .97
    tr = simulate(f, sig, replace(Config(), reward_r=build_site.PLAN_REWARD), build_site.PLAN_DAYS, session_index=cal, **COSTS)
    audit, dates = tr.attrs['audit'], [str(d.date()) for d in sig.date]
    assert tr.attrs['open'] is None and (audit.iloc[-1].status == 'PENDING') is ('会按这次算' in says[-1])   # what the rule really does
    st, today = live['stocks']['0700.HK'], dates[-1]
    live['meta'].update(data_date=today, built_utc=today + 'T10:00:00+00:00', snapshot=build_site.snapshot_window(today),
                        closes=build_site.next_closes(today))
    st['signals'] = [dict(st['signals'][0], date=x) for x in dates[-2:]]
    st['bt']['h20_r3']['audit'] = [dict(signal=str(r.signal_date.date()), status=r.status, reason=r.reason) for r in audit.itertuples() if r.status != 'CLOSED']
    card = phone(live, "return $('ready').kids.map(c=>c.seen).find(t=>t.includes(nameAt('0700.HK')))", now=today + 'T12:00:00Z')
    assert '第 2 天（' in card and '战绩按第一次出现算' not in card and not_says not in card
    for text in says:
        assert text in card


def test_means_are_rounded_once(demo, live, phone):
    """-1.79046 was stored as -1.7905 and shown as 1,791, while the list of trades and the verdict said 1,790."""
    case = {'mean': -1.7904635488196432, 't': 1.23456789, 'by_year': {'2025': {'mean': .223468}}}
    assert build_site.clean_json(case) == {'mean': -1.790464, 't': 1.2346, 'by_year': {'2025': {'mean': .223468}}}
    scan = real_scan('demo', tickers=['2688.HK', '0241.HK', '0006.HK'])
    for t, f in scan.features.items():
        payload = build_site.clean_json(build_site.stock_payload(f, scan.signals[t]))
        tr = simulate(f, scan.signals[t], replace(Config(), reward_r=build_site.PLAN_REWARD), build_site.PLAN_DAYS, **COSTS)
        live['stocks']['0700.HK']['bt'] = payload['bt']
        shown = phone(live, "S.ticker='0700.HK';stockBtView();return withClass('stockBt','tile').map(x=>x.kids[0].textContent)")
        mean = tr.net_r.mean()
        assert shown == [str(len(tr)), f'{100 * (tr.net_r > 0).mean():.0f}%', f'{"−" if mean < 0 else "+"}{abs(mean) * 1000:.0f}']
    stat = live['research']['h20_r3']['long']
    stat.update(build_site.clean_json(dict(mean=-.223468)))
    assert '平均每次亏 223 港元' in phone(live, "return record('LONG')")


def test_last_day_of_a_position_is_announced_the_evening_before(live, phone):
    """The rule sells at the close of the 20th session. The page is renewed after that close: too late to sell with the rule."""
    cal = bars([100.] * 23).index
    f = bars([100.] * 23)
    sig = ready(f, (0, 'LONG', 100., 97.))
    look = "go('#stock-0700');return[seen('headline'),seen('follow'),seen('setup')]"
    for n in range(17, 22):
        g = f.iloc[:n]
        rows = build_site.follow_up(g, simulate(g, sig, replace(Config(), reward_r=build_site.PLAN_REWARD), build_site.PLAN_DAYS, session_index=g.index, **COSTS))
        today, tomorrow = (str(cal[i].date()) for i in (n - 1, n))
        live['meta'].update(data_date=today, built_utc=today + 'T10:00:00+00:00', snapshot=build_site.snapshot_window(today), closes=build_site.next_closes(today))
        live['stocks']['0700.HK']['follow'] = rows
        head, *lists = phone(live, look, now=today + 'T12:00:00Z')
        when = f'{int(tomorrow[5:7])} 月 {int(tomorrow[8:])} 日收盘前'
        assert (when + '该离场：腾讯控股（到时拿满 20 个交易日）' in head) is (n == 20)
        assert all((f'都没碰到，{when}也要卖出，不管赚亏' in t) is (n == 20) for t in lists)
        assert rows[0]['status'] == ('HELD' if n <= 20 else 'CLOSED') and (n != 21 or (rows[0]['reason'], rows[0]['exit_date']) == ('TIME', today))


def test_win_rate_and_money_are_the_same_whole_numbers_in_every_sentence(live, phone):
    """90 wins in 400 trades were 22 of 100 in the verdict and 23 of 100 in the record below it."""
    cases = [(n, k / n, mean) for n in (40, 200, 360, 400, 1000) for k in range(1, n)
             for mean in (-.2225, .0625, -1.0005, -.22249996) if k * 200 % n == 0 and k * 100 % n]
    assert len(cases) > 1000
    shown = []
    for n, win, mean in cases:
        stat = dict(n=n, mean=mean, t=-3. if mean < 0 else 1., win_rate=win)
        plain = verdict({'all': stat, 'signal_minus_random': dict(n=n, mean=-.07, t=-1.)})['plain']
        shown.append([build_site.clean_json(stat), [int(x.replace(',', '')) for x in re.search(r'约有 (\d+) 次.*每次. ([\d,]+) 港元', plain).groups()]])
    got = phone(live, f"""return {json.dumps([s for s, _ in shown])}.map(s=>{{D.research.h20_r3.all=s;pooledView();
        return[record(null).match(/约 (\\d+) 次.*每次. ([\\d,]+) 港元/).slice(1).map(x=>+x.replace(',','')),withClass('pooled','tile').slice(1).map(x=>Math.abs(parseInt(x.kids[0].textContent.replace('−','-'))))]}})""")
    assert got == [[whole, whole] for _, whole in shown]


def test_one_signal_has_one_loss_and_one_target(live, phone):
    """The same trade read "约亏 5.0%" and "止损距离 5.1%", and its target was a cent off in the calculator and in the raw records."""
    rng, f, cases = np.random.default_rng(1), get_prices('0700.HK'), []
    f = f.assign(ma10=f.close, ma20=f.close, ma50=f.close, est_bar=False, est_uncertain=False).tail(200)
    for _ in range(12):
        side, close = np.where(rng.random(30) < .5, 1, -1), np.exp(rng.uniform(np.log(2), np.log(600), 30)).round(2)
        stop = close * (1 - side * rng.uniform(.015, .06, 30))
        sig = pd.DataFrame(dict(date=f.index[-30:], side=np.where(side == 1, 'LONG', 'SHORT'), state='WATCH', score=90, close=close, stop=stop,
                                target=close + side * 3 * abs(close - stop), stop_pct=side * (close - stop) / close, failed_gates=''))
        for r, record in zip(sig.itertuples(), build_site.stock_payload(f, sig)['signals'], strict=True):
            row = {k: build_site.num(getattr(r, k)) for k in ('close', 'stop', 'target', 'stop_pct')}      # as in build()
            cases.append([dict(row, side=r.side, open_range=build_site.open_range(r.close, r.stop, r.side)), record])
    got = phone(live, f"""go('#stock-0700');const st=D.stocks['0700.HK'],b=st.bars,n=b.c.length-1,find=(id,x)=>[...seen(id).matchAll(x)].map(m=>m[1]);
        return {json.dumps(cases)}.map(([row,record])=>{{Object.assign(D.rank[0],row);b.raw[n]=b.c[n]=row.close;st.signals=[record];stock();
         const cells=$('sigTable').all(e=>e.tag==='td').map(e=>e.textContent),ends=withClass('setup','ends')[0].kids.map(e=>e.kids);
         return[find('setup',/(?:约亏|止损距离) ([\\d.]+%)/g).concat(ends[0][3].textContent.slice(2)),[ends[0][2].textContent,cells[4]],
          find('setup',/[跌涨]到 ([\\d.]+)：到目标/g).concat(find('sizer',/目标价是 ([\\d.]+)/g),ends[1][2].textContent,cells[5])]}})""")
    for (row, _), (losses, stops, targets) in zip(cases, got, strict=True):
        assert len(losses) == 3 and len(set(losses)) == 1, (row, losses)
        assert len(set(stops)) == 1, (row, stops)
        assert len(targets) == 4 and len(set(targets)) == 1, (row, targets)


@pytest.mark.parametrize('half_day', [True, False])         # no trade that day: a half-day at the old price, or a suspension
def test_open_position_stays_when_its_last_day_showed_no_trade(phone, monkeypatch, half_day):
    """A stock without a confirmed trade is left out of the scan, and on that evening the page forgot the open position,
    although the evening before it had promised an exit. The rule sells at the next real open."""
    ticker, before, day, after = '9901.HK', *sessions('2026-01-09', '2026-01-13')      # day: 20th session of a real position
    for module in (calendar, scanner, build_site):
        monkeypatch.setattr(module, 'half_days', lambda: pd.DatetimeIndex([day] if half_day else []))

    def page(today):
        def bars_until(t, mode, refresh):
            f = get_prices(t).loc[:today]
            if t == ticker:
                f.loc[day:day, ['open', 'high', 'low', 'close']] = f.close[before]
                f.loc[day:day, 'volume'] = 0
            return f
        monkeypatch.setattr(build_site, 'scan_market', lambda mode, refresh=False: real_scan(mode, [ticker, '0700.HK'], loader=bars_until))
        payload = build_site.build('live', False, 0)
        assert (ticker in payload['stocks']) is (today == before or half_day and today == after)
        got = phone(payload, f"go('#stock-{ticker[:4]}');return[seen('headline'),seen('follow'),seen('setup')]", now=str(today.date()) + 'T12:00:00Z')
        rows = {**{t: s['follow'] for t, s in payload['stocks'].items()}, **payload.get('left_out', {})}
        return rows.get(ticker, [{}])[0], *got

    row, headline, first_page, stock_page = page(before)
    assert row['sessions'] == 19 and '收盘前该离场：' in headline
    row, headline, first_page, stock_page = page(day)
    assert (row.get('status'), row.get('sessions')) == ('HELD', 20)
    assert '下次有成交时，一开盘就该离场：' in headline and '收盘前该离场：' not in headline
    for text in (first_page, stock_page):
        assert '还拿着' in text and '所以改成下次有成交时一开盘就' in text and '不是买卖建议' in text and '照这套规则' in text
    row, headline, first_page, stock_page = page(after)     # what the rule then does; a suspension keeps the stock out for 61 sessions
    assert (row['status'], row['reason'], row['exit_date']) == ('CLOSED', 'DEFERRED_TIME', str(after.date()))
    assert row['exit'] == build_site.num(get_prices(ticker).open[after], 3)
    assert '旧信号该离场了：' in headline and '拿满天数（停牌后）' in first_page and '拿满天数（停牌后）' in stock_page


@pytest.mark.parametrize('missing, warned', [(9, False), (10, True)])
def test_many_unchecked_stocks_are_said_before_no_signal_is_normal(live, phone, missing, warned):
    """60 stocks without yesterday's bar: the page said "no signals, that is normal", with the 60 in small grey print."""
    for r in live['rank']:
        r.update(state='NO_SETUP')
    live['quality'].update(covered=95 - missing, errors={f'{i:04d}.HK': '近 61 个交易日缺 1 天行情' for i in range(1, missing + 1)})
    text = phone(live, "return seen('headline')")
    assert (f'这次只检查了 {95 - missing} 只，另外 {missing} 只没法检查' in text) == warned
    assert ('没有信号很正常' in text) != warned


@pytest.mark.official_report
@pytest.mark.parametrize('sessions_held', [18, 19])
def test_an_unconfirmed_price_does_not_hide_an_open_position(phone, monkeypatch, sessions_held):
    """Yahoo's close of the day contradicts the official report: the stock is left out, but the position is still there."""
    ticker, before, day = '9901.HK', *(('2026-01-08', '2026-01-09') if sessions_held == 18 else ('2026-01-09', '2026-01-12'))
    before, day = pd.Timestamp(before), pd.Timestamp(day)

    def bars_until(t, mode, refresh, *, now, **_):
        return get_prices(t).loc[:day]

    def official(date, codes):
        quotes = {int(t[:4]): get_prices(t).loc[day] for t in (ticker, '0700.HK')}
        return {c: dict(previous=float(get_prices(f'{c:04d}.HK').close.loc[:day].iloc[-2]), turnover=1., close=q.close * (1.01 if c == 9901 else 1), high=q.high, low=q.low, volume=float(q.volume))
                for c, q in quotes.items()}
    monkeypatch.setattr(scanner, 'get_prices', bars_until)
    monkeypatch.setattr(scanner, 'stock_quotes', official)
    monkeypatch.setattr(scanner, 'hsi_close', lambda date: get_prices('^HSI').close[day])
    monkeypatch.setattr(build_site, 'scan_market', lambda mode, refresh=False: real_scan(mode, [ticker, '0700.HK']))
    payload = build_site.build('live', False, 0)
    assert ticker not in payload['stocks'] and payload['quality']['stale'] == [ticker]
    row, = payload['left_out'][ticker]
    assert (row['status'], row['sessions'], row['until']) == ('HELD', sessions_held, str(before.date()))
    fill = row['entry'] * (1 + COSTS['slippage_bps'] / 10000)
    assert abs(row['target'] - fill - build_site.PLAN_REWARD * (fill - row['stop'])) < .01
    headline, first_page, stock_page = phone(payload, "go('#stock-9901');return[seen('headline'),seen('follow'),seen('setup')]", now='2026-01-12T12:00:00Z')
    assert f'旧信号还拿着，但{day.month} 月 {day.day} 日的价格没法确认：' in headline and '今天' not in headline and '收盘前该离场：' not in headline
    for text in (first_page, stock_page):
        assert f'收盘时还拿着（第 {sessions_held} 天）' in text and '请自己看一眼行情' in text and '不是买卖建议' in text
        assert ('这天收盘前也该' in text) == (sessions_held == 19)


def test_an_unknown_open_is_named_as_the_reason(live, phone):
    row = next(r for r in live['rank'] if r['ticker'] == '0700.HK')
    row.update(state='WATCH', gates=['trigger'], if_open=dict(gates=[], open_range=[99., 101.]))
    stock = live['stocks']['0700.HK']
    stock['bars']['o'][-1] = None
    stock['follow'] = [dict(status='SKIPPED', side='LONG', signal_date='2026-12-21', entry_date='2026-12-22', reason='UNKNOWN_ENTRY_OPEN')]
    text = phone(live, "go('#stock-0700');return seen('v-stock')")
    assert '数据源给的开盘价不对，所以程序没法判断' in text and '进场日没有可信的开盘价（只开半天，或数据源给错），没法算成交价' in text and '开 不明 高' in text


def test_a_trade_that_ended_at_an_unknown_price_is_still_announced(live, phone):
    """Codex on PR #23: the position vanished from the page, now and for good."""
    live['stocks']['1088.HK']['follow'] = [dict(status='UNSETTLED', side='LONG', signal_date='2026-12-21', entry_date='2026-12-22', entry=99,
                                               stop=94.5, exit_date=live['meta']['data_date'], reason='UNKNOWN_EXIT_OPEN')]
    headline, first_page = phone(live, "return[seen('headline'),seen('follow')]")
    assert '旧信号该离场了：' in headline and '该离场了，但价格没法确认' in headline
    assert '该卖出了' in first_page and '没法确认是什么价，所以这一次不算进战绩' in first_page and 'undefined' not in first_page


def test_a_position_with_a_missing_day_is_not_forgotten(live, phone):
    """Codex on PR #23: one day without prices ended the tracking, and the page simply dropped the position."""
    idx = sessions('2026-11-02', '2026-12-23')
    f = pd.DataFrame({'open': 100., 'high': 101., 'low': 99., 'close': 100., 'volume': 1e6}, index=idx)
    sig = ready(f, (20, 'LONG', 100., 97.))
    gone, entry = idx[24], idx[21]

    def rows(end):
        g = f.drop(gone).loc[:end]
        return build_site.follow_up(g, simulate(g, sig, replace(Config(), reward_r=build_site.PLAN_REWARD), build_site.PLAN_DAYS, **COSTS))
    row, = rows(idx[-1])
    assert (row['status'], row['reason'], row['gap'], row['entry_date']) == ('UNSETTLED', 'MISSING_HELD_BAR', str(gone.date()), str(entry.date()))
    assert 'exit_date' not in row                              # nobody knows whether it ended
    live['stocks']['1088.HK']['follow'] = [row]
    headline, first_page = phone(live, "return[seen('headline'),seen('follow')]")
    assert '旧信号该离场了' not in headline and '说不准' in first_page
    assert '缺行情，不知道那天有没有跌到 97.00（止损）' in first_page and '请自己看一眼行情' in first_page and 'undefined' not in first_page
    later = sessions('2026-11-02', '2027-02-26')
    f = pd.DataFrame({'open': 100., 'high': 101., 'low': 99., 'close': 100., 'volume': 1e6}, index=later)
    last = build_site.PLAN_DAYS + build_site.RECENT
    assert rows(later[21 + last - 1]) and not rows(later[21 + last])      # the rule could not have held it any longer


@pytest.mark.parametrize('summary, shown, hidden', [
    (None, '从上线后第一个交易日起', '核对不通过'),
    (dict(days=2, first='2026-12-15', last='2026-12-23', ready=1, watch=30), '已记录 2 个交易日', '核对不通过'),
    (dict(unread=True), '这次没有读到记录', '从上线后第一个交易日起'),
    (dict(problem='2026-12-15：信号条数和运行记录不一致'), '核对不通过，次数暂时不显示：2026-12-15：信号条数和运行记录不一致', '从上线后第一个交易日起')])
def test_a_damaged_journal_is_not_described_as_a_new_one(live, phone, summary, shown, hidden):
    """An inconsistent record was shown with the sentence for a page that has recorded nothing yet."""
    live['meta']['journal'] = summary
    text = phone(live, "go('#about');return seen('v-about')")
    assert shown in text and hidden not in text


def test_one_part_that_cannot_be_drawn_does_not_take_the_page_with_it(live, phone):
    """An error in one card stopped the start-up: the other cards stayed empty, and neither the update button nor the
    search was connected, so the phone could not even fetch a repaired page."""
    live['stocks']['1088.HK']['follow'] = 5                     # nothing build_site.py writes; stands for any surprise in the data
    steps = "return[seen('headline'),seen('follow'),seen('list'),seen('v-sector'),$('search').on&&!!$('search').on.input,$('reload').on&&!!$('reload').on.click]"
    headline, follow, table, sectors, search, reload = phone(live, steps)
    for text in (headline, follow):
        assert '这一块显示不出来' in text and '请到个股页看' in text and '没有买入信号' not in text
    assert len(table) > 100 and len(sectors) > 100 and search and reload


def test_a_broken_stock_page_does_not_block_the_others(live, phone):
    live['stocks']['1088.HK']['bars'] = None
    broken, chart, fine = phone(live, "go('#stock-0700');go('#stock-1088');const a=[seen('v-stock'),$('chartCard').style.display];go('#stock-0700');return[...a,seen('v-stock')]")
    assert '这一块显示不出来' in broken and '腾讯控股' not in broken and chart == 'none'         # nor the chart of the stock seen before
    assert '这一块显示不出来' not in fine and '腾讯控股' in fine
    redrawn = phone(live, """go('#stock-0700');D.stocks['0700.HK'].bars=null;at('2026-12-30T12:00:00Z');
        return[seen('v-stock'),$('chartCard').style.display]""", now='2026-12-23T12:00:00Z')           # the page redraws itself when it gets old
    assert '这一块显示不出来' in redrawn[0] and redrawn[1] == 'none'


def test_a_broken_guide_leaves_the_other_parts(live, phone):
    del live['meta']['costs']['fee_bps'], live['caveats']
    headline, guide = phone(live, "return[seen('headline'),seen('v-about')]")
    assert '只股票出现' in headline and '这一块显示不出来' in guide
