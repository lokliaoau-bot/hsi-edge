"""Rules for real phones that a desktop browser does not show: the notch, fingers, dark text fields."""
import re

from test_mobile_freshness import ROOT
from test_phone_page import demo, live, phone  # noqa: F401  (fixtures)

CSS = (ROOT / 'web' / 'mobile.html').read_text(encoding='utf-8').split('<style>')[1].split('</style>')[0]


def rule(selector):
    """All declarations of the rules for exactly this selector."""
    return ';'.join(body for names, body in re.findall(r'([^{}]+)\{([^{}]*)\}', CSS) if selector in [n.strip() for n in names.split(',')])


def test_nothing_hides_under_the_notch_in_landscape():
    """The page asks for the whole screen (viewport-fit=cover), so header, text and tabs must leave the notch free on both sides."""
    assert 'viewport-fit=cover' in (ROOT / 'web' / 'mobile.html').read_text(encoding='utf-8')
    for part in ('header', 'main', 'nav.tabs'):
        assert 'env(safe-area-inset-left)' in rule(part) and 'env(safe-area-inset-right)' in rule(part), part


def test_small_words_to_tap_have_room_for_a_finger():
    """The explanation of "t" was 5 px wide."""
    for word in ('.term', 'p a', '.past a'):
        assert 'position:relative' in rule(word) and re.search(r'position:absolute;inset:-9px -8px', rule(word + ':after')), word


def test_hint_in_an_empty_field_is_readable():
    """The browser's own grey has a contrast of 3.9 on this background; 4.5 is the usual minimum."""
    def light(hex_):
        rgb = [int(hex_[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        return sum(w * (v / 12.92 if v <= .03928 else ((v + .055) / 1.055) ** 2.4) for w, v in zip((.2126, .7152, .0722), rgb))
    color = dict(re.findall(r'--(\w+):(#\w{6})', CSS))
    assert 'color:var(--muted)' in rule('input::placeholder')
    assert (light(color['muted']) + .05) / (light(color['bg']) + .05) > 4.5


def test_stocks_left_out_are_not_all_called_missing_prices(live, phone):
    live['quality'].update(errors={'3750.HK': '历史不足（44 根日线，至少需要 65 根）', '0762.HK': '2026-12-23 成交量为 0（疑似停牌）'},
                           error_names={'3750.HK': '宁德时代', '0762.HK': '中国联通'})
    assert '2 只股票这次没法检查（缺行情、停牌、上市太短，或半日市没有成交数据）：宁德时代、中国联通。' in phone(live, "return seen('headline')")


def test_axis_number_is_not_printed_under_the_price_tag(demo, phone):
    """0006 at 138.70: the tag covered half of the "140" on the axis."""
    got = phone(demo, """const out=[];for(const t of Object.keys(D.stocks))for(const last of[0,.004,.01,-.007]){
        const st=JSON.parse(JSON.stringify(D.stocks[t])),k=st.bars.c.length-1;st.bars.c[k]*=1+last;st.bars.h[k]=Math.max(st.bars.h[k],st.bars.c[k]);st.bars.l[k]=Math.min(st.bars.l[k],st.bars.c[k]);
        const text=[];$('chart').getContext=()=>new Proxy({},{get:(o,k)=>k in o?o[k]:k==='fillText'?(s,x,y)=>text.push([s,x,y]):()=>({width:10}),set:(o,k,v)=>(o[k]=v,true)});
        drawChart(st);out.push(text.filter(a=>a[1]===340-50+5).map(a=>a[2]))}
        return out""")
    assert len(got) == 12 and all(len(ys) >= 3 for ys in got)
    for ys in got:                                       # the tag is drawn last
        assert min(abs(y - ys[-1]) for y in ys[:-1]) >= 14


def test_price_line_labels_never_cover_each_other(demo, phone):
    """After a big move, entry, stop and target are a few pixels apart; the third label was printed over the second."""
    got = phone(demo, """const out=[],st=D.stocks['0700.HK'],c=st.bars.c[st.bars.c.length-1];
        for(const lift of[1,1.3,1.8,2.5,4])for(const side of[1,-1])for(const stop of[.015,.03,.06]){
          const s=JSON.parse(JSON.stringify(st));for(const k of['o','h','l','c','ma10','ma20','ma50'])s.bars[k]=s.bars[k].map((v,i)=>i<90?v/lift:v);
          const text=[];$('chart').getContext=()=>new Proxy({},{get:(o,k)=>k in o?o[k]:k==='fillText'?(s,x,y)=>text.push([s,x,y]):()=>({width:10}),set:(o,k,v)=>(o[k]=v,true)});
          drawChart(s,[['目标',c*(1+3*side*stop)],['进场价',c],['止损',c*(1-side*stop)]]);out.push(text.filter(a=>/目标|进场价|止损/.test(a[0])).map(a=>a[2]))}
        return out""")
    assert len(got) == 30
    for ys in got:
        assert len(ys) == 3 and min(b - a for a, b in zip(ys, ys[1:])) >= 14, ys
