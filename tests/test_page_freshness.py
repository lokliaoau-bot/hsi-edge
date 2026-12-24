"""Old results must look old: how long ago, why, and what to do (the site stood still from 16 to 22 December 2026)."""
import pandas as pd
import pytest

import build_site
from edge.calendar import half_days
from test_phone_page import CLOSED, EVENING, OPEN, demo, live, phone  # noqa: F401  (fixtures)

LOOK = """go('#stock-0700');const f=$('freshness');
return{note:f.seen.trim(),alarm:f.className==='alarm',link:f.all(e=>e.tag==='a').length,head:$('headline').all(e=>e.classList.contains('answer'))[0].seen.trim(),follow:seen('follow'),setup:seen('setup')}"""
TOLD = "asked=Date.now();header();"                         # the site has just answered that it has nothing newer
HELD = dict(status='HELD', side='LONG', signal_date='2026-12-21', entry_date='2026-12-22', entry=99, stop=94.5, target=112.5, sessions=2, ret=.01)


@pytest.fixture
def aged(live):
    live['stocks']['0700.HK']['follow'] = [dict(HELD)]
    return live


def test_closes_follow_the_exchange_calendar():
    got = build_site.next_closes('2026-12-23')
    assert len(got) == build_site.CLOSES
    # Half-days close at noon; Christmas, the weekend and New Year's Day are not sessions.
    assert got[:6] == ['2026-12-24T04:00Z', '2026-12-28T08:00Z', '2026-12-29T08:00Z', '2026-12-30T08:00Z', '2026-12-31T04:00Z', '2027-01-04T08:00Z']
    assert pd.Timestamp('2027-02-05') in half_days() and '2027-02-05T04:00Z' in got and '2027-02-10T08:00Z' in got


def test_every_build_carries_the_closing_times(demo):
    assert demo['meta']['closes'] == build_site.next_closes(demo['meta']['data_date'])


def test_one_missed_close_is_normal_two_are_an_alarm(aged, phone):
    fresh = phone(aged, LOOK, now=EVENING)
    assert not fresh['alarm'] and fresh['head'].startswith('2 只股票') and '只算到' not in fresh['follow'] + fresh['setup']
    for now, days in ((CLOSED, None), ('2026-12-28T07:59:00Z', None), ('2026-12-28T12:00:00Z', 2), ('2026-12-30T09:00:00Z', 4), ('2027-01-04T23:00:00Z', 6)):
        old = phone(aged, TOLD + LOOK, now=now)
        assert old['alarm'] is (days is not None) and old['link'] == int(old['alarm'])
        if days:
            assert f'停更了：结果还停在 12 月 23 日，后面已经有 {days} 个交易日收盘，都没有更新' in old['note'] and '别照着做' in old['note']
            assert '通常当晚' not in old['note']               # after days of nothing this is no longer true
        else:
            assert '通常当晚到第二天更新' in old['note']
        # The big line and the open positions carry the date too, not only the small print on top.
        assert old['head'].startswith('12 月 23 日：2 只股票')
        assert '只算到 12 月 23 日收盘' in old['follow'] and '只算到 12 月 23 日收盘' in old['setup']


def test_a_late_update_of_one_day_is_not_called_a_failure(aged, phone):
    """GitHub has started the update up to 21 hours late, past noon of the next day; that day may close at noon."""
    aged['meta'].update(data_date='2026-12-29', snapshot=build_site.snapshot_window('2026-12-29'), closes=build_site.next_closes('2026-12-29'))
    assert not phone(aged, LOOK, now='2026-12-31T06:30:00Z')['alarm']
    assert phone(aged, TOLD + LOOK, now='2026-12-31T07:30:00Z')['alarm']


def test_without_a_network_the_page_does_not_claim_there_is_no_new_result(aged, phone):
    offline = 'navigator.onLine=false;updateFreshness();' + LOOK
    day = phone(aged, offline, now=CLOSED)
    assert '手机没有网络，看不到有没有新结果' in day['note'] and '新结果还没出来' not in day['note'] and not day['alarm']
    week = phone(aged, offline, now='2026-12-30T09:00:00Z')
    assert week['alarm'] and '手机里存的是 12 月 23 日的结果，后面已经有 4 个交易日收盘' in week['note'] and '停更了' not in week['note']
    assert not week['link']                                    # nothing to open without a network


def test_age_beyond_the_calendar_in_the_page_is_still_an_alarm(aged, phone):
    assert '40 个以上交易日收盘' in phone(aged, LOOK, now='2027-06-01T00:00:00Z')['note']


def test_open_page_notices_the_second_missed_close_by_itself(aged, phone):
    first, second = phone(aged, "const a=seen('freshness');at('2026-12-28T12:00:00Z');" + TOLD + "return[a,seen('freshness')]", now='2026-12-28T02:00:00Z')
    assert '停更了' not in first and '停更了' in second


def test_market_opening_does_not_wipe_own_prices_from_the_calculator(aged, phone):
    """At the open the page turns to history and drew the calculator anew, just when the reader types the price really paid."""
    box = "const box=()=>$('sizer').all(e=>e.tag==='input').map(e=>e.value);go('#stock-0700');const type=(i,v)=>{const e=$('sizer').all(e=>e.tag==='input')[i];e.value=v;e.fire('input')};"
    kept, text, setup = phone(aged, box + f"type(2,'101.5');type(3,'96');at('{OPEN}');return[box(),seen('sizer'),seen('setup')]")
    assert kept[2:4] == ['101.5', '96'] and '照规则，101.50 买入的目标价是 118.00' in text and '历史参考计划' in setup
    # Prices the page had filled in are old now and still go, also when only the capital was changed.
    assert phone(aged, box + f"type(0,'50000');at('{OPEN}');return box()")[2:4] == ['', '']
    # Another stock starts with its own prices.
    assert phone(aged, box + "type(2,'101.5');go('#stock-9988');return box()")[2] != '101.5'


def test_only_an_answer_from_the_site_can_prove_that_updates_have_stopped(aged, phone):
    """On a hanging connection the saved page appears although the site has newer results: it must not blame the site."""
    site = """location.protocol='https:';globalThis.fetch=async()=>({ok:true,json:async()=>ANSWER});"""
    now, m = '2026-12-29T09:00:00Z', aged['meta']
    silent = phone(aged, LOOK, now=now)
    assert silent['alarm'] and '太旧了：这里是 12 月 23 日的结果，后面已经有 3 个交易日收盘' in silent['note'] and '还没问到' in silent['note']
    assert '停更' not in silent['note'] and '故障' not in silent['note'] and not silent['link'] and '别照着做' in silent['note']
    answer = f"let ANSWER={{built_utc:'{m['built_utc']}',data_date:'{m['data_date']}'}};"
    told = phone(aged, answer + site + 'await checkVersion(false);' + LOOK, now=now)
    assert '停更了' in told['note'] and told['link'] == 1
    # A rebuild that still has the old prices proves it just as well; an answer from before the closes does not.
    rebuilt = answer.replace(m['built_utc'], '2026-12-29T02:00:00+00:00')
    assert '停更了' in phone(aged, rebuilt + site + 'await checkVersion(false);' + LOOK, now=now)['note']
    early = phone(aged, answer + site + "await checkVersion(false);at('2026-12-29T09:00:00Z');" + LOOK, now='2026-12-24T05:00:00Z')
    assert '还没问到' in early['note'] and '停更' not in early['note']


def test_capital_is_kept_before_a_stop_price_is_typed(aged, phone):
    box = "go('#stock-1088');const type=(i,v)=>{const e=$('sizer').all(e=>e.tag==='input')[i];e.value=v;e.fire('input')};"
    assert phone(aged, box + "type(0,'500000');type(1,'1');return[S.equity,S.risk]") == [500000, 1]
    assert phone(aged, box + "type(0,'500000');type(1,'90');type(0,'-5');return[S.equity,S.risk]") == [500000, .3]


def test_last_day_on_a_half_day_says_so(aged, phone):
    aged['stocks']['0700.HK']['follow'] = [dict(HELD, sessions=aged['meta']['plan']['days'] - 1)]
    got = phone(aged, "return[seen('headline'),seen('follow')]")
    assert '12 月 24 日（只开半天）收盘前该离场' in got[0] and '12 月 24 日（只开半天）收盘前也要卖出' in got[1]
