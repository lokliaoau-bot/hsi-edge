"""The phone page shows the X01 and X02 records exactly as the registered gates read them."""
import hashlib
import json

import pytest

import build_site
from test_phone_page import demo, live, phone  # noqa: F401  (fixtures)

RECORDS = {  # result_sha256 in trials.csv of the research-ledger branch
    'X01-dev-20261224T225528Z-ed9f67': 'c7479525871b84b6625e75a11590bcb0bf1638472677535984e98811fb504022',
    'X02-dev-20261224T230004Z-351483': '261d1f4fb021bdad881b1ad66ef0d58c5298a92717e27aaf2ef9f3aeceb69fc1'}


def test_records_are_the_ones_on_the_ledger():
    for name, sha in RECORDS.items():
        assert hashlib.sha256((build_site.RESULTS / f'{name}.json').read_bytes()).hexdigest() == sha


def test_five_indicators_and_none_passed():
    p = build_site.ranking_runs()
    rows = {v['name']: v for r in p['runs'] for v in r['variants']}
    assert [r['run_id'] for r in p['runs']] == list(RECORDS) and not any(r['selected'] or v['passed'] or v['pays'] for r in p['runs'] for v in r['variants'])
    assert {k: (v['periods'], v['t'], round(100 * v['ahead'], 2), round(100 * v['net'], 2)) for k, v in rows.items()} == {
        'V1': (159, .84, .22, -.27), 'V2': (159, .81, .24, -.26), 'V3': (157, .76, .22, -.28), 'W1': (135, -.71, -.33, -.83), 'W2': (132, 2.22, .42, -.08)}
    assert len(json.dumps(p, allow_nan=False)) < 3000                    # not the records of every period


@pytest.mark.parametrize('edit', [
    lambda r: r['variants']['W2']['checks'].update(b=True),
    lambda r: r.update(selected='W2'),
    lambda r: r['variants']['W2']['plain']['b'].update(t=2.5),
    lambda r: [p.update(b=p['b'] + .02) for p in r['variants']['W2']['periods']],
    lambda r: r.update(mode='demo')])
def test_a_record_that_was_changed_stops_the_build(tmp_path, edit):
    name = 'X02-dev-20261224T230004Z-351483'
    res = json.loads((build_site.RESULTS / f'{name}.json').read_text(encoding='utf-8'))
    edit(res)
    (tmp_path / f'{name}.json').write_text(json.dumps(res, ensure_ascii=False), encoding='utf-8')
    with pytest.raises(ValueError, match='registered gates|not a real-data'):
        build_site.ranking_runs(tmp_path)


def test_the_page_says_no_more_than_the_registration_allows(live, phone):  # noqa: F811
    text = phone(live, "go('#research');return seen('ranking')")
    assert '试过 5 种挑股票的办法' in text and '没有足够证据' in text and '最接近的是“空头在撤”，但扣掉买卖成本后平均是 −0.08%' in text
    assert text.count('没过关') == 5 and '没有优势' not in text and '买入信号' not in text and '不成立' not in text


def test_the_page_without_records_has_no_card(live, phone):  # noqa: F811
    live['prereg']['ranking'] = {'runs': []}
    assert '挑股票的办法' not in phone(live, "go('#research');return seen('v-research')")


def test_a_pass_in_one_period_is_not_called_a_result(live, phone):  # noqa: F811
    live['prereg']['ranking']['runs'][1]['variants'][1]['passed'] = True
    text = phone(live, "go('#research');return seen('ranking')")
    assert '“空头在撤”过了第一关。这还不是结论，要用 2024 年以后的数据再考一次。' in text
