"""The phone page as a beginner reads it: the real page script runs on real-shaped data (tests/phone_dom.js)."""
import copy
import functools
import json
import os
import re
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

import build_site
from edge.backtest import simulate
from edge.calendar import half_days, snapshot_window
from edge.scanner import scan_market as real_scan
from edge.strategy import Config
from test_signal_plan import bars, ready

DAY = '2026-12-23'                                      # Wednesday; the next session, 24 December, closes at noon
EVENING, OPEN, CLOSED = '2026-12-23T12:00:00Z', '2026-12-24T02:00:00Z', '2026-12-24T05:00:00Z'
GATES = [g for g in build_site.GATES_ZH if g not in ('waiting_pullback', 'no active setup')]


@functools.cache                                        # six modules use it, and none changes it: live() works on a copy
def built_demo():
    with pytest.MonkeyPatch.context() as m:
        m.setattr(build_site, 'scan_market', lambda mode, refresh=False: real_scan(
            mode, tickers=['0700.HK', '9988.HK', '1088.HK'], refresh=refresh))
        return build_site.build('demo', False, reps=1)


@pytest.fixture
def demo():
    return built_demo()


def candidate(ticker, side, state='WATCH', gates=(), **more):
    up = side == 'LONG'
    row = dict(ticker=ticker, code=ticker[:4].zfill(5), name=ticker[:4], name_hk=ticker[:4], sector='金融', side=side, state=state,
               score=100 - 5 * len(gates), close=100.0, rs20=.05 if up else -.05, rs60=.1, stop=95.0 if up else 105.0,
               target=115.0 if up else 85.0, anchor=99.0 if up else 101.0, stop_pct=.05, break_date='2026-12-15',
               gates=list(gates), rvol=1.8, quiet=.4, board_lot=500, short_designated='Y', open_range=None)
    if state == 'READY':
        row['open_range'] = build_site.open_range(row['close'], row['stop'], side)
    return {**row, **more}


@pytest.fixture
def live(demo):
    """A buy signal (0700), a sell signal (9988), and one stock watched on both sides (1088); 1044 has no data."""
    d = copy.deepcopy(demo)
    d['meta'].update(mode='live', data_date=DAY, built_utc='2026-12-23T10:00:00+00:00', snapshot=snapshot_window(DAY),
                     closes=build_site.next_closes(DAY))
    d['quality'].update(errors={'1044.HK': '近 61 个交易日缺 1 天行情'}, error_names={'1044.HK': '恒安国际'},
                        upcoming_half_days=[str(x.date()) for x in half_days() if str(x.date()) > DAY][:3])
    d['rank'] = [candidate('0700.HK', 'LONG', 'READY', name='腾讯控股', name_hk='騰訊控股'),
                 candidate('9988.HK', 'SHORT', 'READY', name='阿里巴巴－W'),
                 candidate('1088.HK', 'LONG', gates=['trigger'], name='中国神华'),
                 candidate('1088.HK', 'SHORT', gates=['quiet', 'trend', 'score'], name='中国神华')]
    for r in d['rank']:
        d['stocks'][r['ticker']].update(follow=[], first_days=[], signals=[
            dict(date=DAY, side=r['side'], state=r['state'], score=r['score'], stop=r['stop'], target=r['target'], gates='')])
        d['stocks'][r['ticker']]['bt']['h20_r3']['audit'] = [dict(signal=DAY, status='PENDING', reason='AWAITING_NEXT_SESSION')] * (r['state'] == 'READY')
    stat = dict(n=300, mean=-.25, t=-3.5, win_rate=.28, clusters=80, ci95=[-.4, -.1])
    d['research']['h20_r3'].update(all=stat, long={**stat, 'n': 308, 'mean': -.223, 'win_rate': .3}, short={**stat, 'n': 245, 'mean': -.33},
                                   verdict=dict(level='bad', title='过去不赚钱', text='历史上…', plain='照着做过 300 次。'))
    return d


@pytest.fixture
def phone(tmp_path, monkeypatch):
    monkeypatch.setattr(build_site, 'OUT', tmp_path / 'site')

    def run(payload, steps, now=EVENING, tz='Australia/Sydney'):
        node = shutil.which('node')
        if not node:
            pytest.skip('node not installed')
        page = build_site.write_site(payload)
        (tmp_path / 'steps.js').write_text(steps, encoding='utf-8')
        r = subprocess.run([node, str(Path(__file__).with_name('phone_dom.js')), str(page), str(tmp_path / 'steps.js'), now],
                           capture_output=True, encoding='utf-8', timeout=60, env={**os.environ, 'TZ': tz})
        assert r.returncode == 0, r.stderr
        return json.loads(r.stdout)
    return run


EVERYTHING = """
const out={};for(const v of['radar','sector','research','about']){go('#'+v);out[v]=seen('v-'+v)}
S.all=true;list();out.all=seen('list');
for(const t of[...Object.keys(D.stocks),...Object.keys(D.quality.errors)]){go(link(t));out[t]=seen('v-stock');if(chart)drawChart(chart.st,chart.lines,5)}
return out"""


@pytest.mark.parametrize('now', [EVENING, OPEN, CLOSED])
def test_every_page_renders_without_holes(demo, live, phone, now):
    for payload in (demo, live):
        for name, text in phone(payload, EVERYTHING, now=now).items():
            assert len(text) > 20, name
            hole = re.search(r'undefined|NaN|null|\[object|Infinity|显示不出来', text)     # the last: a part that stopped with an error
            assert not hole, (name, text[max(0, hole.start() - 60):hole.end() + 20])


def test_a_signal_never_appears_without_its_losing_record(live, phone):
    got = phone(live, """return Object.fromEntries(['0700.HK','9988.HK'].map(t=>{go(link(t));
        return[t,[$('ready').kids.find(c=>c.seen.includes(nameAt(t))).seen,seen('setup')]]}))""")
    for text in got['0700.HK']:                         # first page and stock page
        assert '▲ 买入信号' in text and '照这套规则买过 308 次' in text and '平均每次亏 223 港元' in text and '不是买卖建议' in text
    for text in got['9988.HK']:
        assert '▼ 卖出信号' in text and '照这套规则做空过 245 次' in text and '平均每次亏 330 港元' in text and '不是买卖建议' in text
        assert '普通股票账户做不了' in text                # a beginner must learn that this is short selling
    live['research']['h20_r3']['long']['n'] = 12
    assert '次数还太少，说不准灵不灵' in phone(live, "return seen('ready')")


def test_card_says_when_to_buy_and_when_to_sell(live, phone):
    buy, sell = phone(live, "return $('ready').kids.map(c=>c.seen)")
    lo, hi = live['rank'][0]['open_range']
    assert f'什么时候买\n12 月 24 日开盘。开盘价在 {lo:.2f} 到 {hi:.2f} 之间才买，超出就放弃。' in buy and '那天只开半天，数据源过后不留真实开盘价' in buy
    assert re.search(r'什么时候卖\n+跌到 95\.00：止损，约亏 5\.0%\n涨到 115\.00：到目标，约赚 15\.0%（按 100\.00 买入算）\n拿满 20 个交易日', buy)
    assert f'{lo:.2f} 买入，目标是 {lo + 3 * (lo - 95):.2f}；{hi:.2f} 买入，目标是 {hi + 3 * (hi - 95):.2f}。' in buy
    assert '500 股约 50,000 港元。止损约亏 2,500 港元，到目标约赚 7,500 港元' in buy
    assert re.search(r'什么时候买回\n+涨到 105\.00：止损，约亏 5\.0%\n跌到 85\.00：到目标，约赚 15\.0%', sell)


def test_every_stock_marked_as_a_signal_carries_the_record(live, phone):
    """Codex on PR #20: search results and the full list say "买入信号" too, not only the big cards."""
    held = dict(status='HELD', side='LONG', signal_date='2026-12-21', entry_date='2026-12-22', entry=99, stop=94.5, target=112.5, sessions=2, ret=.01)
    live['stocks']['1088.HK']['follow'] = [held]
    marked, earlier, own = phone(live, """const out=[],look=()=>{for(const id of['v-radar','v-stock'])
          for(const c of $(id).all(e=>['card','stock'].some(k=>e.classList.contains(k))))if(c.all(e=>['buy','sell'].some(k=>e.classList.contains(k))).length)out.push(c.seen)};
        look();S.all=true;list();look();for(const q of['腾讯','9988']){S.q=q;list();look()}
        for(const t of['0700','9988']){go('#stock-'+t);look()}
        go('#stock-1088');return[out,seen('follow'),$('setup').kids[$('setup').kids.length-1].seen]""")
    assert len([t for t in marked if '收盘 100.00' in t]) >= 4            # rows of the full list and of both searches
    assert '▲ 买入信号' in own
    record = live['research']['h20_r3']
    assert len({record[k]['n'] for k in ('all', 'long', 'short')}) == 3           # otherwise a mix-up would not show
    for text in marked + [earlier, own]:
        did, side = ('做', 'all') if '之前的信号' in text else ('买', 'long') if '▲ 买入信号' in text else ('做空', 'short')
        assert f"照这套规则{did}过 {record[side]['n']} 次" in text and '平均每次亏' in text and '不是买卖建议' in text, text


def test_target_follows_the_price_really_paid(live, phone):
    """Codex on PR #20: the rule sets the target from the fill, so a gap at the open moves it."""
    cases = []
    for side, stop, opens in (('LONG', 97., (98.6, 100., 102.)), ('SHORT', 103., (98., 100., 101.4))):
        for price in opens:
            f = bars([100., price])
            held = simulate(f, ready(f, (0, side, 100., stop)), replace(Config(), reward_r=build_site.PLAN_REWARD), session_index=f.index).attrs['open']
            cases.append((held['entry'], held['stop'], held['target']))
    got = phone(live, f"return {json.dumps(cases)}.map(([paid,stop])=>aim(paid,stop))")
    assert got == pytest.approx([target for *_, target in cases]) and max(got) > 117   # 109 from the signal close
    paid = "go('#stock-0700');const box=$('sizer').all(e=>e.tag==='input');box[2].value='102';box[3].value='95';box[3].fire('input');return seen('sizer')"
    assert '照规则，102.00 买入的目标价是 123.00。' in phone(live, paid)


def test_late_signal_names_the_day_the_rule_already_bought(live, phone):
    st = live['stocks']['0700.HK']
    st['signals'] = [dict(st['signals'][0], date=d) for d in ('2026-12-21', '2026-12-22', DAY)]
    card = "return $('ready').kids[$('ready').kids.length-1].seen"      # new signals first
    assert '第 3 天（12 月 21 日第一次出现）。' in phone(live, card)
    held = dict(status='HELD', side='LONG', signal_date='2026-12-21', entry_date='2026-12-22', entry=99, stop=94.5, target=112.5, sessions=2, ret=.01)
    st['follow'] = [held]
    assert '规则 12 月 22 日开盘已经买了，止损 94.50、目标 112.50' in phone(live, card)
    st['follow'] = [dict(held, side='SHORT')]
    assert '规则手上还有一笔反方向的没离场' in phone(live, card)


def test_expired_snapshot_shows_history_not_a_plan(live, phone):
    steps = "go('#stock-0700');return[seen('freshness'),$('ready').kids[0].seen,seen('setup'),seen('sizer')]"
    fresh = phone(live, steps)
    assert '什么时候买' in fresh[1] and '历史参考计划' not in fresh[1] + fresh[2] and '一手打到止损就约亏' in fresh[3]
    for now, why in ((OPEN, '12 月 24 日已经开盘'), (CLOSED, '12 月 24 日已经收盘，新结果还没出来')):
        note, card, setup, sizer = phone(live, steps, now=now)
        assert why in note
        for text in (card, setup):
            assert '历史参考计划' in text and '不是现在的机会' in text and '原定何时买' in text and '什么时候买' not in text
        assert '已过时' in card and '填上止损价' in sizer   # no ready-made order either
    # The page notices by itself when it stays open over the next opening.
    assert '历史参考计划' in phone(live, f"at('{OPEN}');return seen('ready')")


def test_next_open_is_told_in_the_phones_own_time(live, phone):
    for tz, text in (('Australia/Sydney', '12 月 24 日（周四）12:30（香港 09:30），只开半天'), ('Asia/Shanghai', '12 月 24 日（周四）09:30，只开半天'),
                     ('America/Los_Angeles', '12 月 23 日（周三）17:30（香港 12 月 24 日 09:30），只开半天')):
        assert f'下次开盘：{text}。' in phone(live, "return seen('freshness')", tz=tz)


def test_headline_counts_stocks_not_rows(live, phone):
    tiles = "return[$('headline').kids[0].seen,withClass('headline','tile').map(t=>t.kids[0].textContent)]"
    assert phone(live, tiles) == ['2 只股票出现买入或卖出信号\n', ['1', '1', '1']]   # 1088 is watched on two sides: one stock
    live['rank'].append(candidate('9988.HK', 'LONG', gates=['quiet']))
    assert phone(live, tiles)[1] == ['1', '1', '1']                                 # a signal is not also "waiting"
    live['rank'] = live['rank'][2:4]
    assert phone(live, tiles) == ['没有买入信号，也没有卖出信号\n', ['0', '0', '1']]


def test_half_day_says_why_there_is_no_signal(live, phone):
    live['rank'] = live['rank'][2:]
    text = "go('#stock-1088');return[seen('headline'),seen('setup')]"
    head, stock = phone(live, text)
    assert '没有信号很正常' in head and '只开半天' not in head + stock and '还没有：12 月 23 日收盘' in stock and '要等一天收涨，而且收盘高于开盘' in stock
    live['meta']['half_day'] = True
    bars = [s['bars'] for s in live['stocks'].values()]
    for change in ({'est': 1}, {'est': 0, 'o': None}):  # one price for the whole day, as Yahoo sends it; the rest of it from HKEX, as on 24 December 2026
        for b in bars:
            for k, v in change.items():
                b[k][-1] = v
        live['rank'][0]['if_open'] = None
        head = phone(live, text)[0]
        assert '12 月 23 日只开半天，数据源过后不留真实的开盘价' in head and '不过就算知道开盘价，检查过的股票这天也没有新信号' in head and '没有信号很正常' not in head
        live['rank'][0]['if_open'] = dict(gates=[], open_range=[99., 101.])
        head, stock = phone(live, text)
        assert '就算知道开盘价' not in head and '只差开盘价：中国神华。' in head
        assert '这天只开半天，数据源过后不留真实的开盘价，所以程序没法判断。要等一天收涨' in stock


def test_stock_page_shows_both_sides_signal_first(live, phone):
    live['rank'].insert(0, candidate('9988.HK', 'LONG', gates=['quiet']))
    sell, wait = phone(live, "go('#stock-9988');return $('setup').kids.map(c=>c.seen)")
    assert '▼ 卖出信号' in sell and '▲ 看涨，还在等' in wait and '先不用动' in wait and '什么时候' not in wait


def test_each_missing_condition_is_explained_once(live, phone):
    """All gates of the rule are in the checklist, and each one leaves exactly one of the four steps open."""
    got = phone(live, """const r=D.rank[2],out={};out.keys=Object.keys(CHECK);
        for(const side of['LONG','SHORT'])for(const g of out.keys){r.side=side;r.gates=[g];S.ticker=r.ticker;D.rank=[r];stock();list();
          out[side+g]=[withClass('setup','todo').length,withClass('setup','no').length,seen('setup').includes(CHECK[g][side==='LONG'?2:3]),seen('list')]}
        r.gates=['waiting_pullback'];stock();out.wait=[withClass('setup','todo').length,seen('setup')];return out""")
    assert sorted(got.pop('keys')) == sorted(GATES)
    steps, text = got.pop('wait')
    assert steps == 3 and '先等 3 天' in text
    for key, (todo, no, named, row) in got.items():
        assert (todo, no, named) == (1, 1, True), key
        assert '还差 1 项：' in row, key


def test_search_finds_simplified_traditional_code_and_missing_stocks(live, phone):
    got = phone(live, """const out={};for(const q of['腾讯','騰訊','700','00700','1044','恒安','不存在']){S.q=q;list();out[q]=seen('list')}
        for(const q of['腾讯','騰訊','0700','700 腾讯控股','恒安','1044','不存在']){$('stockSearch').value=q;location.hash='';$('stockSearch').fire('change');out['#'+q]=[location.hash,seen('stockMiss').trim()]}
        return out""")
    for q in ('腾讯', '騰訊', '700', '00700'):           # a stock with a signal must be found too
        assert '腾讯控股' in got[q] and '中国神华' not in got[q]
    assert '这次没法检查：近 61 个交易日缺 1 天行情' in got['1044'] and '恒安国际' in got['恒安'] and '没找到' in got['不存在']
    for q in ('腾讯', '騰訊', '0700', '700 腾讯控股'):
        assert got['#' + q] == ['#stock-0700', '']
    assert got['#恒安'][0] == got['#1044'][0] == '#stock-1044'
    assert got['#不存在'][0] == '' and '没找到“不存在”' in got['#不存在'][1]


def test_earlier_signals_tell_what_the_rule_did(live, phone):
    base = dict(side='LONG', signal_date='2026-12-02', entry_date='2026-12-03', entry=100.0)
    live['stocks']['0700.HK']['follow'] = [
        dict(base, status='CLOSED', exit_date='2026-12-18', exit=115.0, reason='TARGET', ret=.147),
        dict(base, status='HELD', entry_date='2026-12-21', stop=95.0, target=115.0, sessions=3, ret=.02)]
    live['stocks']['9988.HK']['follow'] = [dict(base, status='CLOSED', side='SHORT', exit_date=DAY, exit=105.0, reason='STOP', ret=-.053)]
    live['stocks']['1088.HK']['follow'] = [dict(base, status='SKIPPED', signal_date='2026-12-22', entry_date=DAY, reason='STOP_DISTANCE')]
    head, rows = phone(live, "return[seen('headline'),withClass('follow','past').map(r=>r.seen)]")
    assert '旧信号该离场了：阿里巴巴－W（碰到止损价）' in head and '中国神华' not in head
    assert ['该买回了 −5.3%' in rows[0], '没买入' in rows[1], '还拿着 +2.0%' in rows[2], '12 月 18 日已卖出 +14.7%' in rows[3]] == [True] * 4
    assert '12 月 3 日开盘 100.00 做空，12 月 23 日碰到止损价，按 105.00 买回' in rows[0]
    assert '12 月 22 日的买入信号，12 月 23 日没买入：按开盘价算，止损太近或太远' in rows[1]
    assert '已经第 3 天（最多 20 天）。跌到 95.00 或涨到 115.00 就卖出' in rows[2]


def test_synthetic_data_is_never_presented_as_a_market_signal(demo, phone):
    fake = copy.deepcopy(demo)
    fake['rank'].append(candidate('0700.HK', 'LONG', 'READY'))
    fake['research']['h20_r3']['long'].update(n=308, mean=.4, win_rate=.6)
    text = phone(fake, "return seen('freshness')+seen('headline')+seen('ready')+$('modeBadge').textContent")
    assert '不是真实行情' in text and '演示用的假数据' in text and '这是假数据，不能用来判断买卖' in text
    assert '▲ 买入信号' in text and '这是假数据，没有战绩。' in text and '照这套规则' not in text    # no record from made-up prices
