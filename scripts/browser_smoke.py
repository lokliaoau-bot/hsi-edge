"""Offline Chromium smoke: actual DOM, in-process API bridge; not network E2E.
Optional playwright + installed Chromium required. Run from project root.
"""
import os,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
from webapp import app
from playwright.sync_api import sync_playwright
client=TestClient(app)
with sync_playwright() as p:
    browser=p.chromium.launch(executable_path=os.environ.get('CHROMIUM_PATH','/usr/bin/chromium'),headless=True)
    page=browser.new_page(viewport={'width':1440,'height':1000}); errors=[]
    page.on('pageerror',lambda e:errors.append(str(e)))
    def bridge(path,body):
        r=client.request('GET' if body is None else 'POST',path,content=body,headers={'content-type':'application/json'})
        return {'ok':r.is_success,'data':r.json()}
    page.expose_function('localTestBridge',bridge)
    html=client.get('/').text.replace("'use strict';", "'use strict'; window.fetch=async (path,opts)=>{let r=await window.localTestBridge(path,opts?.body??null);return {ok:r.ok,json:async()=>r.data}};")
    page.set_content(html); page.locator('#codes').fill('0700,9988'); page.locator('#scan').click()
    page.wait_for_function("document.querySelector('#status').textContent.includes('2/2')")
    page.locator('#view').click();page.wait_for_function("document.querySelector('#stockstatus').textContent.includes('MA20')")
    page.locator('#explore').check();page.locator('#backtest').click();page.wait_for_function("document.querySelector('#btstatus').textContent.includes('探索性回推')")
    assert not errors,errors
    print('Browser DOM + in-process API bridge: PASS'); browser.close()
