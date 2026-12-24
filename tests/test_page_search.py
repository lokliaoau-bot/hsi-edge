"""Search: whatever a beginner types for one of the 95 stocks must find it, also when the stock has no data today."""
import json
import re
import unicodedata

import pandas as pd

import build_site
from edge.data import universe
from test_phone_page import candidate, demo, live, phone  # noqa: F401  (fixtures)

GUESSED = ('港交所', '工行', '招行', '中移动', '中海油', '汇控', '新地')
LISTED = "S.q=q;list();return seen('list')"
PICKED = "$('stockSearch').value=q;location.hash='';$('stockSearch').fire('change');return[location.hash,seen('stockMiss').trim()]"


def everything(live):
    """All 95 stocks under their real names, as build() names them; 0762 has no data."""
    names = pd.read_csv(build_site.ROOT / 'data' / 'hkex_securities.csv', dtype={'code': str}).set_index('code').name_zh
    simple = lambda n: unicodedata.normalize('NFKC', n).translate(build_site.SIMPLIFIED)
    live['rank'] = [candidate(r.ticker, '—', 'NO_SETUP', gates=['no active setup'], name=simple(names[r.code]), name_hk=names[r.code], sector=r.sector)
                    for r in universe().itertuples() if r.ticker != '0762.HK']
    live['quality'].update(errors={'0762.HK': '2026-12-23 成交量为 0（疑似停牌）'}, error_names={'0762.HK': simple(names['00762'])},
                           error_names_hk={'0762.HK': names['00762']})
    return names, simple


def ask(phone, live, body, queries):
    return dict(zip(queries, phone(live, f"return {json.dumps(queries)}.map(q=>{{{body}}})")))


def test_every_stock_is_found_by_code_and_by_both_names(live, phone):
    names, simple = everything(live)
    queries = {}
    for r in universe().itertuples():
        n = r.ticker[:-3]
        for q in (r.code, n, n.lstrip('0'), r.ticker, r.ticker.lower(), f'{r.code} {simple(names[r.code])}', names[r.code], simple(names[r.code])):
            queries[q] = r
    listed = ask(phone, live, LISTED, list(queries))
    for q, r in queries.items():
        assert simple(names[r.code]) in listed[q], q
    assert len(queries) > 500 and '这次没法检查：2026-12-23 成交量为 0' in listed['00762']


def test_short_names_and_odd_typing(live, phone):
    everything(live)
    want = {'港交所': '香港交易所', '工行': '工商银行', '招行': '招商银行', '中移动': '中国移动', '中海油': '中国海洋石油', '汇控': '汇丰控股', '新地': '新鸿基地产',
            '７００': '腾讯控股', ' 700 ': '腾讯控股', '0700.HK': '腾讯控股', 'HK.00700': '腾讯控股', 'HK0700': '腾讯控股', '0700HK': '腾讯控股', '腾讯 700': '腾讯控股', '联通': '中国联通', '聯通': '中国联通'}
    listed, picked = (ask(phone, live, body, list(want)) for body in (LISTED, PICKED))
    ticker = {r['name']: r['ticker'] for r in live['rank']} | {'中国联通': '0762.HK'}
    for q, name in want.items():
        assert name in listed[q] and '没找到' not in listed[q], q
        if q in GUESSED:                                   # 华电 also fits 华润电力: offer it, the reader decides
            assert picked[q] == ['', f'没有完全对上的，是不是找：{name}'], q
        else:
            assert picked[q] == [f'#stock-{ticker[name][:-3]}', ''], q
    # A name that is really there wins over a short-name guess, and nonsense still finds nothing.
    assert re.findall(r'（(\d+)）', ask(phone, live, LISTED, ['中国银行'])['中国银行']) == ['1']
    for q in ('蔚来', '123456', '不存在', 'x'):
        assert '没找到' in ask(phone, live, LISTED, [q])[q]


def test_several_matches_are_offered_not_guessed(live, phone):
    """阿里 opened 阿里健康 without a word, because it came first in the ranking."""
    everything(live)
    got = ask(phone, live, PICKED, ['阿里', '京东', '阿里巴巴'])
    assert got['阿里'][0] == '' and '不止一只' in got['阿里'][1] and '阿里健康' in got['阿里'][1] and '阿里巴巴' in got['阿里'][1]
    assert got['京东'][1].count('京东') == 3 and got['阿里巴巴'] == ['#stock-9988', '']


def test_build_gives_both_names_of_stocks_without_data(monkeypatch):
    from edge.scanner import scan_market as real_scan

    def scan(mode, refresh=False):
        s = real_scan(mode, tickers=['0700.HK', '0762.HK'], refresh=refresh)
        s.features.pop('0762.HK'), s.signals.pop('0762.HK')
        s.ranking, s.errors = s.ranking[s.ranking.ticker != '0762.HK'], {'0762.HK': '疑似停牌'}
        return s
    monkeypatch.setattr(build_site, 'scan_market', scan)
    q = build_site.build('demo', False, reps=0)['quality']
    assert q['error_names'] == {'0762.HK': '中国联通'} and q['error_names_hk'] == {'0762.HK': '中國聯通'}


def test_a_guess_never_opens_another_company(live, phone):
    """华电 opened 华润电力 and 国信 opened 中国电信 without a word."""
    everything(live)
    got = ask(phone, live, PICKED, ['华电', '港华', '国信'])
    assert all(hash_ == '' and note.startswith('没有完全对上的，是不是找：') for hash_, note in got.values())
