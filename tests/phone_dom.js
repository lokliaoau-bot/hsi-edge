// The smallest DOM that web/mobile.html needs. Runs the whole page script on a built page, then the steps file,
// and prints what the steps return as JSON. Usage: node phone_dom.js <index.html> <steps.js> <now, ISO>
'use strict';
const fs = require('fs'), vm = require('vm');
const [html, steps] = process.argv.slice(2, 4).map(f => fs.readFileSync(f, 'utf8')), now = process.argv[4];
const ids = {};

class Node {}
class Text extends Node { constructor(t) { super(); this.textContent = t; } }
class El extends Node {
  constructor(tag) {
    super();
    Object.assign(this, { tag, kids: [], attrs: {}, style: {}, dataset: {}, on: {}, className: '', value: '', clientWidth: 340, clientHeight: 320 });
    const names = () => this.className.split(' ').filter(Boolean);
    this.classList = {
      contains: c => names().includes(c),
      toggle: (c, on) => { this.className = [...names().filter(x => x !== c), ...(on ? [c] : [])].join(' '); },
    };
  }
  append(...k) { for (const x of k.map(x => x instanceof Node ? x : new Text(String(x)))) { x.up = this; this.kids.push(x); } }
  replaceChildren(...k) { this.kids = []; this.append(...k); }
  setAttribute(k, v) {
    this.attrs[k] = v;
    if (k === 'value') this.value = String(v);
    if (k.startsWith('data-')) this.dataset[k.slice(5)] = v;
  }
  addEventListener(k, f) { (this.on[k] ||= []).push(f); }
  // Handlers of this element only; `body` also gets those of the document, with the element in `target`.
  fire(k, more = {}) { for (const f of this.on[k] || []) f({ target: this, preventDefault() {}, ...more }); }
  getBoundingClientRect() { return { left: 0, top: 0, bottom: 0, width: 340, height: 20 }; }
  get textContent() { return this.kids.map(k => k.textContent).join(''); }
  set textContent(v) { this.kids = v === '' ? [] : [new Text(String(v))]; }
  // What a person sees: hidden parts left out, blocks separated so that words of two blocks never join up.
  get seen() {
    if (this.style.display === 'none') return '';
    return this.kids.map(k => k instanceof El ? k.seen : k.textContent).join('') + (/^(span|b|a|i|option)$/.test(this.tag) ? '' : '\n');
  }
  closest(q) { for (let e = this; e; e = e.up) if (e.classList.contains(q.slice(1))) return e; return null; }   // only ".name"
  all(test) { return this.kids.filter(k => k instanceof El).flatMap(k => [...(test(k) ? [k] : []), ...k.all(test)]); }
  getContext() {   // every number sent to the canvas must be a real position
    return new Proxy({}, {
      get: (t, k) => k in t ? t[k] : (...a) => {
        if (a.some(v => typeof v === 'number' && !Number.isFinite(v))) throw new Error(`canvas.${String(k)}(${a})`);
        return k === 'measureText' ? { width: 10 } : undefined;
      },
      set: (t, k, v) => { t[k] = v; return true; },
    });
  }
}

// The fixed part of the page. It is well-formed, so a stack of open tags is enough.
const body = new El('body'), open = [body], mark = '<script id="hsi-data" type="application/json">', cut = html.indexOf(mark);
for (const [, close, tag, attrs, text] of html.slice(html.indexOf('<body>') + 6, cut).matchAll(/<(\/?)(\w+)([^>]*)>|([^<]+)/g)) {
  if (text) { if (text.trim()) open[0].append(text.trim()); continue; }
  if (close) { if (open.shift().tag !== tag) throw new Error(`</${tag}> closes another tag`); continue; }
  const el = new El(tag);
  for (const [, k, v] of attrs.matchAll(/([\w-]+)(?:="([^"]*)")?/g)) {
    el.setAttribute(k, v);
    if (k === 'class') el.className = v;
    if (k === 'id') { if (ids[v]) throw new Error(`id ${v} is used twice`); ids[v] = Object.assign(el, { id: v }); }
  }
  open[0].append(el);
  if (tag !== 'input' && !attrs.endsWith('/')) open.unshift(el);
}
if (open.length !== 1) throw new Error(`<${open[0].tag}> is never closed`);
ids['hsi-data'] = new Text(html.slice(cut + mark.length, html.indexOf('</script>', cut)));
Map.prototype.getItem = function (k) { return this.has(k) ? this.get(k) : null; };
Map.prototype.setItem = Map.prototype.set;
const page = {
  Node, console, navigator: { onLine: true }, location: { hash: '', protocol: 'file:', reload() {} },
  localStorage: { getItem: k => process.env[{ 'hsi-close': 'HSI_CLOSE', 'hsi-open': 'HSI_OPEN' }[k] || 'HSI_UI'] ?? null, setItem() {} }, sessionStorage: new Map(), innerWidth: 375, innerHeight: 812, devicePixelRatio: 2,
  setInterval() {}, scrollTo() {}, addEventListener() {},
  document: {
    getElementById: id => ids[id] || null, createElement: tag => new El(tag), createTextNode: t => new Text(t),
    addEventListener: (k, f) => body.addEventListener(k, f), querySelector: tag => body.all(e => e.tag === tag)[0],
    querySelectorAll: q => q === '#tabs a' ? ids.tabs.all(e => e.tag === 'a') : body.all(e => e.classList.contains('view')),
  },
};
page.document.body = body;
vm.createContext(page);
const run = code => vm.runInContext(code, page);
run(`Date.now=()=>Date.parse(${JSON.stringify(now)})`);
run(html.slice(html.lastIndexOf('<script>') + 8, html.lastIndexOf('</script>')));
// Helpers for the steps: open a page of the app, move the clock, read an element.
run(`const go=hash=>{location.hash=hash;route()},at=t=>{Date.now=()=>Date.parse(t);updateFreshness()},seen=id=>$(id).seen,
 withClass=(id,c)=>$(id).all(e=>e.classList.contains(c))`);
run(`(async()=>{${steps}\n})()`).then(out => console.log(JSON.stringify(out)), e => { console.error(e); process.exitCode = 1; });
