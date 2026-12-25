"""What the phone page says and draws, checked word by word and point by point, for buys and for shorts.

A mutation check (qa/mutate.py) found that more than half of the errors planted in the page's script went unnoticed: a
sentence that says "falls to" where a short needs "rises to", a chart drawn upside down, a table a row too long."""
import copy
import json
import re

import pytest

import build_site

from test_phone_page import DAY, OPEN, candidate, demo, live, phone  # noqa: F401  (fixtures)

BASE = dict(signal_date='2026-12-02', entry_date='2026-12-03', entry=100., stop=95., target=115.)
HELD = dict(BASE, status='HELD', sessions=3, ret=.021)
LOST = '12 月 2 日收盘后出现过{signal}信号。'
CASES = [
    ('还拿着 +2.1%', HELD, '12 月 3 日开盘 100.00 {did}，已经第 3 天（最多 20 天）。{lose} 95.00 或{win} 115.00 就{undo}。'),
    ('还拿着 0.0%', dict(HELD, ret=0., sessions=19), '12 月 3 日开盘 100.00 {did}，已经第 19 天（最多 20 天）。{lose} 95.00 或{win} 115.00 就{undo}。'
     '都没碰到，12 月 24 日（只开半天）收盘前也要{undo}，不管赚亏。'),
    ('还拿着 −2.1%', dict(HELD, ret=-.021, sessions=20), '12 月 3 日开盘 100.00 {did}，已经第 20 天（最多 20 天）。12 月 23 日看不出有没有成交（停牌，或者只开半天），'
     '所以改成下次有成交时一开盘就{undo}，不管赚亏。'),
    ('还拿着 +1.0%', dict(HELD, ret=.01, close_only=['2026-12-04', '2026-12-07']), '12 月 3 日开盘 100.00 {did}，已经第 3 天（最多 20 天）。{lose} 95.00 或{win} 115.00 就{undo}。'
     '12 月 4 日、12 月 7 日的行情现在只有收盘价，看不出盘中有没有碰到这两个价；要是那天的页面说过该{undo}，以那天为准。'),
    ('还拿着 +3.0%', dict(HELD, ret=.03, until='2026-12-22', sessions=18), '12 月 3 日开盘 100.00 {did}，12 月 22 日收盘时还拿着（第 18 天）。12 月 23 日的价格没法确认，'
     '有没有{lose} 95.00 或{win} 115.00 还不知道，请自己看一眼行情。'),
    ('还拿着 +4.0%', dict(HELD, ret=.04, until='2026-12-22', sessions=19), '12 月 3 日开盘 100.00 {did}，12 月 22 日收盘时还拿着（第 19 天）。12 月 23 日的价格没法确认，'
     '有没有{lose} 95.00 或{win} 115.00 还不知道，请自己看一眼行情。照规则，这天收盘前也该{undo}。'),
    ('该{undo}了 −5.3%', dict(BASE, status='CLOSED', exit_date=DAY, exit=95., reason='STOP', ret=-.053), '12 月 3 日开盘 100.00 {did}，12 月 23 日碰到止损价，按 95.00 {undo}。'),
    ('12 月 22 日已{undo} +14.7%', dict(BASE, status='CLOSED', exit_date='2026-12-22', exit=115., reason='TARGET', ret=.147),
     '12 月 3 日开盘 100.00 {did}，12 月 22 日到了目标价，按 115.00 {undo}。'),
    ('没{did}', dict(BASE, status='SKIPPED', reason='ENTRY_GAP'), None),
    ('该{undo}了', dict(BASE, status='UNSETTLED', reason='UNKNOWN_EXIT_OPEN', exit_date='2026-12-22'),
     '12 月 3 日开盘 100.00 {did}。12 月 22 日照规则该{undo}了（止损价 95.00），但那天没有可信的开盘价（只开半天，或数据源给错），没法确认是什么价，所以这一次不算进战绩。'),
    ('说不准', dict(BASE, status='UNSETTLED', reason='MISSING_HELD_BAR', gap='2026-12-22'), '12 月 3 日开盘 100.00 {did}。12 月 22 日缺行情，不知道那天有没有{lose} 95.00（止损）或'
     '{win} 115.00（目标），所以这一次不算进战绩，之后也不再跟踪。请自己看一眼行情。'),
    ('说不准', dict(BASE, status='REVISED'), LOST + '行情数据或规则后来有修正，重新算就不成立了，所以没法再跟踪。'),
    ('说不准', dict(BASE, status='NO_ENTRY'), LOST + '照规则要看12 月 3 日的开盘价才决定要不要{did}，但那个开盘价现在没法确认（只开半天，或数据源后来改了），所以没有跟踪这一次。'),
    ('说不准', dict(BASE, status='NO_DATA'), LOST + '这次拿不到它的行情，不知道现在怎样了。'),
    ('说不准', dict(BASE, status='LEFT_INDEX'), LOST + '它已经不在恒生指数的名单里，软件不再看它的行情。'),
]
WORDS = dict(LONG=dict(did='买入', undo='卖出', lose='跌到', win='涨到', signal='买入'), SHORT=dict(did='做空', undo='买回', lose='涨到', win='跌到', signal='卖出'))


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_an_earlier_signal_is_told_in_the_words_of_its_side(live, phone, side):
    rows = json.dumps([dict(row, side=side) for _, row, _ in CASES])
    got = phone(live, f"return {rows}.map(x=>{{const r=followRow({{ticker:'0700.HK',...x}},true);return[...r.kids.map(k=>k.seen.trim()),r.kids[0].kids[0].kids[0].className]}})")
    words = WORDS[side]
    for (title, row, text), (head, said, colour) in zip(CASES, got, strict=True):
        if text is None:                                    # its ending belongs to the reason: only the first half is fixed
            assert said.startswith(f'12 月 2 日的{words["signal"]}信号，12 月 3 日没{words["did"]}：开盘价跳得太多（超过 3%）'), said
        else:
            if row['status'] in ('REVISED', 'NO_ENTRY', 'NO_DATA', 'LEFT_INDEX'):
                text += '当时写的止损价是 95.00，目标价是 115.00。如果你照着{did}了，请自己看行情决定。'
            assert said == text.format(**words)
        up = side == 'LONG'
        assert re.sub(r'\s+', ' ', head) == f'{"▲" if up else "▼"} 腾讯控股0700 {title.format(**words)}' and colour == ('up' if up else 'down')


def test_earlier_signals_come_in_the_order_of_what_to_do(live, phone):
    """To leave today, then what was missed, what is held, and what is over; within each the newest entry first."""
    rows = [dict(HELD, side='LONG', entry_date='2026-12-08'), dict(HELD, side='LONG', entry_date='2026-12-09'),
            dict(BASE, side='LONG', status='CLOSED', exit_date='2026-12-22', exit=115., reason='TARGET', ret=.1, entry_date='2026-12-10'),
            dict(BASE, side='LONG', status='SKIPPED', reason='ENTRY_GAP', entry_date='2026-12-11'), dict(BASE, side='LONG', status='REVISED', entry_date='2026-12-04'),
            dict(HELD, side='LONG', sessions=20, entry_date='2026-11-25'), dict(HELD, side='LONG', until='2026-12-22', entry_date='2026-11-26'),
            dict(BASE, side='LONG', status='CLOSED', exit_date=DAY, exit=95., reason='STOP', ret=-.05, entry_date='2026-11-27')]
    live['stocks']['0700.HK']['follow'] = rows[:4]
    live['stocks']['9988.HK']['follow'] = rows[4:6]
    live['left_out'] = {'1044.HK': rows[6:]}
    assert phone(live, 'return earlier().map(x=>x.entry_date)') == ['2026-11-27', '2026-11-26', '2026-11-25', '2026-12-11', '2026-12-04', '2026-12-09', '2026-12-08', '2026-12-10']


def test_waiting_stocks_are_grouped_by_what_is_missing(live, phone):
    gates = ['quiet', 'trend', 'trigger']
    live['rank'] = [candidate(t, side, gates=g, sector='x', score=s) for t, side, g, s in (
        ('0700.HK', 'LONG', gates, 60), ('9988.HK', 'SHORT', gates[:2], 70), ('1088.HK', 'LONG', gates[1:], 80), ('1088.HK', 'SHORT', gates[2:], 50))]
    live['rank'].append(candidate('0700.HK', 'SHORT', gates=['waiting_pullback']))
    look = "$('list').kids.map(k=>k.classList.contains('group')?k.seen.trim():k.all(e=>e.className==='cd')[0].seen)"
    everything, shorts, hint = phone(live, f"S.side='all';list();const a={look};S.side='SHORT';list();return[a,{look},seen('listHint')]")
    assert everything == ['只差一两项（3）', '01088', '01088', '09988', '还差 3 项以上（1）', '00700', '刚突破或跌破，先等几天（1）', '00700']
    assert shorts == ['只差一两项（2）', '01088', '09988', '刚突破或跌破，先等几天（1）', '00700'] and '先不用动' in hint


def test_side_buttons_filter_the_list(live, phone):
    got = phone(live, """const names=()=>$('list').all(e=>e.classList.contains('stock')).length,out=[];
        for(let i=0;i<4;i++){$('sideChips').kids[i].fire('click');out.push([S.side,S.all,names(),$('sideChips').kids.map(c=>c.classList.contains('on')),seen('listHead').trim()])}
        $('sideChips').kids[0].fire('click');out.push([S.side,S.all,names()]);return out""")
    assert got[0][:3] == ['all', False, 2] and got[1][:3] == ['LONG', False, 1] and got[2][:3] == ['SHORT', False, 1]
    assert got[3][:3] == ['SHORT', True, 2] and got[4] == ['all', True, 4]                  # with the signals: one each way
    assert [g[3].index(True) for g in got[:3]] == [0, 1, 2] and got[3][3] == [False, False, True, True]
    assert got[0][4] == '还在等的股票' and got[3][4].startswith('全部 ')


def test_sector_bars_point_the_right_way(live, phone):
    live['sectors'] = [dict(sector='金融', rs20_median=.1, above_ma20=.75), dict(sector='医药', rs20_median=-.05, above_ma20=.2),
                       dict(sector='能源', rs20_median=0., above_ma20=0.), dict(sector='空', rs20_median=None, above_ma20=None)]
    say, text, bars = phone(live, "return[seen('sectorSay'),seen('sectors'),$('sectors').all(e=>e.tag==='i').map(e=>e.attrs.style)]")
    assert say.strip() == '近 20 天最强的是“金融”（比恒指强 10.0%），最弱的是“医药”（比恒指弱 5.0%）。'
    assert bars == ['left:50%;width:50%;background:var(--up)', 'left:50%;width:0%;background:var(--up)', 'right:50%;width:25%;background:var(--down)']
    assert [x for x in text.split('\n') if x.strip()] == ['金融75% 的股票在 20 日均线上面', '+10.0%', '能源0% 的股票在 20 日均线上面', '0.0%', '医药20% 的股票在 20 日均线上面', '−5.0%']


@pytest.fixture
def drawn(live):
    """0700 with prices that make every point of the chart easy to find; one half-day, one day without an open."""
    b, n = live['stocks']['0700.HK']['bars'], 120
    close = [100.3 + (i * 7 % 13) - i % 5 for i in range(n)]
    b.update(c=close, o=[c + (1 if i % 2 else -1) for i, c in enumerate(close)], h=[c + 3 for c in close], l=[c - 2 for c in close], v=[1000. + 10 * i for i in range(n)],
             ma10=[c + .5 for c in close], ma20=[c - .5 for c in close], ma50=[None] * 20 + [c + .25 for c in close[20:]], raw=close, est=[0] * n)
    b['est'][100], b['o'][110] = 1, None
    live['rank'][0]['close'] = close[-1]
    return live


RECORD = """const log=[];$('chart').getContext=()=>{const o={};return new Proxy(o,{get:(t,k)=>k in t?t[k]:(...a)=>{log.push([k,...a,{...t}]);return{width:10}},set:(t,k,v)=>(t[k]=v,true)})};
const calls=(k,test=()=>true)=>log.filter(a=>a[0]===k&&test(a[a.length-1]));"""


@pytest.mark.parametrize('span', [60, 120])
def test_the_chart_draws_the_prices_where_they_are(drawn, phone, span):
    """Every candle, volume bar and average is compared with the axis numbers printed beside them."""
    days = drawn['stocks']['0700.HK']['bars']['d']
    drawn['stocks']['0700.HK']['first_days'] = [dict(date=days[-10], side='LONG'), dict(date=days[-20], side='SHORT')]
    got = phone(drawn, RECORD + f"""go('#stock-0700');S.span={span};log.length=0;drawChart(D.stocks['0700.HK'],[['目标',118],['进场价',101],['止损',null]]);
        const plain=a=>a.slice(1,-1);return{{text:calls('fillText').map(plain),rise:calls('strokeRect',s=>s.strokeStyle===CH.up).map(plain),fall:calls('fillRect',s=>s.fillStyle===CH.down&&s.globalAlpha!==.5).map(plain),
         volume:calls('fillRect',s=>s.globalAlpha===.5).map(plain),est:calls('strokeRect',s=>s.strokeStyle===CH.ink).map(plain),
         lines:log.filter(a=>a[0]==='moveTo'||a[0]==='lineTo').map(a=>[a[0],a[1],a[2],a[3].strokeStyle,a[3].lineWidth])}}""")
    b = {k: v[-span:] for k, v in drawn['stocks']['0700.HK']['bars'].items()}
    axis = [(float(t), y - 4) for t, x, y in got['text'] if x == 295 and re.fullmatch(r'\d+(\.\d+)?', t)][:-1]     # the last one is the price tag
    (p1, y1), (p2, y2) = axis[0], axis[-1]
    assert len(axis) >= 2 and p2 > p1 and y2 < y1                                          # a higher price is higher up
    at = lambda price: y1 + (price - p1) * (y2 - y1) / (p2 - p1)
    width = (340 - 50) / span
    centre = lambda i: (i + .5) * width
    close = lambda a, b: a == pytest.approx(b, abs=.02)
    assert at(max(b['h'])) >= 14 and at(min(b['l'])) <= 14 + 320 - 48 - 50                 # nothing leaves the frame
    usual = [i for i in range(span) if not b['est'][i]]
    opens = [b['c'][i] if b['o'][i] is None else b['o'][i] for i in range(span)]
    rising = [i for i in usual if b['c'][i] >= opens[i]]
    assert len(got['rise']) == len(rising) > 10 and len(got['fall']) == len(usual) - len(rising) > 10
    for i, (x, y, w, h) in zip(rising, got['rise']):
        assert close(w, max(2, min(9, width * .66))) and close(x + w / 2, centre(i)) and close(y, at(b['c'][i])) and close(h, max(1, at(opens[i]) - at(b['c'][i])))
    for i, (x, y, w, h) in zip([i for i in usual if i not in rising], got['fall']):
        assert close(x + w / 2, centre(i)) and close(y, at(opens[i])) and close(y + h, at(b['c'][i]))
    for i, (x, y, w, h) in zip(usual, got['volume'], strict=True):
        assert close(h, b['v'][i] / max(b['v']) * 48) and close(y + h, 14 + 320 - 48 - 50 + 16 + 48) and close(x + w / 2, centre(i))
    half = b['est'].index(1)
    (x, y, w, h), = got['est']
    assert close(x + w / 2, centre(half)) and close(y, at(b['h'][half])) and close(y + h, at(b['l'][half]))
    for name, colour in (('ma10', '#338ced'), ('ma20', '#d28e05'), ('ma50', '#e24d8b')):
        points = [(k, x, y) for k, x, y, c, w in got['lines'] if c == colour and w == 1.8]
        known = [i for i, v in enumerate(b[name]) if v is not None]
        assert [k for k, *_ in points] == ['moveTo'] + ['lineTo'] * (len(known) - 1), name           # one line, not dots
        assert all(close(x, centre(i)) and close(y, at(b[name][i])) for i, (_, x, y) in zip(known, points)), name
    wicks = [(x, y) for _, x, y, _, w in got['lines'] if w == 1.2]
    for i in usual[::5]:
        assert any(close(x, centre(i)) and close(y, at(b['h'][i])) for x, y in wicks) and any(close(x, centre(i)) and close(y, at(b['l'][i])) for x, y in wicks)
    texts = {t: (x, y) for t, x, y in got['text']}
    assert close(texts['目标 118.00'][1], at(118) - 5) and '进场价 101.00' in texts and not any('止损' in t for t in texts)
    assert close(texts['▲'][0], centre(span - 10)) and texts['▲'][1] > at(b['l'][-10]) and close(texts['▼'][0], centre(span - 20)) and texts['▼'][1] < at(b['h'][-20])
    assert texts[b['d'][0]] == (2, 314) and texts[b['d'][-1]] == (340 - 50 - 10, 314) and close(texts[f'{b["c"][-1]:.2f}'][1], at(b['c'][-1]) + 4)


def test_a_tap_or_an_arrow_key_shows_another_day(drawn, phone):
    b = drawn['stocks']['0700.HK']['bars']
    got = phone(drawn, """go('#stock-0700');const c=$('chart'),out=[],read=()=>out.push([chart.i,seen('readout').trim()]);read();
        c.fire('keydown',{key:'ArrowRight'});read();c.fire('keydown',{key:'ArrowLeft'});read();c.fire('keydown',{key:'ArrowLeft'});read();c.fire('keydown',{key:'a'});read();
        c.fire('pointerdown',{clientX:1});read();c.fire('pointermove',{clientX:150,pointerType:'touch',buttons:0});read();c.fire('pointermove',{clientX:150,pointerType:'touch',buttons:1});read();
        c.fire('pointermove',{clientX:60,pointerType:'mouse',buttons:0});read();c.fire('pointerleave',{pointerType:'touch'});read();c.fire('pointerleave',{pointerType:'mouse'});read();
        c.fire('pointerdown',{clientX:339});read();c.fire('keydown',{key:'ArrowLeft'});c.fire('pointerdown',{clientX:-5});read();return out""")
    assert [i for i, _ in got] == [59, 59, 58, 57, 57, 0, 0, 31, 12, 12, 59, 59, 0]
    for i, text in got:
        k = 60 + i
        move = b['c'][k] / b['c'][k - 1] - 1
        assert text.startswith(f'{int(b["d"][k][5:7])} 月 {int(b["d"][k][8:])} 日')
        assert f'收盘 {b["c"][k]:.2f} {"+" if move > 0 else "−" if move < 0 else ""}{abs(move) * 100:.1f}%' in text
        if not b['est'][k] and b['o'][k] is not None:
            assert f'开 {b["o"][k]:.2f} 高 {b["h"][k]:.2f} 低 {b["l"][k]:.2f} · 成交 {int(b["v"][k] / 10 + .5)} 万股' in text
    odd = phone(drawn, "go('#stock-0700');return[40,50].map(i=>{drawChart(chart.st,chart.lines,i);return[seen('readout'),$('estKey').style.display]})")
    assert '半日市，只有收盘价是真的' in odd[0][0] and '高' not in odd[0][0] and '开 不明 高' in odd[1][0] and odd[0][1] == ''


def test_the_half_day_key_is_shown_only_with_a_half_day(drawn, phone):
    b = drawn['stocks']['0700.HK']['bars']
    b['est'][100] = 0
    b['est'][10] = 1
    shown = "go('#stock-0700');const a=$('estKey').style.display;$('spanChips').kids[1].fire('click');return[a,$('estKey').style.display,S.span,chart.n,$('spanChips').kids.map(c=>c.attrs['aria-pressed'])]"
    assert phone(drawn, shown) == ['none', '', 120, 120, ['false', 'true']]


def cells(name):
    return f"$('{name}').all(e=>e.tag==='tr').map(r=>r.kids.map(c=>c.seen.trim()))"


def test_the_price_table_lists_the_last_twenty_days(drawn, phone):
    b = drawn['stocks']['0700.HK']['bars']
    b['est'][100], b['est'][118], b['o'][110] = 0, 1, None
    head, *rows = phone(drawn, f"go('#stock-0700');return {cells('priceTable')}")
    colours = phone(drawn, "go('#stock-0700');return $('priceTable').all(e=>e.tag==='tr').slice(1).map(r=>r.kids[2].className)")
    assert head == ['日期', '收盘', '涨跌', '开盘', '最高', '最低', '成交(万股)'] and len(rows) == 20
    for k, row, colour in zip(range(119, 99, -1), rows, colours):
        move = b['c'][k] / b['c'][k - 1] - 1
        want = [b['d'][k][5:], f'{b["c"][k]:.2f}', f'{"+" if move > 0 else "−" if move < 0 else ""}{abs(move) * 100:.1f}%']
        want += ['半日市，只有收盘价是真的'] if k == 118 else ['不明' if b['o'][k] is None else f'{b["o"][k]:.2f}', f'{b["h"][k]:.2f}', f'{b["l"][k]:.2f}', f'{int(b["v"][k] / 10 + .5)}']
        assert row == want and colour == ('up' if move >= 0 else 'down')
    short = copy.deepcopy(drawn)                                                             # a stock listed a few days ago
    short['stocks']['0700.HK']['bars'] = {k: v[:3] for k, v in b.items()}
    assert [r[2] for r in phone(short, f"go('#stock-0700');return {cells('priceTable')}")][-1] == '—'


def trades(n):
    return [dict(entry_date=f'2025-01-{i + 1:02d}', exit_date=f'2025-02-{i + 1:02d}', side='SHORT' if i % 3 == 0 else 'LONG', reason='TARGET' if i % 4 == 0 else 'STOP',
                 net_r=2.9 if i % 4 == 0 else -1.234) for i in range(n)]


@pytest.mark.parametrize('n', [0, 5, 6, 30])
def test_past_trades_of_a_stock_are_counted_and_listed_newest_first(live, phone, n):
    done = trades(n)
    live['stocks']['0700.HK']['bt']['h20_r3'].update(trades=done, metrics=dict(trades=n, win_rate=.25, mean_r=-.2, small_sample=n < 30))
    text, rows, more, own, table = phone(live, f"go('#stock-0700');const a=[seen('history'),{cells('history')},$('history').all(e=>e.tag==='summary').map(e=>e.seen.trim())];go('#research');"
                                               f"return[...a,seen('stockBt'),{cells('stockBt')}]")
    want = [[t['entry_date'], '买入' if t['side'] == 'LONG' else '卖出', '到了目标价' if t['reason'] == 'TARGET' else '碰到止损价', '赚 2,900' if t['net_r'] > 0 else '亏 1,234'] for t in done[::-1]]
    if not n:
        assert '2020 年以来没有做完的信号' in text and rows == more == []
    else:
        won = sum(t['net_r'] > 0 for t in done)
        assert f'照规则做过 {n} 次：赚 {won} 次，亏 {n - won} 次。' in text and ('次数太少' in text) == (n < 30)
        assert [r for r in rows if r[0] != '进场日'] == want and more == ([f'看更早的 {n - 5} 次'] if n > 5 else [])
        assert [r for r in table if len(r) == 5][1:] == [[t['entry_date'], t['exit_date'], w[1], w[2], '+2.90' if t['net_r'] > 0 else '-1.23'] for t, w in zip(done[::-1], want)]
    assert '25%' in own and '−200' in own and (f'只有 {n} 笔（少于 30 笔）' in own) == (n < 30)


def test_orders_that_led_to_no_trade_are_listed_with_their_reason(live, phone):
    live['stocks']['0700.HK']['bt']['h20_r3'].update(trades=[], metrics=dict(trades=0, win_rate=None, mean_r=None, small_sample=True), audit=[
        dict(signal='2026-12-01', status='SKIPPED', reason='OVERLAP'), dict(signal='2026-12-02', status='UNRESOLVED', reason='END_OF_DATA'), dict(signal=DAY, status='PENDING', reason='AWAITING_NEXT_SESSION')])
    look = f"go('#stock-0700');go('#research');return[seen('stockBt'),{cells('stockBt')},withClass('stockBt','tile').map(t=>[t.kids[0].seen,t.kids[0].className])]"
    text, rows, tiles = phone(live, look)
    assert '腾讯控股 的战绩' in text and '跳过 / 未了结 / 待执行（3）' in text and tiles == [['0', ''], ['—', ''], ['—', '']]
    assert rows == [['2026-12-01', '跳过', '已有持仓，跳过'], ['2026-12-02', '未了结', '还在持仓中（未平仓）'], [DAY, '待执行', '等下一个交易日开盘']]
    for mean, shown in ((.35, ['+350', 'up']), (-.35, ['−350', 'down'])):
        live['stocks']['0700.HK']['bt']['h20_r3']['metrics'].update(trades=40, win_rate=.4, mean_r=mean)
        assert phone(live, look)[2] == [['40', ''], ['40%', ''], shown]


def test_raw_records_are_newest_first(live, phone):
    live['stocks']['0700.HK']['signals'] = [dict(date='2026-12-21', side='SHORT', state='WATCH', score=65, stop=105., target=85., gates='quiet; trend'),
                                            dict(date=DAY, side='LONG', state='READY', score=100, stop=95., target=115., gates='')]
    assert phone(live, f"go('#stock-0700');return {cells('sigTable')}")[1:] == [[DAY, '买入', '信号出现', '100', '95.00', '115.00', '0 项'],
                                                                                ['2026-12-21', '卖出', '还在等', '65', '105.00', '85.00', '2 项']]


def test_the_statistics_page_shows_each_number_in_its_own_row(live, phone):
    stat = lambda n, mean, t: dict(n=n, mean=mean, t=t, win_rate=n / 1000, ci95=[mean - .1, mean + .1])
    live['quality']['covered'] = 92
    live['research']['h20_r3'].update(all=stat(300, -.25, -3.5), gross=stat(310, .05, 1.), long=stat(170, -.2, -2.), short=stat(130, -.3, -3.), random_control=stat(900, -.2, -6.),
                                      signal_minus_random=stat(290, -.05, -.7), ready=350, unresolved=4, pending=2, skipped=dict(OVERLAP=40, ENTRY_GAP=4),
                                      random_control_requested=1500, random_control_completed=1450, by_year={'2025': stat(200, -.3, -3.), '2026': stat(100, .1, 1.)},
                                      verdict=dict(level='bad', title='过去不赚钱', text='专业说明', plain='大白话。'))
    text, rows, tiles, look = phone(live, f"go('#research');return[seen('pooled'),{cells('pooled')},withClass('pooled','tile').map(t=>[t.seen.trim(),t.kids[0].className]),$('pooled').className]")
    assert [r for r in rows if len(r) == 5][1:] == [
        ['全部', '300', '-0.25', '30%', '-3.5'], ['零成本重跑', '310', '+0.05', '31%', '1.0'], ['买入（做多）', '170', '-0.20', '17%', '-2.0'],
        ['卖出（做空）', '130', '-0.30', '13%', '-3.0'], ['随机进场对照', '900', '-0.20', '90%', '-6.0'], ['策略 − 随机', '290', '-0.05', '29%', '-0.7']]
    assert [r for r in rows if len(r) == 4][1:] == [['2025', '200', '-0.30', '20%'], ['2026', '100', '+0.10', '10%']]
    assert tiles == [['300照做过几次', ''], ['30%赚钱的比例', ''], ['−250平均每次赚亏', 'down']] and look == 'card lvl-bad'
    for part in ('零成本组 310 笔，有成本组 300 笔', '信号记录 350 次：完成 300，跳过 44，未了结 4，待下一交易日 2。', '随机对照完成 1450/1500 次；有效配对 290/300 笔',
                 '-0.35R ~ -0.15R', '策略 − 随机：-0.15R ~ +0.05R', '本次成功扫描的 92 只', '到目标（止损的 3 倍）或拿满 20 个交易日就离场'):
        assert part in text, part
    live['research']['h20_r3']['all']['mean'] = .25
    assert phone(live, "go('#research');return withClass('pooled','tile').map(t=>[t.seen.trim(),t.kids[0].className])")[2] == ['+250平均每次赚亏', 'up']


def test_choosing_another_exit_changes_the_statistics(live, phone):
    live['research']['h5_r5'].update(all=dict(n=77, mean=.1, t=1., win_rate=.4), verdict=dict(level='none', title='另一种', plain='别的结果。', text=''))
    text = phone(live, "go('#research');const pick=(id,v)=>$(id).fire('change',{target:{value:v}});pick('horizon','5');pick('reward','5');return seen('pooled')")
    assert '另一种' in text and '到目标（止损的 5 倍）或拿满 5 个交易日就离场' in text and '77' in text


@pytest.mark.parametrize('change, level, says', [
    (lambda runs: runs.clear(), 'none', '还没有真实行情的运行记录'),
    (lambda runs: None, 'bad', '没有一种卖法及格'),
    (lambda runs: runs[0].update(selected='E02a'), 'mixed', 'E02a 通过开发期，按规则还要跑一次锁定检验期。这还不是最终结论。'),
    (lambda runs: runs.append(dict(runs[0], period='test', final=dict(variant='E02a', hypothesis=False, signal=False))), 'bad', 'E02a 在锁定检验期没有及格'),
    (lambda runs: runs.append(dict(runs[0], period='test', final=dict(variant='E02a', hypothesis=True, signal=False))), 'mixed', '但策略本身扣成本后仍不赚钱'),
    (lambda runs: runs.append(dict(runs[0], period='test', final=dict(variant='E02a', hypothesis=True, signal=True))), 'good', '而且扣成本后两期都赚钱'),
])
def test_each_outcome_of_the_exit_experiment_has_its_own_words(live, phone, change, level, says):
    """The outcomes other than the real one are invented here; only their wording is checked."""
    change(live['prereg']['h07']['runs'])
    text, look = phone(live, "go('#research');return[seen('h07'),$('h07').className]")
    assert says in text and look == f'card lvl-{level}' and ('锁定检验期\n' in text) == any(r['period'] == 'test' for r in live['prereg']['h07']['runs'])


def test_the_quality_table_tells_what_was_not_checked(live, phone):
    text = phone(live, "return seen('quality')")
    assert '快到的半日市' in text and '2026-12-24、2026-12-31' in text and '恒安国际 1044.HK：近 61 个交易日缺 1 天行情' in text and '所有股票都检查成功' not in text
    assert '价格口径synthetic' in text.replace('\n', '')
    live['meta']['basis'] = 'dividend_adjusted_v1'
    live['quality'].update(errors={}, upcoming_half_days=[])
    text = phone(live, "return seen('quality')")
    assert '价格口径分红复权' in text.replace('\n', '') and '快到的半日市' not in text and '所有股票都检查成功' in text and '这次没法检查' not in text


def test_the_ladder_marks_the_price_between_stop_and_target(live, phone):
    got = phone(live, """const at=(...a)=>ladder(...a).all(e=>e.tag==='b'&&e.attrs.style).map(e=>e.attrs.style)[0];
        return[at(95,100,115),at(105,100,85),at(95,90,115),at(95,120,115),ladder(95,100,115).attrs['aria-label'],ladder(105,100,85).seen]""")
    assert got[:4] == ['left:25%', 'left:25%', 'left:0%', 'left:100%'] and got[4] == '止损 95.00，现价 100.00，目标 115.00'
    assert re.search(r'止损（认错）\s*105\.00 \+5\.0%\s*目标（获利）\s*85\.00 −15\.0%', got[5])


def test_numbers_are_printed_with_their_sign(live, phone):
    got = phone(live, """return[[1.25,-2,0,null,NaN].map(v=>[fmt(v),sgn(v),pct(v),change(v),money(v)]),more(.1),more(-.1),more(0),zhDay('2025-03-09',true),zhDay('2026-03-09'),zhDay(null)]""")
    assert got[0] == [['1.25', '+1.25', '125.0%', '+125.0%', '1 港元'], ['-2.00', '-2.00', '-200.0%', '−200.0%', '-2 港元'], ['0.00', '0.00', '0.0%', '0.0%', '0 港元'],
                      ['—'] * 5, ['—'] * 5]
    assert got[1:] == ['强 10.0%', '弱 10.0%', '强 0.0%', '2025 年 3 月 9 日（周日）', '3 月 9 日', '—']


def test_the_stock_page_head_and_quiet_stock(live, phone):
    live['rank'] = [candidate('0700.HK', 'LONG', 'NO_SETUP', name='腾讯控股', name_hk='騰訊控股', rs20=-.031, short_designated='N', dropped=None)]
    b = live['stocks']['0700.HK']['bars']
    b['c'][-2:], b['raw'][-1], b['ma20'][-1] = [100., 98.], 98., 99.
    head, setup, colour = phone(live, "go('#stock-0700');return[seen('stockHead'),seen('setup'),$('stockHead').all(e=>e.classList.contains('down')).length]")
    assert '腾讯控股00700 · 金融98.00 −2.0%' in head.replace('\n', '') and '近 20 天比恒指弱 3.1% · 一手 500 股 · 港交所名称 騰訊控股' in head and '可以做空' not in head and colour == 1
    assert '最近 15 个交易日没有“放量突破”' in setup and '现在股价在 20 日均线下面' in setup
    b['ma20'][-1] = 98.
    assert '现在股价在 20 日均线上面' in phone(live, "go('#stock-0700');return seen('setup')")


def test_an_unknown_address_opens_the_first_page(live, phone):
    on = "document.querySelectorAll('section.view').filter(s=>s.classList.contains('on')).map(s=>s.id)"
    tab = "document.querySelectorAll('#tabs a').filter(s=>s.classList.contains('on')).map(s=>s.dataset.v)"
    got = phone(live, "const out=[];for(const v of['','#nothing','#sector','#about','#stock/0700.HK','#stock-9988','#stock-%']){go(v);out.push([" + on + "," + tab + ",S.ticker])}return out")
    assert [g[0] + g[1] for g in got] == [[f'v-{v}', v] for v in ('radar', 'radar', 'sector', 'about', 'stock', 'stock', 'stock')]
    assert got[4][2] == '0700.HK' and got[5][2] == '9988.HK' and got[6][2]


def test_colours_agree_with_signs_and_words_everywhere(live, phone):
    """Green is a rise, a gain or a buy; red is a fall, a loss or a sale. Checked on every tab and every stock page."""
    live['stocks']['0700.HK']['follow'] = [dict(HELD, side='LONG'), dict(HELD, side='SHORT', ret=-.03)]
    live['stocks']['0700.HK']['bt']['h20_r3'].update(trades=trades(9))
    live['prereg']['h07']['runs'][0]['variants'][1]['own']['mean'] = .12                    # invented: all real ones are losses
    got = phone(live, """const out=[],look=()=>out.push(...document.body.all(e=>/^(up|down)$|(^| )(up|down)( |$)/.test(e.className)).map(e=>[e.classList.contains('up'),e.textContent.trim()]));
        S.all=true;list();for(const v of['radar','sector','research','about','stock-0700','stock-9988','stock-1088']){go('#'+v);look()}return out""")
    good, bad = ('+', '赚', '买入', '▲', '及格', '过关'), ('−', '-', '亏', '卖出', '做空', '▼', '不及格', '没过关')
    judged = [(up, text) for up, text in got if text.startswith(good + bad)]
    assert len(judged) > 60 and {up for up, _ in judged} == {True, False}
    assert not [(up, text) for up, text in judged if up != text.startswith(good) and not re.fullmatch(r'[-+−]?0[.0]*[R%]?', text)]


def test_a_stock_outside_the_index_is_said_to_be_outside(live, phone):
    text, cards = phone(live, "go('#stock-1234');return[seen('stockHead')+seen('setup'),['chartCard','sizer','history','sigCard'].map(id=>$(id).style.display)]")
    assert text.split() == ['没有这只股票的数据。只收录恒生指数的', '95', '只成分股。'] and cards == ['none'] * 4
    assert phone(live, "go('#stock-1044');return seen('stockHead')").strip() == '恒安国际这次没法检查：近 61 个交易日缺 1 天行情'
    text, cards = phone(live, "go('#stock-1044');go('#stock-0700');return[seen('stockHead'),['chartCard','sizer','history','sigCard'].map(id=>$(id).style.display)]")
    assert '腾讯控股' in text and cards == [''] * 4


def test_tapping_an_underlined_word_explains_it(live, phone):
    """The note stays on the screen: a word at the right edge, or one near the bottom, opens it to the left or above."""
    got = phone(live, """go('#stock-9988');const word=$('setup').all(e=>e.classList.contains('term')&&e.textContent==='止损')[0],tip=$('tip'),out=[];
        for(const[left,top]of[[40,100],[360,100],[40,760]]){word.getBoundingClientRect=()=>({left,top,bottom:top+20,width:20,height:20});tip.getBoundingClientRect=()=>({height:90});
          document.body.fire('click',{target:word});out.push([tip.style.display,tip.textContent,parseFloat(tip.style.left),parseFloat(tip.style.top)])}
        document.body.fire('click',{target:$('headline')});out.push(tip.style.display);return out""")
    (_, text, x, y), (_, _, right, _), (_, _, _, low), gone = got
    assert text.startswith('止损 = 事先定好的认错价') and (x, y) == (40, 128) and right == 375 - 300 - 12 and low + 90 < 760 and gone == 'none'


@pytest.mark.parametrize('kept', ['{"horizon":null}', '{"horizon":"7","reward":"4"}', '{"horizon":"5","reward":"9"}', 'not json', 'null', '[1]', '"x"'])
def test_settings_of_another_version_do_not_break_the_record(live, phone, monkeypatch, kept):  # noqa: F811
    """What the reader chose last time stays on the phone for years. One that is no longer offered left "拿满 null 个交易日"
    and a part that could not be drawn, on every visit."""
    monkeypatch.setenv('HSI_UI', kept)
    said, chosen = phone(live, "go('#research');return[seen('v-research'),[S.horizon,S.reward,$('horizon').value,$('reward').value]]")
    assert '拿满 20 个交易日' in said and not re.search('null|undefined|显示不出来', said)
    assert chosen == ['20', '3', '20', '3']


def test_a_choice_that_is_still_offered_is_kept(live, phone, monkeypatch):  # noqa: F811
    monkeypatch.setenv('HSI_UI', '{"horizon":"5","reward":"5"}')
    assert phone(live, "go('#research');return[S.horizon,S.reward]") == ['5', '5']


def test_a_page_cut_off_in_the_download_says_so(live, phone):  # noqa: F811
    """Without its last part the page is only a row of tabs. The sentence works without any script and goes once one runs."""
    phone(live, 'return 0')
    html = (build_site.OUT / 'index.html').read_text(encoding='utf-8')
    before_the_data = html[:html.index('id="hsi-data"')]
    assert '网页没有下载完：<a href="./">点这里重新打开</a>' in re.search(r'<p [^>]*id="freshness".*?</p>', before_the_data)[0]


def test_half_cent_prices_are_shown_as_they_are(live, phone):
    """Since 3 August 2026 stocks from 0.50 to 10 dollars trade in steps of half a cent. A close of 4.275 was shown as 4.28, one of 0.255 as 0.26."""
    for close, stop, target in ((4.275, 4.167, 4.599), (.255, .247, .279)):
        for r in live['rank'][:2]:
            r.update(candidate(r['ticker'], 'LONG', 'READY', close=close, stop=stop, target=target, anchor=close - .005, open_range=build_site.open_range(close, stop, 'LONG')))
        position = dict(HELD, side='LONG', entry=close, stop=stop, target=target)
        live['stocks']['0700.HK']['follow'] = [dict(position, **more) for more in (
            {}, dict(until='2026-12-22'), dict(status='UNSETTLED', gap='2026-12-22'), dict(status='UNSETTLED', reason='UNKNOWN_EXIT_OPEN', exit_date='2026-12-22'),
            dict(status='CLOSED', reason='STOP', exit_date='2026-12-22', exit=stop), dict(status='REVISED'))]
        live['rank'][2].update(state='NO_SETUP', dropped=dict(date='2026-12-15', side='LONG', level=close))
        b = live['stocks']['0700.HK']['bars']
        b.update({k: [close] * 120 for k in ('o', 'h', 'l', 'c', 'raw')})
        card, page, row, *labels = phone(live, """go('#stock-0700');const labels=id=>$(id).all(e=>e.attrs['aria-label']).map(e=>e.attrs['aria-label']).join();
            return[$('ready').kids[0].seen,seen('v-stock'),seen('follow'),labels('ready'),labels('v-stock'),gaveUp(D.rank[2].dropped)]""")
        for text in (card, page, row, *labels):                       # any price: the plan, its range, the ladder read aloud, the calculator, the tables
            assert not (cents := re.search(r'(?<![\d.])\d\.\d\d(?!\d)', text)), text[max(0, cents.start() - 40):cents.end()]
        for text, times in ((card, 3), (page, 8), (row, 1)):
            assert text.count(f'{close:.3f}') >= times and not re.search(rf'(?<![\d.]){close:.2f}(?!\d)', text), text
        assert f'跌到 {stop:.3f}' in card and f'放量涨破 {close - .005:.3f}' in card and f'涨到 {target:.3f}' in row
    assert phone(live, "return[9.995,10,10.5,99.999,null].map(price)") == ['9.995', '10.00', '10.50', '100.00', '—']


def test_an_explanation_works_without_a_finger_and_goes_away_with_a_scroll(live, phone):
    """It stayed over the text while the page moved under it, and neither a keyboard nor a screen reader could find the words with one."""
    got = phone(live, """const on={},tip=$('tip'),out=[];addEventListener=(k,f)=>on[k]=f;tipSetup();const words=[...$('aboutText').all(e=>e.classList.contains('term')),...$('v-sector').all(e=>e.classList.contains('term'))];
        words[0].click=()=>document.body.fire('click',{target:words[0]});
        for(const go of[()=>document.body.fire('keydown',{key:'Enter',target:words[0]}),()=>on.scroll(),()=>{let kept=true;document.body.fire('keydown',{key:' ',target:words[0],preventDefault(){kept=false}});if(kept)on.scroll()},()=>document.body.fire('keydown',{key:'Escape',target:words[0]}),
          ()=>document.body.fire('keydown',{key:'Enter',target:$('headline')})]){go();out.push(tip.style.display)}
        return[out,words.map(w=>[w.attrs.role,String(w.attrs.tabindex)])]""")
    assert got[0] == ['block', 'none', 'block', 'none', 'none'] and len(got[1]) > 5 and all(w == ['button', '0'] for w in got[1])


def test_the_opening_does_not_wipe_a_half_typed_name(live, phone):
    """The page redraws the stock by itself when its state changes; that emptied the field somebody was typing in."""
    got = phone(live, f"go('#stock-0700');$('stockSearch').value='华';at('{OPEN}');const a=[snapshotState,$('stockSearch').value];go('#stock-9988');return[...a,$('stockSearch').value]")
    assert got == ['historical', '华', '']
