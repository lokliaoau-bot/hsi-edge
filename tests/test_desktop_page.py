"""What the reader of the desktop page (web/index.html) sees. The page's own script runs in Node on a small stand-in for the browser."""
import json
from pathlib import Path
import re
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / 'web' / 'index.html').read_text(encoding='utf-8')
# The numbers a browser would enforce, taken from the page itself.
FIELDS = {m['id']: dict(re.findall(r'(\w+)="([^"]*)"', m[0])) for m in re.finditer(r'<input id="(?P<id>\w+)"[^>]*>', HTML)}

BROWSER = """
const assert=require('node:assert/strict');
class El{constructor(a={}){this.children=[];this.own='';this.value='';Object.assign(this,a)}
 get textContent(){return this.own+this.children.map(c=>c.textContent).join(' ')} set textContent(v){this.children=[];this.own=String(v)}
 replaceChildren(){this.children=[];this.own=''} append(...c){this.children.push(...c)} removeAttribute(k){delete this[k]}
 make(){let e=new El();this.append(e);return e} createTHead(){return this.make()} createTBody(){return this.make()} insertRow(){return this.make()} insertCell(){return this.make()}
 getContext(){return new Proxy({},{get:(t,k)=>k in t?t[k]:(...a)=>drawn.push(Object.assign([k,...a],{fill:t.fillStyle})),set:(t,k,v)=>{t[k]=v;return true}})}}
const drawn=[],calls=[],els={},on={};let reply;
global.document={getElementById:id=>els[id]??=new El(FIELDS[id]),createElement:()=>new El()};
global.addEventListener=(name,f)=>on[name]=f;global.devicePixelRatio=1;
const json=(status,data)=>({ok:status<400,status,json:async()=>data});
global.fetch=async(path,opts)=>{calls.push([path,opts?.body&&JSON.parse(opts.body)]);return reply(path)};
"""


def page(check):
    node = shutil.which('node')
    if not node:
        pytest.skip('Node is optional outside CI')
    script = HTML.split('<script>', 1)[1].split('</script>', 1)[0]
    # A scanned stock, ready for the buttons below the scan.
    start = "result={snapshot_id:'a',rank:[]};$('ticker').value='0700.HK';$('horizon').value='20';$('reward').value='3';"
    done = subprocess.run([node, '-e', f'const FIELDS={json.dumps(FIELDS)};{BROWSER}{script}\n;{start}(async()=>{{{check}\n}})()'
                           '.catch(e=>{console.error(e);process.exitCode=1})'], capture_output=True, text=True, timeout=20)
    assert done.returncode == 0, done.stderr


TESTED = "{mode:'demo',exploratory:false,metrics:{trades:1,skipped:0,unresolved:0,pending:4,win_rate:1,mean_r:2.5},trades:[],audit:[]}"


def test_an_empty_cost_is_not_a_cost_of_zero():
    """An emptied box counted as 0 without a word: 0700 showed +2.85R instead of +2.72R."""
    page(f"""reply=()=>json(200,{TESTED});
      await bt();assert.deepEqual([calls[0][1].fee,calls[0][1].slip,calls[0][1].carry],[15,10,5]);assert.match($('btmetrics').textContent,/2\\.50/);
      for(const [id,v,name] of [['fee','','单边费'],['slip','-1','滑点'],['carry','101','年持仓费']]){{
        const old=$(id).value;$(id).value=v;await bt();$(id).value=old;
        assert.equal(calls.length,1);assert(!busy);assert.equal($('btmetrics').textContent,'');
        assert.match($('btstatus').textContent,new RegExp(name+'要填 0 到 1000? 之间的数字'))}}""")


def test_a_result_does_not_stay_under_other_settings():
    """After 20 days and 15 bps were changed to 5 days and 500 bps, the old result stayed as if it belonged to them."""
    page(f"""reply=()=>json(200,{TESTED});
      for(const id of ['horizon','reward','fee','slip','carry','explore']){{
        await bt();assert.match($('btmetrics').textContent,/2\\.50/);$(id).oninput?.();
        assert.equal($('btmetrics').textContent+$('trades').textContent+$('audit').textContent,'');assert.match($('btstatus').textContent,/重新运行/)}}
      let answer;reply=()=>new Promise(r=>answer=r);const running=bt();
      assert(['horizon','reward','fee','slip','carry','explore'].every(id=>$(id).disabled));answer(json(200,{TESTED}));await running;assert(!$('fee').disabled)""")


def test_every_failure_is_said_in_chinese():
    """A stopped server read "Failed to fetch"; a crash "Unexpected token 'I'..."; a refused field was a list in JSON."""
    page("""const broken=async()=>{throw new SyntaxError('Unexpected token I')};
      const cases=[[()=>{throw new TypeError('Failed to fetch')},/连不上电脑上的程序/],[()=>({ok:false,status:500,json:broken}),/HTTP 500/],
        [()=>({ok:true,status:200,json:broken,blob:broken}),/连不上电脑上的程序/],[()=>json(422,{detail:[{loc:['body','fee'],msg:'Input should be'}]}),/HTTP 422/],
        [()=>json(400,{detail:'没有选择股票'}),/没有选择股票/]];
      for(const [answer,say] of cases){reply=answer;
        for(const [act,out] of [[detail,'stockstatus'],[bt,'btstatus'],[()=>exportScan({preventDefault(){}}),'status']]){
          await act();assert.match($(out).textContent,say);assert.doesNotMatch($(out).textContent,/fetch|token|Input|\\[object/);assert(!busy)}}
      $('codes').value='';reply=cases[0][0];await scan();assert.match($('status').textContent,/^扫描失败：连不上/)""")


def test_codes_are_read_the_way_people_type_them():
    page("""reply=()=>json(400,{detail:'-'});
      for(const typed of ['0700、9988','700.hk，09988.HK','0700;9988,',' ０７００　9988 ']){
        calls.length=0;$('codes').value=typed;await scan();assert.deepEqual(calls[0]?.[1].tickers,['0700.HK','9988.HK'],typed+$('status').textContent)}
      for(const typed of ['',' ',',']){calls.length=0;$('codes').value=typed;await scan();assert.equal(calls[0]?.[1].tickers,null)}
      calls.length=0;$('codes').value='0700, 腾讯';await scan();assert.equal(calls.length,0);assert.match($('status').textContent,/腾讯.*不是港股代码/)""")


def test_the_chart_is_drawn_again_at_a_new_width():
    """The old picture was squeezed to the new width; the price scale of a 4-dollar stock read 4.1 twice."""
    page("""const bar=(low,high)=>({date:'2026-12-11',open:low,close:high,low,high,ma20:low});
      Object.assign($('chart'),{clientWidth:1200,clientHeight:320});reply=()=>json(200,{mode:'demo',date:'2026-12-11',bars:[bar(4.05,4.1),bar(4.1,4.21)],signals:[]});
      await detail();const scale=drawn.filter(d=>d[0]==='fillText').slice(0,5).map(d=>d[1]);assert.equal(new Set(scale).size,5,scale.join());
      Object.assign($('chart'),{clientWidth:340,clientHeight:240});drawn.length=0;on.resize?.();
      assert.deepEqual([$('chart').width,$('chart').height],[340,240]);assert(drawn.length>10);
      clearDetails();drawn.length=0;on.resize();assert.equal(drawn.length,0)""")


def test_a_ready_stock_never_stands_without_the_losing_record():
    """AGENTS.md rule 8, and what the phone page corrected on 25 December: the direction of the survivorship bias, dividends."""
    text = re.sub(r'<[^>]+>', '', HTML.split('<script>')[0])
    for said in ('不是买卖建议', '不是 J Law 的规则', '过去是亏钱的', '扣成本后平均每笔亏 0.30R', '做多的成绩会偏好看，做空的会偏难看', '价格已按分红复权'):
        assert said in text, said
    assert '未处理完整公司行动' not in text and 'v0.2' not in text and '数据失败' not in HTML     # a suspended stock is no failure


def test_a_signal_of_the_last_day_is_counted_too():
    """A stock that is READY today showed only zeros above a table with one row."""
    page(f"""reply=()=>json(200,{TESTED});await bt();assert.match($('btmetrics').textContent,/等开盘进场 4/)""")


def test_half_cent_prices_are_shown_as_they_are():
    """HKEX trades 0.50 to 10 dollars in steps of half a cent since August 2026: a close of 4.275 read 4.28 (or 4.27)."""
    page("""result.rank=[{code:'00001',close:4.275}];$('side').value=$('state').value='all';radar();assert.match($('rank').textContent,/ 4\\.275 /);
      reply=()=>json(200,{mode:'demo',date:'2026-12-11',bars:[],signals:[{date:'2026-12-11',anchor:9.995,stop:4.205,target:10.5}]});
      await detail();assert.match($('signals').textContent,/ 9\\.995 4\\.205 10\\.50 /)""")


def test_a_comma_in_a_cost_is_refused_not_dropped():
    """Chromium drops it from a number box: 5,5 became 55 % a year, and 0。5 from a Chinese keyboard 5 bps, without a word."""
    page(f"""reply=()=>json(200,{TESTED});const type=(id,s)=>$(id).value=$(id).type==='number'?s.replace(/[^\\d.eE+-]/g,''):s;
      for(const [id,s] of [['carry','5,5'],['fee','0。5'],['slip','1 0'],['fee','abc']]){{
        const old=$(id).value;type(id,s);await bt();$(id).value=old;assert.equal(calls.length,0,s);assert.match($('btstatus').textContent,/之间的数字，小数点用/)}}
      for(const [s,v] of [['0.5',.5],[' １５ ',15],['0',0],['1000',1000]]){{calls.length=0;type('fee',s);await bt();assert.equal(calls[0]?.[1].fee,v,s)}}""")


def test_a_button_far_down_answers_where_it_is():
    """After a scan in another window the chart and backtest buttons emptied the page, and the only reason stood 600 px above
    the screen. Before any scan they did nothing at all."""
    page("""for(const [act,out] of [[detail,'stockstatus'],[bt,'btstatus']]){
        result={snapshot_id:'a',rank:[]};reply=()=>json(409,{detail:'-'});await act();assert.equal(result,null);
        for(const id of ['status',out])assert.match($(id).textContent,/别的窗口.*重新扫描/,id);
        calls.length=0;await act();assert.equal(calls.length,0);assert.match($(out).textContent,/先.*开始扫描/)}""")


def test_a_half_day_is_not_drawn_as_a_real_day(monkeypatch):
    """Of a half-day Yahoo keeps one price. The chart drew the program's estimate of its range as a candle like any other, and an
    opening price known to be wrong as a real one; the phone page marks both."""
    from fastapi.testclient import TestClient
    import webapp
    scan = webapp.scan_market

    def marked(*a):
        s = scan(*a)
        f = s.features['0700.HK']
        f.loc[f.index[-2:], 'est_bar'] = [True, False]
        f['open_unknown'] = f.index == f.index[-1]
        return s
    monkeypatch.setattr(webapp, 'scan_market', marked)
    c = TestClient(webapp.app)
    token = c.post('/api/scan', json=dict(tickers=['0700.HK'])).json()['snapshot_id']
    bars = c.get('/api/stock/0700.HK', params=dict(snapshot_id=token)).json()['bars']
    assert [[b['est_bar'], b['open_unknown']] for b in bars[-3:]] == [[False, False], [True, False], [False, True]]
    page("""Object.assign($('chart'),{clientWidth:350,clientHeight:320});const day=(more={})=>({date:'2026-12-24',open:104,close:102,low:100,high:105,ma20:102,...more});
      const show=async bars=>{drawn.length=0;reply=()=>json(200,{mode:'live',date:'2026-12-24',bars,signals:[]});await detail();return [drawn.filter(d=>d[0]==='fillRect'),drawn.filter(d=>d[0]==='strokeRect'),drawn.filter(d=>d[0]==='setLineDash').map(d=>d[1].length)]};
      let [body,box,dash]=await show([day(),day({est_bar:true})]);assert.equal(body.length,1);assert.equal(box.length,1);assert.deepEqual(dash,[2,0]);
      assert(Math.abs(box[0][2]-15)<1e-9&&Math.abs(box[0][4]-275)<1e-9);assert.match($('stockstatus').textContent,/虚线框.*半日市，只有收盘价是真的/);
      [body]=await show([day(),day({close:104.5})]);assert.deepEqual(body.map(d=>d.fill),['#f47c7c','#58c8a1']);
      [body,box]=await show([day(),day({open_unknown:true})]);assert(body[0][4]>50);assert.equal(body[1][4],1);assert.equal(box.length,0);assert.doesNotMatch($('stockstatus').textContent,/虚线框/)""")


def test_the_backtest_runs_with_the_settings_on_the_page_and_says_which(monkeypatch):
    from fastapi.testclient import TestClient
    import webapp
    page("""const answer=(m,exploratory)=>{reply=()=>json(200,{mode:'demo',exploratory,metrics:{trades:1,skipped:0,pending:0,win_rate:1,mean_r:1,...m},trades:[],audit:[]})};
      const set=(id,v)=>$(id).value=v;$('fee').oninput();assert.equal($('btstatus').textContent,'');
      set('horizon','5');set('reward','5');set('fee','1');set('slip','2');set('carry','3');$('explore').checked=true;answer({small_sample:true,unresolved:1},true);await bt();
      assert.deepEqual(calls[0][1],{snapshot_id:'a',ticker:'0700.HK',horizon:5,reward:5,fee:1,slip:2,carry:3,exploratory:true});
      assert.match($('btstatus').textContent,/探索性回推.*样本不足30笔.*统计不完整/);
      $('explore').checked=false;answer({small_sample:false,unresolved:0},false);await bt();assert.equal(calls[1][1].exploratory,false);
      assert.equal($('btstatus').textContent,'0700.HK · demo · 名单生效后');$('ticker').onchange();assert.equal($('btstatus').textContent+$('btmetrics').textContent,'');
      const row=(side,state)=>({ticker:'0700.HK',side,state});$('codes').value='';$('side').value=$('state').value='all';
      reply=()=>json(200,{snapshot_id:'b',mode:'demo',date:'-',source:'-',covered:9,requested:12,sectors:[],errors:{a:'',b:'',c:''},rank:[row('LONG','READY'),row('LONG','READY'),row('SHORT','READY'),row('SHORT','WATCH')]});
      await scan();assert.match($('counts').textContent,/成功 9 .*多 2 .*空 1 .*数据质量） 3$/)""")
    asked, simulate = [], webapp.simulate
    monkeypatch.setattr(webapp, 'simulate', lambda f, sig, cfg, *a, **k: asked.append((cfg.reward_r, *a, k)) or simulate(f, sig, cfg, *a, **k))
    c = TestClient(webapp.app)
    token = c.post('/api/scan', json=dict(tickers=['0700.HK'])).json()['snapshot_id']
    for exploratory in (True, False):
        assert c.post('/api/backtest', json=dict(ticker='0700.HK', snapshot_id=token, horizon=5, reward=5, fee=1, slip=2, carry=3, exploratory=exploratory)).status_code == 200
    assert asked == [(5, 5, 1, 2, .03, dict(start=None)), (5, 5, 1, 2, .03, dict(start='2026-12-07'))]
