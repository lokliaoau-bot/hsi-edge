"""The phone app shows pre-registered H07 records exactly as the registered gates read them."""
import json
import shutil
from pathlib import Path

import pytest

import build_site

RECORD = 'H07-dev-20261214T051401Z-d4a9fd'
SOURCE = build_site.RESULTS / f'{RECORD}.json'


def copy_record(tmp_path, edit=None, name=RECORD):
    res = json.loads(SOURCE.read_text(encoding='utf-8'))
    if edit:
        edit(res)
    (tmp_path / f'{name}.json').write_text(json.dumps(res, ensure_ascii=False), encoding='utf-8')
    return tmp_path


def test_committed_dev_record_is_shown_as_failed():
    p = build_site.h07_runs()
    run = next(r for r in p['runs'] if r['run_id'] == RECORD)
    assert run['period'] == 'dev' and run['passed'] == [] and run['selected'] is None and run['final'] is None
    assert [v['name'] for v in run['variants']] == ['E01', 'E02a', 'E02b', 'E02c']
    ctl = run['variants'][0]
    assert ctl['control'] and ctl['own']['n'] == 271 and ctl['own']['mean'] == pytest.approx(-0.2351)
    e02a = run['variants'][1]
    assert e02a['delta']['n'] == 270 and e02a['delta']['mean'] == pytest.approx(0.0564) and e02a['passed'] is False
    assert p['gate']['min_delta'] == 0.10 and p['gate']['min_n'] == 200
    assert '没有变体通过预注册门槛' in run['summary_zh']
    json.dumps(p, allow_nan=False)                       # page_json refuses NaN


def test_record_matches_research_ledger_hash():
    # Copied byte for byte from research-ledger (result_sha256 in its trials.csv).
    import hashlib
    assert hashlib.sha256(SOURCE.read_bytes()).hexdigest() == \
        '757d2e4ed949691307060588bb8ec2611eb64535cf5ef17511cb24281ba69392'


def test_stored_decision_must_match_registered_gates(tmp_path):
    def flip(res):
        res['decision']['per_variant']['E02a']['hypothesis'] = True
        res['decision']['passed'] = ['E02a']
        res['decision']['selected'] = 'E02a'
    with pytest.raises(ValueError, match='registered gates'):
        build_site.h07_runs(copy_record(tmp_path, flip))


def test_tampered_statistics_cannot_turn_a_fail_into_a_pass(tmp_path):
    def inflate(res):                                  # numbers edited, stored decision left as "failed"
        d = res['variants']['E02a']
        d['delta'].update(mean=0.5, t=5.0)
        d['delta_cost15'].update(mean=0.5, t=5.0)
        for h in d['delta_halves'].values():
            h.update(mean=0.5, t=5.0)
    with pytest.raises(ValueError, match='registered gates'):
        build_site.h07_runs(copy_record(tmp_path, inflate))


@pytest.mark.parametrize('edit', [lambda r: r.update(mode='demo'), lambda r: r.update(hypothesis='H01'),
                                  lambda r: r.update(run_id='H07-dev-other')])
def test_only_real_h07_records_named_by_their_run_id(tmp_path, edit):
    with pytest.raises(ValueError, match='not a real-data H07 record'):
        build_site.h07_runs(copy_record(tmp_path, edit))


def test_no_records_shows_nothing(tmp_path):
    assert build_site.h07_runs(tmp_path)['runs'] == []


def test_template_renders_h07_card():
    html = build_site.TEMPLATE.read_text(encoding='utf-8')
    assert html.count('id="h07"') == 1 and 'function h07View()' in html
    assert "if(v==='research'){part('ranking',rankingView);part('h07',h07View);" in html
    assert '不是买卖建议' in html[html.index('function h07View()'):html.index('function stockBtView()')]


def test_h07_card_reads_payload_in_node():
    """Run h07View() against the real payload with a minimal DOM stub: no exception, honest wording."""
    node = shutil.which('node')
    if not node:
        pytest.skip('node not installed')
    import subprocess
    html = build_site.TEMPLATE.read_text(encoding='utf-8')
    js = html[html.index('function h07View()'):html.index('function stockBtView()')]
    payload = json.dumps(dict(prereg=dict(h07=build_site.h07_runs())), ensure_ascii=False)
    script = r'''
const out=[];
function h(tag,attrs,...kids){return {tag,attrs:attrs||{},kids:kids.flat(Infinity).filter(k=>k!=null)}}
const text=n=>n==null?'':typeof n!=='object'?String(n):n.kids.map(text).join('');
const box={className:''};const $=id=>box;
const put=(b,...k)=>{out.push(...k.map(text))};
const term=(l)=>h('span',{},l);const fmt=(v,d=2)=>v==null?'—':Number(v).toFixed(d);
const sgn=(v,d=2)=>v==null?'—':(v>0?'+':'')+Number(v).toFixed(d);const TIP={t:''};
const D=''' + payload + ''';
''' + js + '''
h07View();console.log(JSON.stringify({cls:box.className,text:out.join('|')}));'''
    r = subprocess.run([node, '-e', script], capture_output=True, encoding='utf-8', timeout=60)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    assert got['cls'] == 'card lvl-bad'
    assert '没有一种卖法及格' in got['text'] and '不及格' in got['text'] and '及格线' in got['text'] and '比对照多赚 +0.06R' in got['text']
    assert '平均反而亏约 235 港元' in got['text']


# ---- Locked test records: the two-period verdict is recomputed, never trusted (Codex P1 on #17) ----
from edge import h07


def _real():
    return json.loads(SOURCE.read_text(encoding='utf-8'))


def _write(tmp_path, res):
    (tmp_path / f"{res['run_id']}.json").write_text(json.dumps(res, ensure_ascii=False), encoding='utf-8')


def _passing_dev(run_id='H07-dev-fake'):
    res = _real()
    res['run_id'] = run_id
    d = res['variants']['E02a']
    for stat in (d['delta'], d['delta_cost15'], *d['delta_halves'].values()):
        stat.update(mean=0.3, t=3.0)
    res['decision'] = h07.decide(res)
    assert res['decision']['selected'] == 'E02a'
    return res


def _test_record(dev, run_id='H07-test-fake', good=True, final=None):
    res = _real()
    res.update(run_id=run_id, period='test', dev_run_id=dev['run_id'])
    res['variants'] = {k: res['variants'][k] for k in ('E01', 'E02a')}
    d = res['variants']['E02a']['delta']
    d.update(n=60, mean=0.2 if good else -0.05, t=2.0 if good else -0.4)
    res['decision'] = h07.decide(res)
    res['final'] = final if final is not None else h07.final_verdict(dev['decision'], res['decision'], 'E02a')
    return res


def test_consistent_locked_test_is_shown_with_recomputed_final(tmp_path):
    dev = _passing_dev()
    _write(tmp_path, dev)
    _write(tmp_path, _test_record(dev))
    runs = {r['period']: r for r in build_site.h07_runs(tmp_path)['runs']}
    assert runs['dev']['selected'] == 'E02a'
    assert runs['test']['final'] == dict(variant='E02a', hypothesis=True, signal=False)


def test_forged_final_on_a_failed_test_is_refused(tmp_path):
    # Codex repro: failing E02a statistics, stored final claims both gates passed.
    dev = _passing_dev()
    _write(tmp_path, dev)
    _write(tmp_path, _test_record(dev, good=False, final=dict(variant='E02a', hypothesis=True, signal=True)))
    with pytest.raises(ValueError, match='final verdict differs'):
        build_site.h07_runs(tmp_path)


def test_locked_test_linked_to_a_failed_development_run_is_refused(tmp_path):
    real = _real()
    _write(tmp_path, real)                             # the real dev run selected nothing
    _write(tmp_path, _test_record(_passing_dev(real['run_id'])))   # forged test pointing at it
    with pytest.raises(ValueError, match='selected no variant'):
        build_site.h07_runs(tmp_path)


@pytest.mark.parametrize('dev_id', [None, 'H07-dev-missing'])
def test_locked_test_without_its_development_record_is_refused(tmp_path, dev_id):
    fake = _test_record(_passing_dev())
    fake['dev_run_id'] = dev_id
    _write(tmp_path, fake)
    with pytest.raises(ValueError, match='without its development record'):
        build_site.h07_runs(tmp_path)


def test_final_verdict_on_a_development_record_is_refused(tmp_path):
    res = _real()
    res['final'] = dict(variant='E02a', hypothesis=True, signal=True)
    _write(tmp_path, res)
    with pytest.raises(ValueError, match='outside a locked test'):
        build_site.h07_runs(tmp_path)
