"""Mobile snapshot freshness and isolated offline-cache regressions."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from edge.calendar import snapshot_window
from test_phone_page import demo, live, phone  # noqa: F401  (fixtures)

ROOT = Path(__file__).resolve().parents[1]


def node_run(script):
    node = shutil.which('node')
    if not node:
        pytest.skip('Node is optional outside CI')
    return subprocess.run([node, '-e', script], capture_output=True, text=True,
                          check=True, timeout=15).stdout.strip()


def test_snapshot_friday_to_monday():
    w = snapshot_window('2026-12-11')
    assert w['next_session'] == '2026-12-14'
    assert w['next_open_utc'] == '2026-12-14T01:30:00+00:00'
    assert w['next_close_utc'] == '2026-12-14T08:00:00+00:00'


def test_snapshot_half_day_close():
    w = snapshot_window('2026-12-23')
    assert w['next_session'] == '2026-12-24'
    assert w['next_close_utc'] == '2026-12-24T04:00:00+00:00'


def test_snapshot_non_session_refused():
    with pytest.raises(ValueError, match='not a scheduled trading session'):
        snapshot_window('2026-12-12')


def test_javascript_freshness_boundaries():
    html = (ROOT/'web'/'mobile.html').read_text(encoding='utf-8')
    src = html[html.index('function snapshotStatus('):html.index('let snapshotState=')]
    m = dict(mode='live', built_utc='2026-12-11T10:45:00+00:00',
             snapshot=snapshot_window('2026-12-11'))
    script = src + '\nconst m='+json.dumps(m)+';\n' + """
const cases=[
 ['2026-12-13T03:00:00Z',true],['2026-12-13T03:00:00Z',false],
 ['2026-12-14T01:29:59Z',true],['2026-12-14T01:30:00Z',true],
 ['2026-12-14T07:59:59Z',false],['2026-12-14T08:00:00Z',true],
 ['2026-12-11T10:44:59Z',true]];
const out=cases.map(([t,o])=>snapshotStatus(m,Date.parse(t),o));
out.push(snapshotStatus({...m,snapshot:null},Date.now(),true));
out.push(snapshotStatus({...m,mode:'demo'},Date.now(),true));
console.log(JSON.stringify(out));
"""
    assert json.loads(node_run(script)) == [
        'dated','offline','dated','historical','historical','stale','unknown','unknown','demo']


def test_expired_plan_cannot_prefill_quotes(live, phone):
    """The page looks at the clock by itself, twice a minute, and then empties the calculator."""
    prices = """const timers=[];setInterval=(f,ms)=>timers.push([f,ms]);init();go('#stock-0700');
        const read=()=>$('sizer').all(e=>e.tag==='input').slice(2,4).map(i=>i.value),before=read();
        Date.now=()=>Date.parse('2026-12-24T01:30:00Z');for(const[f,ms]of timers)if(ms<=30000)f();return[before,read()]"""
    before, after = phone(live, prices)
    assert float(before[0]) > float(before[1]) > 0 and after == ['', '']


def test_service_worker_only_caches_own_document():
    sw = (ROOT/'web'/'sw.js').read_text(encoding='utf-8')
    script = """
const assert=require('node:assert/strict'), vm=require('node:vm');
const scope='https://example.test/hsi-edge/', handlers={}, stored=new Map(), calls=[];
let fail=false, bad=false, nonHTML=false;
const self={registration:{scope},addEventListener:(k,v)=>handlers[k]=v,
 skipWaiting:()=>Promise.resolve(),clients:{claim:()=>Promise.resolve()}};
const caches={open:async name=>{calls.push(name);return {
 put:async(k,v)=>stored.set(k,v),match:async k=>stored.get(k)}}};
const fresh={ok:true,url:scope,headers:{get:()=> 'text/html'},clone(){return this},text:async()=>'<meta name="build-stamp" content="2026-12-24T10:00:00+00:00">'};
const badResponse={ok:false,url:scope,headers:{get:()=> 'text/html'}};
const other={ok:true,url:scope,headers:{get:()=> 'application/json'}};
const fetch=async(req,opts)=>{assert.equal(opts.cache,'no-store');if(fail)throw Error('offline');
 return bad?badResponse:nonHTML?other:fresh};
vm.runInNewContext(""" + json.dumps(sw) + """,{self,caches,fetch,URL,Response});
function fire(url,mode='navigate',method='GET'){
 let result;
 handlers.fetch({request:{url,mode,method},respondWith:p=>result=p});
 return result;
}
(async()=>{
 assert.equal(fire(scope+'icon.png','no-cors'),undefined);
 assert.equal(fire('https://example.test/other/'),undefined);
 assert.equal(fire(scope,'navigate','POST'),undefined);
 assert.equal(await fire(scope),fresh);
 assert.equal(stored.get(scope+'index.html'),fresh);
 assert(calls.every(n=>n.includes(scope)));
 nonHTML=true;assert.equal(await fire(scope),other);nonHTML=false;
 assert.equal(stored.get(scope+'index.html'),fresh);
 bad=true;assert.equal(await fire(scope+'index.html'),fresh);bad=false;
 fail=true;assert.equal(await fire(scope),fresh);
 stored.clear();assert.equal((await fire(scope)).status,503);
 console.log('ok');
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    assert node_run(script) == 'ok'
