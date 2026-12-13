// Network-first for the app's own document, with an explicitly dated offline copy.
// Scope the cache to this app; do not delete other applications' caches on GitHub Pages.
const CACHE = 'hsi-edge-page-v2:' + self.registration.scope;
const ROOT = new URL(self.registration.scope);
const PAGE = new URL('index.html', ROOT).href;
function isAppPage(request){
  const u = new URL(request.url);
  return request.method==='GET' && request.mode==='navigate' &&
    u.origin===ROOT.origin && (u.pathname===ROOT.pathname || u.pathname===new URL(PAGE).pathname);
}
self.addEventListener('install', e => { e.waitUntil(self.skipWaiting()); });
self.addEventListener('activate', e => { e.waitUntil(self.clients.claim()); });
self.addEventListener('fetch', e => {
  if (!isAppPage(e.request)) return; // never return HTML for scripts, icons or other sites
  e.respondWith((async()=>{
    let response;
    try {
      response = await fetch(e.request, {cache:'no-store'});
      if(response.ok && (response.headers.get('content-type')||'').includes('text/html') &&
         new URL(response.url).origin===ROOT.origin &&
         [ROOT.pathname,new URL(PAGE).pathname].includes(new URL(response.url).pathname)){
        try { const cache=await caches.open(CACHE); await cache.put(PAGE,response.clone()); } catch {}
        return response;
      }
      // On non-success, retain the last app document rather than replace it with an error page.
      if(response.ok) return response;
    } catch {}
    try {const cache=await caches.open(CACHE); const cached=await cache.match(PAGE); if(cached)return cached;} catch {}
    return response || new Response('暂无可用离线快照，请联网刷新。',{status:503,headers:{'Content-Type':'text/plain; charset=utf-8'}});
  })());
});
