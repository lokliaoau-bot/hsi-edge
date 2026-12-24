"""A page that stays open, a bad connection, no connection: the reader must get the newest result that can be had."""
import json
import re

import build_site
from test_mobile_freshness import ROOT, node_run
from test_phone_page import CLOSED, demo, live, phone  # noqa: F401  (fixtures)

NEW = '2026-12-24T10:00:00+00:00'
SITE = """let reloads=0,requests=0,DATE='2026-12-24';location.protocol='https:';location.reload=()=>reloads++;
globalThis.fetch=async(url,o)=>{requests++;if(url!=='version.json'||o.cache!=='no-store')throw Error(url);return{ok:true,json:async()=>({built_utc:VERSION,data_date:DATE})}};
const look=()=>[seen('freshness').trim(),seen('reload').trim(),reloads];
"""


def test_site_carries_the_version_of_its_page(monkeypatch, tmp_path):
    monkeypatch.setattr(build_site, 'OUT', tmp_path)
    page = build_site.write_site({'meta': {'built_utc': NEW, 'data_date': '2026-12-24'}}).read_text(encoding='utf-8')
    assert json.loads((tmp_path / 'version.json').read_text(encoding='utf-8')) == {'built_utc': NEW, 'data_date': '2026-12-24'}
    assert f'<meta name="build-stamp" content="{NEW}">' in page


def test_open_page_finds_out_that_a_new_version_is_there(live, phone):
    same, noticed, back, again = phone(live, f"let VERSION='{live['meta']['built_utc']}';" + SITE + f"""
        await checkVersion(true);const same=look();VERSION='{NEW}';
        await checkVersion(false);const noticed=look();await checkVersion(true);const back=look();await checkVersion(true);return[same,noticed,back,look()]""", now=CLOSED)
    assert '新结果还没出来' in same[0] and same[1:] == ['刷新', 0]
    assert noticed == ['有更新了，点右上角的“更新”（点了没变就过几分钟再点）。下面还是旧的。', '更新', 0]          # while being read: say so, do not pull the page away
    assert back[2] == 1 and again[2] == 1                             # coming back: load it, once per version (no endless reloading)


def test_new_version_does_not_wipe_what_is_being_typed(live, phone):
    got = phone(live, f"let VERSION='{NEW}';" + SITE + """
        S.q='腾讯';await checkVersion(true);const search=reloads;S.q='';
        go('#stock-0700');$('sizer').all(e=>e.tag==='input')[2].fire('input');await checkVersion(true);return[search,...look()]""")
    assert got == [0, '有更新了，点右上角的“更新”（点了没变就过几分钟再点）。下面还是旧的。', '更新', 0]


def test_version_check_is_silent_without_a_site(live, phone):
    """Double-clicked from a folder, offline, or an error answer: the page works as before."""
    got = phone(live, f"let VERSION='{NEW}';" + SITE + """
        location.protocol='file:';await checkVersion(true);location.protocol='https:';navigator.onLine=false;await checkVersion(true);const none=requests;
        navigator.onLine=true;fetch=async()=>({ok:false});await checkVersion(true);fetch=async()=>{throw Error('offline')};await checkVersion(true);return[none,...look()]""")
    assert got[0] == 0 and '下次开盘' in got[1] and got[2:] == ['刷新', 0]


WORKER = """
const assert=require('node:assert/strict'),vm=require('node:vm');
const scope='https://example.test/hsi-edge/',on={},stored=new Map(),later=[],kept=[];let network;
const self={registration:{scope},addEventListener:(k,v)=>on[k]=v,skipWaiting:async()=>{self.skipped=true},clients:{claim:async()=>{}},
 setTimeout:(f,ms,v)=>{assert(ms>=3000&&ms<=10000);later.push(()=>f(v))}};
const caches={open:async()=>({put:async(k,v)=>stored.set(k,v),match:async k=>stored.get(k)})};
const page=(name,day=name==='new'||name==='second'?24:23)=>({name,ok:true,url:scope,headers:{get:()=>'text/html; charset=utf-8'},clone(){return this},text:async()=>'<meta name="build-stamp" content="2026-12-'+day+'T10:00:00+00:00">'});

vm.runInNewContext(SW,{self,caches,URL,Response,fetch:(...a)=>network(...a)});
const open=()=>{let r;on.fetch({request:{url:scope,mode:'navigate',method:'GET'},respondWith:p=>r=p,waitUntil:p=>kept.push(p)});return r};
const tick=()=>new Promise(r=>setImmediate(r));
(async()=>{TEST})().then(()=>console.log('ok'),e=>{console.error(e);process.exitCode=1});
"""


def worker(test):
    sw = (ROOT / 'web' / 'sw.js').read_text(encoding='utf-8')
    assert node_run(WORKER.replace('SW,', json.dumps(sw) + ',').replace('TEST', test)) == 'ok'


def test_bad_connection_shows_the_saved_page_and_keeps_the_download():
    worker("""stored.set(scope+'index.html',page('old'));let arrive;network=()=>new Promise(r=>arrive=r);
      const answer=open();await tick();let shown;answer.then(r=>shown=r);await tick();assert.equal(shown,undefined);
      later[0]();assert.equal((await answer).name,'old');assert.equal(kept.length,1);
      arrive(page('new'));await kept[0];assert.equal(stored.get(scope+'index.html').name,'new');""")


def test_bad_connection_without_a_saved_page_keeps_waiting():
    worker("""let arrive;network=()=>new Promise(r=>arrive=r);const answer=open();await tick();later[0]();await tick();
      arrive(page('new'));assert.equal((await answer).name,'new');""")


def test_one_visit_is_enough_to_open_the_page_offline():
    worker("""network=async()=>page('first');let done;on.install({waitUntil:p=>done=p});await done;assert(self.skipped);
      network=async()=>{throw Error('offline')};assert.equal((await open()).name,'first');
      network=async()=>page('second');on.install({waitUntil:p=>done=p});await done;assert.equal(stored.get(scope+'index.html').name,'first');""")
    worker("""network=async()=>{throw Error('offline')};let done;on.install({waitUntil:p=>done=p});await done;assert(self.skipped);""")


def test_page_loads_nothing_from_other_sites():
    """One self-contained file: no script, style, font or picture from elsewhere, and only its own version is asked for."""
    html = (ROOT / 'web' / 'mobile.html').read_text(encoding='utf-8')
    assert not re.search(r'<(script|img|iframe)[^>]*\ssrc=|@import|url\(|sendBeacon|XMLHttpRequest|WebSocket', html)
    assert re.findall(r'fetch\(([^,)]*)', html) == ["'version.json'"]
    assert all(not h.startswith(('http', '//')) for h in re.findall(r'<link[^>]*href="([^"]*)"', html))


def test_a_rebuild_with_the_same_prices_is_not_called_new_results(live, phone):
    note, button, _ = phone(live, f"let VERSION='{NEW}';" + SITE + "DATE='2026-12-23';await checkVersion(false);return look()")
    assert note.startswith('不是实时价格。下次开盘') and '行情还是同一天的' in note and '旧的' not in note and button == '更新'

def test_slow_old_response_cannot_replace_the_newer_offline_page():
    worker("""stored.set(scope+'index.html',page('first',22));let arrive;network=()=>new Promise(r=>arrive=r);
      const a=open();await tick();later[0]();assert.equal((await a).name,'first');
      network=async()=>page('new',24);assert.equal((await open()).name,'new');
      arrive(page('old',23));await kept[0];
      network=async()=>{throw Error('offline')};
      assert.equal((await open()).name,'new');
      assert.equal(stored.get(scope+'index.html').name,'new');""")


def test_network_cannot_downgrade_a_newer_offline_page():
    worker("""stored.set(scope+'index.html',page('new',24));network=async()=>page('old',23);
      assert.equal((await open()).name,'new');assert.equal(stored.get(scope+'index.html').name,'new');""")


def test_two_downloads_finishing_together_keep_the_newer_page():
    """The older page is still being written when the newer one has been compared: it must not land on top of it."""
    worker("""stored.set(scope+'index.html',page('first',22));let written;const wait=new Promise(r=>written=r);
      caches.open=async()=>({put:async(k,v)=>{if(v.name==='old')await wait;stored.set(k,v)},match:async k=>stored.get(k)});
      network=async()=>page('old',23);const a=open();await tick();await tick();
      network=async()=>page('new',24);const b=open();await tick();await tick();
      written();await Promise.all([a,b]);await Promise.all(kept);assert.equal(stored.get(scope+'index.html').name,'new');""")


def test_a_page_without_a_build_stamp_is_never_saved():
    """The sign-in page of a hotel or train network answers under our address, with status 200."""
    worker("""const strange=()=>Object.assign(page('wifi'),{text:async()=>'<html>Sign in to Wi-Fi</html>'});
      network=async()=>strange();assert.equal((await open()).name,'wifi');assert.equal(stored.size,0);
      stored.set(scope+'index.html',page('new',24));assert.equal((await open()).name,'new');
      assert.equal(stored.get(scope+'index.html').name,'new');""")


def test_the_first_copy_does_not_come_from_the_browser_cache():
    worker("""let asked;network=async(u,o)=>{asked=o;return page('new')};let done;on.install({waitUntil:p=>done=p});await done;
      assert.equal(asked&&asked.cache,'no-store');""")


def test_a_full_or_blocked_cache_does_not_stop_the_page():
    worker("""let fail=true;caches.open=async()=>({put:async(k,v)=>{if(fail)throw Error('QuotaExceededError');stored.set(k,v)},match:async k=>stored.get(k)});
      network=async()=>page('first',22);assert.equal((await open()).name,'first');
      fail=false;network=async()=>page('new',24);assert.equal((await open()).name,'new');
      assert.equal(stored.get(scope+'index.html').name,'new');
      caches.open=async()=>{throw Error('SecurityError')};network=async()=>page('second',25);assert.equal((await open()).name,'second');""")
