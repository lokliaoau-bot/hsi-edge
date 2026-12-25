"""Phone app builder: payload shape, HTML injection safety, honest labels."""
import json
import re
import sys

import build_site
from edge import research
from edge.scanner import scan_market as real_scan


def small_scan(mode, refresh=False):
    return real_scan(mode, tickers=['0700.HK', '9988.HK', '1088.HK'], refresh=refresh)


def extract(html):
    raw = re.search(r'<script id="hsi-data" type="application/json">(.*?)</script>', html, re.S).group(1)
    return json.loads(raw)            # exactly what JSON.parse sees: no un-escaping first


def test_demo_build_payload_and_html(monkeypatch, tmp_path):
    monkeypatch.setattr(build_site, 'scan_market', small_scan)
    monkeypatch.setattr(build_site, 'OUT', tmp_path)
    payload = build_site.build('demo', False, reps=1)
    assert payload['meta']['mode'] == 'demo' and payload['quality']['covered'] == 3
    assert payload['meta']['strategy']['version'] == build_site.STRATEGY_VERSION
    assert payload['meta']['journal'] is None                            # demo never reads or writes the journal
    assert {r['code'] for r in payload['rank']} == {'00700', '09988', '01088'}
    assert all(r['name'] for r in payload['rank'])                       # HKEX names attached
    assert set(payload['research']) == {f'h{h}_r{r}' for h in (5, 10, 20) for r in (3, 5)}
    st = payload['stocks']['0700.HK']
    assert len(st['bars']['d']) == build_site.BARS and set(st['bt']) == set(payload['research'])
    out = build_site.write_site(payload)
    html = out.read_text(encoding='utf-8')
    assert '__HSI_DATA__' not in html and '__BUILD_STAMP__' not in html
    assert extract(html)['meta']['data_date'] == payload['meta']['data_date']
    for f in ('manifest.webmanifest', 'sw.js', 'icon-192.png', 'icon-512.png', 'apple-touch-icon.png'):
        assert (tmp_path / f).exists()


def test_the_page_lists_the_trades_of_the_statistics_and_no_order_is_replayed_twice(monkeypatch):
    replayed = []

    def simulate(f, sig, cfg, horizon, **costs):
        replayed.append((id(f), cfg, horizon, *costs.values()))
        return real(f, sig, cfg, horizon, **costs)
    real = build_site.simulate
    monkeypatch.setattr(build_site, 'scan_market', small_scan)
    monkeypatch.setattr(build_site, 'simulate', simulate)
    monkeypatch.setattr(research, 'simulate', simulate)
    payload = build_site.build('demo', False, reps=0)
    assert len(replayed) == len(set(replayed)) == 3 * 6 * 2                   # stocks, settings, with and without costs
    for key, res in payload['research'].items():
        assert sum(s['bt'][key]['metrics']['trades'] == len(s['bt'][key]['trades']) for s in payload['stocks'].values()) == 3
        assert sum(len(s['bt'][key]['trades']) for s in payload['stocks'].values()) == res['all']['n'] > 0


def test_script_breakout_is_escaped(monkeypatch, tmp_path):
    monkeypatch.setattr(build_site, 'OUT', tmp_path)
    payload = {'meta': {'built_utc': 'x', 'note': '</script><script>alert(1)</script><!--'}}
    html = build_site.write_site(payload).read_text(encoding='utf-8')
    body = html.split('<script id="hsi-data" type="application/json">', 1)[1].split('</script>', 1)[0]
    assert '</script' not in body and '<!--' not in body
    assert extract(html)['meta']['note'].startswith('</script>')


def test_json_has_no_nan():
    assert build_site.clean_json({'a': float('nan'), 'b': [float('inf'), 1.23456789]}) == {'a': None, 'b': [None, 1.2346]}


def test_live_build_writes_journal_input(tmp_path):
    payload = {'meta': {'data_date': '2026-12-11', 'built_utc': 't', 'mode': 'live', 'code': 'abc',
                        'strategy': {'version': build_site.STRATEGY_VERSION}},
               'quality': {'requested': 95, 'covered': 92},
               'rank': [{'ticker': '0700.HK', 'state': 'READY', 'gates': []}, {'ticker': '0005.HK', 'state': 'NO_SETUP', 'gates': []}]}
    out = build_site.write_journal_input(payload, tmp_path / 'build' / 'journal_input.json')
    inp = json.loads(out.read_text(encoding='utf-8'))
    assert inp['data_date'] == '2026-12-11' and [c['ticker'] for c in inp['candidates']] == ['0700.HK']


def test_blocked_release_writes_no_journal_input(monkeypatch, tmp_path):
    """Stale data stops the deploy (Codex P0-1) and must not reach the append-only journal either."""
    payload = {'meta': {'data_date': '2026-12-11', 'built_utc': 't', 'mode': 'live', 'code': 'abc',
                        'strategy': {'version': build_site.STRATEGY_VERSION}},
               'quality': {'requested': 95, 'covered': 1, 'stale': [f'S{i}' for i in range(94)], 'errors': {}},
               'rank': [{'ticker': '0700.HK', 'state': 'READY', 'gates': []}]}
    monkeypatch.setattr(build_site, 'build', lambda *a, **k: payload)
    monkeypatch.setattr(build_site, 'OUT', tmp_path / 'site')
    monkeypatch.setattr(build_site, 'JOURNAL_INPUT', tmp_path / 'build' / 'journal_input.json')
    monkeypatch.setattr(sys, 'argv', ['build_site.py', '--mode', 'live'])
    assert build_site.main() == 1
    assert not (tmp_path / 'site').exists() and not (tmp_path / 'build').exists()


def test_template_wording_is_honest():
    html = build_site.TEMPLATE.read_text(encoding='utf-8')
    assert '可进场' not in html                      # baseline B3 is not an entry signal
    assert '技术条件满足' in html and 'B3' in html


def test_a_fault_in_the_program_is_one_plain_line_and_a_traceback(monkeypatch, capsys, tmp_path):
    """GitHub's run page showed only "exit code 1" for anything but missing prices."""
    monkeypatch.setattr(build_site, 'build', lambda *a: {}['quality'])
    monkeypatch.setattr(build_site, 'OUT', tmp_path / 'site')
    monkeypatch.setattr('sys.argv', ['build_site.py', '--mode', 'live'])
    monkeypatch.setenv('GITHUB_ACTIONS', 'true')
    assert build_site.main() == 1 and not (tmp_path / 'site').exists()
    out, err = capsys.readouterr()
    assert out.count("程序出错，请把这次运行的网址交给 AI 修：KeyError：'quality'") == 2 and '::error title=' in out
    assert 'Traceback' in err and 'test_site.py' in err
