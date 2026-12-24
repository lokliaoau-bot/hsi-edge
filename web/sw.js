// Network-first for the app's own document, with an explicitly dated offline copy.
// Scope the cache to this app; do not delete other applications' caches on GitHub Pages.
const CACHE = 'hsi-edge-page-v2:' + self.registration.scope;
const ROOT = new URL(self.registration.scope);
const PAGE = new URL('index.html', ROOT).href;
const PATIENCE = 6000;   // ms on a bad connection before the saved page is shown; the page says by itself how old it is
function isAppPage(request){
  const u = new URL(request.url);
  return request.method==='GET' && request.mode==='navigate' &&
    u.origin===ROOT.origin && (u.pathname===ROOT.pathname || u.pathname===new URL(PAGE).pathname);
}
// build_site.py embeds the snapshot's own build-stamp. HTTP headers or
// request order cannot tell which of two responses is newer during deployment.
async function buildStamp(response){
  try {
    const head=(await response.clone().text()).slice(0,4096);
    const stamp=/<meta name="build-stamp" content="([^"]+)">/.exec(head);
    return stamp ? Date.parse(stamp[1]) : NaN;
  } catch { return NaN; }
}
// Serialize the compare-and-write, not the downloads. An older response
// still arriving after the six-second timeout must never undo a newer copy.
let writes=Promise.resolve();
async function save(response){
  if(!response.ok || !(response.headers.get('content-type')||'').includes('text/html') ||
     new URL(response.url).origin!==ROOT.origin ||
     ![ROOT.pathname,new URL(PAGE).pathname].includes(new URL(response.url).pathname)) return response;
  const incoming=await buildStamp(response);
  const task=writes.then(async()=>{
    const cache=await caches.open(CACHE), previous=await cache.match(PAGE);
    const prior=previous ? await buildStamp(previous) : NaN;
    if(Number.isFinite(prior) && (!Number.isFinite(incoming) || incoming<prior)) return previous;
    if(Number.isFinite(incoming)) await cache.put(PAGE,response.clone());
    return response;
  });
  // A cache access failure must not break online navigation or poison the
  // serialization queue for the next successful response.
  writes=task.catch(()=>undefined);
  return task.catch(()=>response);
}
async function saved(){ try { const cache=await caches.open(CACHE); return await cache.match(PAGE); } catch {} }
async function load(request){ return save(await fetch(request,{cache:'no-store'})); }
// The first visit happens before this worker exists: save that page too, or the app opened once shows nothing offline.
async function saveFirstVisit(){ if(!await saved()) try { await save(await fetch(ROOT.href,{cache:'no-store'})); } catch {} }
async function answer(e){
  const network=load(e.request).catch(()=>undefined);
  const slow=new Promise(done=>self.setTimeout?.(done,PATIENCE,'slow'));
  let response=await Promise.race([network,slow]);
  if(response==='slow'){
    const copy=await saved();
    if(copy){ e.waitUntil(network); return copy; }   // the download goes on and is kept for the next opening
    response=await network;
  }
  // On non-success, retain the last app document rather than replace it with an error page.
  if(response && response.ok) return response;
  return await saved() || response || new Response('暂无可用离线快照，请联网刷新。',{status:503,headers:{'Content-Type':'text/plain; charset=utf-8'}});
}
self.addEventListener('install', e => { e.waitUntil(saveFirstVisit().then(()=>self.skipWaiting())); });
self.addEventListener('activate', e => { e.waitUntil(self.clients.claim()); });
self.addEventListener('fetch', e => { if (isAppPage(e.request)) e.respondWith(answer(e)); }); // never HTML for scripts, icons or other sites
