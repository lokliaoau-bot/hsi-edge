"""Build the phone app: one self-contained HTML file with today's scan embedded.

    python build_site.py --mode live --refresh      # real Yahoo data (GitHub Actions does this)
    python build_site.py --mode demo                # synthetic, offline

Output in site/: index.html (works from a URL, or double-clicked from a cloud drive),
manifest.webmanifest, sw.js and icons, so the page can be added to the phone home screen.
Read-only research display: no orders, no broker connection.
A live build also writes build/journal_input.json for the forward journal (edge/journal.py); if the
`journal` branch is checked out at ./journal, its summary is shown in the app.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import traceback
import unicodedata
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

from edge.backtest import entry_range, metrics, simulate
from edge.calendar import calendar, cancelled, half_days, journal_window, sessions, snapshot_window
from edge.data import BASIS, ROOT, StaleDataError, next_review, universe, universe_warning
from edge.research import CAVEATS, COSTS, pooled, verdict
from edge import h07, journal, x01
from edge.scanner import scan_market
from edge.strategy import STRATEGY_ID, STRATEGY_NAME_ZH, STRATEGY_VERSION, Config, if_opened, signals

APP_VERSION = '0.4'
BARS = 120
HORIZONS = (5, 10, 20)
REWARDS = (3.0, 5.0)
PLAN_DAYS, PLAN_REWARD = 20, 3.0               # the exits shown with a signal; same setting as the headline track record
NO_ENTRY = ('MISSING_ENTRY_BAR', 'INVALID_ENTRY_BAR', 'ESTIMATED_ENTRY_BAR', 'UNKNOWN_ENTRY_OPEN')  # the entry day has no price to trust
RECENT = 5                                     # sessions: how long a finished signal stays on the first page
CLOSES = 40                                    # sessions: how far the page can count how long it has not been updated
# HKEX names are in Traditional Chinese; the app and its search are in Simplified. Characters of the 95 names only.
SIMPLIFIED = str.maketrans('亞倉創動匯國團壽奧娛學實寧師撈攜時東業極樂橋氣潤濟濰爾瑪產發礦網義聯華萬藥製訊設豐車農達遞鉬銀鋁鋪鐵長陽際險電領騰體鴻黃龍',
                           '亚仓创动汇国团寿奥娱学实宁师捞携时东业极乐桥气润济潍尔玛产发矿网义联华万药制讯设丰车农达递钼银铝铺铁长阳际险电领腾体鸿黄龙')
OUT = ROOT / 'site'
# Live release gate: at most this many stocks may lack the latest bar. In the 1,710 cached sessions
# (2020-01-02..2026-12-11) Yahoo never supplied a bar for 1 stock on 120 days and for 2 stocks on 3 days,
# and never for more; those gaps are still missing months later, so a retry does not fill them.
# More than this means the source has not updated yet: fail and keep yesterday's site.
MAX_STALE = 2
# Yahoo can also answer with placeholders: on 2024-01-15 it gave 52 stocks no volume. One or two such stocks are
# suspensions; this many at once is a source that is not ready, and the page would show estimates or "suspended".
MAX_NO_VOLUME = 10
# A half-day bar never has volume, so only an unchanged close shows no trade. Quiet stocks do that too: allow a third.
MAX_NO_VOLUME_HALF_DAY = 30
TEMPLATE = ROOT / 'web' / 'mobile.html'
JOURNAL_DIR = ROOT / 'journal'                 # `journal` branch checkout (deploy workflow); optional
JOURNAL_INPUT = ROOT / 'build' / 'journal_input.json'
RESULTS = ROOT / 'research' / 'results'       # pre-registered real-data runs, copied verbatim from research-ledger
LEDGER_URL = 'https://github.com/lokliaoau-bot/hsi-edge/tree/research-ledger'
SHARP = ('mean', 'mean_r', 'win_rate')         # shown times 1,000 or 100 without decimals: 4 decimals would round them twice
GATES_ZH = {
    'retrace': '回调幅度不够（离突破后的高/低点不到 0.5 个 ATR）',
    'quiet': '回调时没有缩量（近 3 日均量超过突破日的 70%）',
    'ma_near': '离 10/20 日均线太远',
    'anchor_near': '离突破位太远',
    'structure': '回调时收盘穿回突破位太多',
    'trend': '20 日均线方向或 20/50 日均线排列不对',
    'rs20': '20 日相对恒指的强弱方向不对',
    'trigger': '当天没有出现确认 K 线（阳线且收高 / 阴线且收低）',
    'liquid_calendar': '成交额不足 2000 万港元或近 61 日行情不完整',
    'stop_range': '止损距离不在 1.5%–6% 之间',
    'score': '总分不足 70',
    'waiting_pullback': '刚突破，按规则先等 3 天回调',
    'no active setup': '近期没有放量突破/跌破',
}


def num(v, nd=4):
    """JSON-safe rounded float (NaN/inf -> None)."""
    if v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return round(x, nd) if math.isfinite(x) else None


def day(v):
    return None if v is None or pd.isna(v) else str(pd.Timestamp(v).date())


def next_closes(date, n=CLOSES) -> list[str]:
    """UTC closing times of the n sessions after `date`: the page counts how many it has missed."""
    cal = calendar()
    return [cal.session_close(d).strftime('%Y-%m-%dT%H:%MZ') for d in cal.sessions_window(cal.next_session(pd.Timestamp(date)), n)]


def git_sha() -> str:
    try:
        return subprocess.run(['git', 'rev-parse', '--short', 'HEAD'], cwd=ROOT, capture_output=True, text=True, timeout=10).stdout.strip() or 'unknown'
    except Exception:
        return 'unknown'


def open_range(close, stop, side) -> list[float]:
    """entry_range() in the exchange's price steps, rounded inwards so that both numbers on the phone are opens the rule accepts.
    Whole cents are enough above 10 dollars. Below, HKEX's step is half a cent since 3 August 2026, and 0.1 cent up to 0.25."""
    steps = lambda price: 1000 if price <= .25 else 200 if price <= 10 else 100                   # per dollar
    low, high = entry_range(close, stop, 1 if side == 'LONG' else -1, slippage_bps=COSTS['slippage_bps'])
    return [math.ceil(round(low * steps(low), 6)) / steps(low), math.floor(round(high * steps(high), 6)) / steps(high)]


def only_the_open(f: pd.DataFrame, r) -> dict | None:
    """What the rule would say of a waiting stock if its unknown opening price was on the right side of the close.
    None: the open is known, or it decides nothing, because the close was not beyond the one of the day before."""
    last, up = f.iloc[-1], 1 if r.side == 'LONG' else -1
    if r.state != 'WATCH' or not (last.get('open_unknown', False) or last.get('est_bar', False)):
        return None
    if 'trigger' not in str(r.failed_gates).split('; ') or not up * (last.close - f.close.iloc[-2]) > 0:
        return None
    then = if_opened(f, r.side)
    if then is None:
        return None
    gates = [g for g in then.failed_gates.split('; ') if g]
    return dict(gates=gates, open_range=None if gates else open_range(then.close, then.stop, r.side))


def kept_signals(scan, announced: list[dict]) -> dict:
    """{ticker: (signals, restored days)}: signals() with the READY days that lost their opening price after the page had shown them.

    Yahoo has the open of a half-day that evening only. From the next morning on the rule cannot see that the day closed
    beyond it, and a signal would vanish before the session it is meant for. The journal has what the program found with
    the real open. While HKEX's report still gives the rest of the day (the newest day), the close must be the same and
    the program must find every other condition met. Later Yahoo's one price is all there is, from before the closing
    auction: then close, stop and target are those of that evening, which the reader was given, unless the price is far off.
    For the cards of the page; the statistics never use it."""
    out = {}
    for r in announced:
        t, date, side = r['ticker'], pd.Timestamp(r['data_date']), r['side']
        f, told = scan.features.get(t, scan.left_out.get(t)), {k: num(r[k]) for k in ('close', 'stop', 'target', 'stop_pct', 'score')}
        if f is None or date not in f.index or None in told.values():
            continue
        bar = f.loc[date]
        sig, days = out.get(t) or (scan.signals[t] if t in scan.signals else signals(f), [])
        at = sig.index[sig.date.eq(date) & sig.side.eq(side) & sig.state.eq('WATCH')]
        if not len(at) or not (bar.est_bar or bar.get('open_unknown', False)):
            continue
        quoted = bar.get('close_raw', bar.close)
        if abs(told['close'] / quoted - 1) > (.02 if bar.est_bar else 1e-4):
            continue
        if bar.est_bar:
            then = sig.loc[at[0]].copy()
            then['state'], then['failed_gates'], then['score'], then['stop_pct'] = 'READY', '', int(told['score']), told['stop_pct']
            for k in ('close', 'stop', 'target'):
                then[k] = told[k] * bar.close / quoted             # a dividend since then lowers all earlier prices
        else:
            then = if_opened(f.loc[:date], side)
        if then is not None and then.state == 'READY':
            sig = sig.copy()
            sig.loc[at[0]] = then
            out[t] = sig, [*days, (day(date), side)]
    return out


def mark_kept(rows: list[dict], days) -> list[dict]:
    return [dict(x, kept=True) if (x['signal_date'], x['side']) in days else x for x in rows]


def exit_reason(f: pd.DataFrame, r) -> str:
    """STOP_GAP says that the stop was jumped at the opening. A day with only a close has no opening to say that of."""
    return 'STOP_CLOSE' if r.reason == 'STOP_GAP' and 'est_bar' in f and f.est_bar[r.exit_date] else r.reason


def dividend_since(f: pd.DataFrame, date) -> dict:
    """{'paid': share of the price} when the stock went ex-dividend after `date`, the day of the signal; {} otherwise.

    Yahoo then takes the dividend off every earlier price, so the stop and target of a position (and its entry, unless
    that was the ex-date) read lower than on the page with the signal. The rule's stop moves with them; a stop order
    at a broker usually does not."""
    if 'close_raw' not in f:
        return {}
    kept = f.close / f.close_raw
    paid = float(1 - kept[date] / kept.iloc[-1])
    return dict(paid=num(paid)) if paid > .0005 else {}     # less is the rounding of a price to four decimals


def follow_up(f: pd.DataFrame, tr: pd.DataFrame, told=None, today=None) -> list[dict]:
    """What the rule did with earlier signals: still held, finished within RECENT sessions, or not filled today.

    Read from the same simulate() result as the track record, so "when to sell" on the phone cannot differ
    from the statistics. Prices are quotes (slippage removed); a finished trade's result includes costs.
    close_only: days of an open position of which only the close is known. Yahoo drops the range of a half-day
    overnight, so a stop that was touched, and that the page announced that evening, is no longer seen.
    told: the last session before today that had a page. What ended or was skipped after it has not been said yet.
    unsaid: the page has to announce this exit: every one of today, and an earlier one that no page has told although one
    showed the signal. unseen: by the record no page showed the signal. The record can miss a page, so today's exit is
    announced all the same, with a word for those who never bought. today: the date of the page, when `f` ends before it."""
    slip, last = COSTS['slippage_bps'] / 10000, f.index[-1]
    unsaid = f.index[f.index > pd.Timestamp(told)][-PLAN_DAYS:] if told else f.index[-1:]
    recent = min([f.index[-RECENT:][0], *unsaid[:1]])
    quote = lambda price, side: num(price / (1 + side * slip), 3)
    sign = lambda side: 1 if side == 'LONG' else -1
    ends = lambda date, signal: dict(exit_date=day(date), **(dict(unsaid=bool(date > pd.Timestamp(told) and (date == (today or last) or signal <= pd.Timestamp(told))), **(dict(unseen=True) if signal > pd.Timestamp(told) else {})) if told else {}))
    rows = [dict(status='CLOSED', side=r.side, signal_date=day(r.signal_date), entry_date=day(r.entry_date),
                 entry=quote(r.entry, sign(r.side)), **ends(r.exit_date, r.signal_date), exit=quote(r.exit, -sign(r.side)),
                 reason=exit_reason(f, r), ret=num(r.net_return), **dividend_since(f, r.signal_date))
            for r in tr.itertuples() if r.exit_date >= recent]
    held = tr.attrs['open']
    if held:
        side, entry = sign(held['side']), quote(held['entry'], sign(held['side']))
        close_only = [day(d) for d in f.index[f.index >= held['entry_date']] if 'est_bar' in f and f.est_bar[d]]
        rows.append(dict(status='HELD', side=held['side'], signal_date=day(held['signal_date']), entry_date=day(held['entry_date']),
                         entry=entry, stop=num(held['stop'], 3), target=num(held['target'], 3), sessions=held['sessions'],
                         ret=num(side * (f.close.iloc[-1] / entry - 1)), **dividend_since(f, held['signal_date']),
                         **(dict(close_only=close_only) if close_only else {})))
    lost = tr.attrs['unsettled']
    if lost:                                    # its end is unknown: say so, as long as the rule could still have held it
        ended = lost['reason'] == 'UNKNOWN_EXIT_OPEN'
        if lost['date'] >= recent if ended else len(sessions(lost['entry_date'], last)) <= PLAN_DAYS + RECENT:
            rows.append(dict(status='UNSETTLED', side=lost['side'], signal_date=day(lost['signal_date']), entry_date=day(lost['entry_date']),
                             entry=quote(lost['entry'], sign(lost['side'])), stop=num(lost['stop'], 3), target=num(lost['target'], 3),
                             reason=lost['reason'], **dividend_since(f, lost['signal_date']), **(ends(lost['date'], lost['signal_date']) if ended else dict(gap=day(lost['date'])))))
    rows += [dict(status='SKIPPED', side=r.side, signal_date=day(r.signal_date), entry_date=day(r.entry_date), reason=r.reason)
             for r in tr.attrs['audit'].itertuples() if r.status == 'SKIPPED' and r.reason != 'OVERLAP'
             and (r.entry_date == last or r.entry_date in unsaid and r.reason not in NO_ENTRY)]     # lost_signals names those
    return rows


def left_out_follow(features: dict, date, told=None, split=(), kept=None) -> dict:
    """follow_up() for stocks that today's scan leaves out: a position does not end because its stock did not trade.
    `until`: the last confirmed day, when today's price of the stock could not be confirmed. `today`: how many sessions the
    position would be old by now; the rule cannot still hold it long after its limit. `split`: the prices are from before one."""
    cfg = replace(Config(), reward_r=PLAN_REWARD)
    rows = {}
    for t, f in features.items():
        sig, days = (kept or {}).get(t) or (signals(f), ())
        rows[t] = mark_kept(follow_up(f, simulate(f, sig, cfg, PLAN_DAYS, **COSTS), told, date), days)
    for t, f in features.items():
        if f.index[-1] < date:
            more = dict(until=day(f.index[-1]), **(dict(split=True) if t in split else {}))
            rows[t] = [dict(x, **more, today=len(sessions(x['entry_date'], date))) for x in rows[t]]
            rows[t] = [x for x in rows[t] if x['status'] != 'HELD' or x['today'] <= PLAN_DAYS + RECENT]
    return {t: r for t, r in rows.items() if r}


def lost_signals(scan, announced: list[dict], kept=None) -> dict:
    """Signals the page once showed that the rule cannot follow any more, because the data has changed or is missing.

    Yahoo changes past rows (a half-day has real prices on the day and one flat price later), and every build starts
    from its current history. Without this the page would silently forget a signal somebody may have acted on.
    REVISED: today's data has no such signal. NO_ENTRY: it has, but the opening price of the entry day is gone.
    NO_DATA: nothing is known about the stock today. LEFT_INDEX: it is not on the stock list any more."""
    cfg, rows, known = replace(Config(), reward_r=PLAN_REWARD), {}, {}
    said, listed = {}, set(universe().ticker)
    for r in announced:
        said.setdefault(r['ticker'], []).append(r)
    for t in said:
        f = scan.features.get(t, scan.left_out.get(t))
        if f is not None:
            sig = kept[t][0] if kept and t in kept else scan.signals[t] if t in scan.signals else signals(f)
            known[t] = f, simulate(f, sig, cfg, PLAN_DAYS, **COSTS)
    for t, found in said.items():
        for r in found:
            date, side, status, more = pd.Timestamp(r['data_date']), r['side'], 'NO_DATA' if t in listed else 'LEFT_INDEX', {}
            if t in known and date <= known[t][0].index[-1]:
                f, tr = known[t]
                last, audit = f.index[-1], tr.attrs['audit']
                own = audit[audit.signal_date.eq(date) & audit.side.eq(side)]
                running = [(x.signal_date, x.exit_date) for x in tr.itertuples() if x.side == side]
                running += [(x['signal_date'], last + pd.Timedelta(1, 'D')) for k in ('open', 'unsettled')
                            if (x := tr.attrs[k]) and x['side'] == side]
                if own.empty:
                    if any(start <= date < end for start, end in running):
                        continue                    # one more day of a signal the rule had already followed
                    status = 'REVISED'
                elif own.reason.iloc[0] in NO_ENTRY and own.entry_date.iloc[0] < last:
                    status, more = 'NO_ENTRY', dict(entry_date=day(own.entry_date.iloc[0]))
                elif own.status.iloc[0] != 'PENDING' or last == scan.date:      # pending: today's price could not be confirmed
                    continue                        # followed, or told on the first page after the entry day why not (follow_up)
            rows.setdefault(t, []).append(dict(status=status, side=side, signal_date=r['data_date'],
                                               stop=num(r['stop'], 3), target=num(r['target'], 3), **more))
    return rows


def dropped(f: pd.DataFrame, sig: pd.DataFrame) -> dict | None:
    """The latest breakout the rule could still be watching by age, for a stock it no longer watches.

    signals() gives up a breakout before max_age only when the close goes back through the level by more than
    zone_atr. Without this the phone would say that there was no breakout, next to a chart that shows one."""
    recent = sig[sig.break_date >= f.index[-1 - Config().max_age:][0]]
    if recent.empty:
        return None
    r = recent.iloc[-1]
    return dict(date=day(r.break_date), side=r.side, level=num(r.anchor))


def first_days(f: pd.DataFrame, sig: pd.DataFrame, since) -> list[dict]:
    """The first day of every run of consecutive READY days, for the arrows on the chart."""
    rows = []
    for side, g in sig[sig.state.eq('READY')].groupby('side'):
        new = np.diff(f.index.get_indexer(g.date), prepend=-9) > 1
        rows += [dict(date=day(d), side=side) for d in g.date[new] if d >= since]
    return rows


def stock_payload(f: pd.DataFrame, sig: pd.DataFrame, told=None, runs=None, kept=None) -> dict:
    """`runs`: this stock's simulate() results by setting, when the pooled statistics already have them. `kept`: kept_signals()."""
    shown, days = kept or (sig, ())
    t = f.tail(BARS)
    p3 = lambda col: [num(x, 3) for x in col]
    bars = dict(d=[day(x) for x in t.index], o=p3(t.open.mask(t.open_unknown) if 'open_unknown' in t else t.open), h=p3(t.high), l=p3(t.low), c=p3(t.close),
                v=[num(x / 1000, 0) for x in t.volume],  # thousand shares (chart only)
                ma10=p3(t.ma10), ma20=p3(t.ma20), ma50=p3(t.ma50),
                est=[int(bool(x)) for x in t.get('est_bar', pd.Series(False, index=t.index))],
                raw=p3(t.close_raw if 'close_raw' in t else t.close))
    signals = [dict(date=day(r.date), side=r.side, state=r.state, score=int(r.score),
                    stop=num(r.stop), target=num(r.target), gates=r.failed_gates or '')   # rounded like the rank rows
               for r in shown.tail(30).itertuples()]
    bt = {}
    for h in HORIZONS:
        for rr in REWARDS:
            key = f'h{h}_r{int(rr)}'
            tr = runs[key] if runs else simulate(f, sig, replace(Config(), reward_r=rr), h, **COSTS)
            if (h, rr) == (PLAN_DAYS, PLAN_REWARD):
                follow = mark_kept(follow_up(f, simulate(f, shown, replace(Config(), reward_r=rr), h, **COSTS) if kept else tr, told), days)
            bt[key] = dict(
                metrics={k: (num(v, 6) if isinstance(v, float) else v) for k, v in metrics(tr).items()},
                # only what the phone UI shows; full detail: research/pooled_backtest.py or webapp.py
                trades=[dict(entry_date=day(r.entry_date), exit_date=day(r.exit_date), side=r.side, reason=exit_reason(f, r),
                             net_r=num(r.net_r, 3)) for r in pd.DataFrame(tr).itertuples()],      # without attrs, which are copied for every column
                audit=[dict(signal=day(r.signal_date), status=r.status, reason=r.reason)
                       for r in tr.attrs['audit'].itertuples() if r.status != 'CLOSED'])
    return dict(bars=bars, signals=signals, first_days=first_days(f, shown, t.index[0]), follow=follow, bt=bt)


def clean_json(obj, nd=4):
    if isinstance(obj, dict):
        return {str(k): clean_json(v, 6 if k in SHARP else 4) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [clean_json(v, nd) for v in obj]
    if isinstance(obj, float):
        return num(obj, nd)
    if isinstance(obj, (pd.Timestamp,)):
        return day(obj)
    if hasattr(obj, 'item'):
        return clean_json(obj.item(), nd)
    return obj


def _stat(s: dict | None) -> dict:
    s = s or {}
    return dict(n=s.get('n', 0), mean=num(s.get('mean')), t=num(s.get('t'), 2), ci95=[num(x) for x in s.get('ci95') or []] or None)


def h07_runs(results_dir: Path = RESULTS) -> dict:
    """H07 records committed from the research-ledger branch, for display only.

    Real data only. The pass/fail shown is recomputed here with the registered gates (h07.decide); a locked
    test's final verdict is recomputed from it and its development record (h07.final_verdict). A record
    whose stored decision or final verdict disagrees, or a test without its development record, stops the
    build: the app must never show a verdict the pre-registered rules do not give. Nothing is run, chosen
    or re-estimated here."""
    records = {}
    for path in sorted(results_dir.glob('H07-*.json')):
        res = json.loads(path.read_text(encoding='utf-8'))
        if res.get('mode') != 'live' or res.get('hypothesis') != h07.HYPOTHESIS or res.get('run_id') != path.stem:
            raise ValueError(f'{path.name}: not a real-data H07 record')
        records[path.stem] = res
    decisions = {}
    for run_id, res in records.items():
        dec = h07.decide(res)
        stored = res.get('decision') or {}
        if dec['per_variant'] != stored.get('per_variant') or dec['selected'] != stored.get('selected'):
            raise ValueError(f'{run_id}: stored decision differs from the registered gates')
        decisions[run_id] = dec
    runs = []
    for run_id, res in records.items():
        dec = decisions[run_id]
        final = None
        if res['period'] == 'test':
            # The two-period verdict is recomputed from both records, never taken from the stored field.
            dev_id = res.get('dev_run_id')
            if dev_id not in records or records[dev_id]['period'] != 'dev':
                raise ValueError(f'{run_id}: locked test without its development record')
            dev_dec = decisions[dev_id]
            if not dev_dec['selected']:
                raise ValueError(f'{run_id}: development record selected no variant')
            final = h07.final_verdict(dev_dec, dec, dev_dec['selected'])
            stored = res.get('final') or {}
            if [stored.get(k) for k in ('variant', 'hypothesis', 'signal')] != [final[k] for k in ('variant', 'hypothesis', 'signal')]:
                raise ValueError(f'{run_id}: stored final verdict differs from the registered gates')
        elif res.get('final') is not None:
            raise ValueError(f'{run_id}: final verdict outside a locked test record')
        variants = []
        for name, rec in res['variants'].items():
            row = dict(name=name, rule=h07.VARIANTS[name]['zh'], control=name == h07.CONTROL, own=_stat(rec['own']),
                       win_rate=num(rec['own'].get('win_rate'), 3), own_cost15=_stat(rec.get('own_cost15')),
                       unresolved=rec.get('unresolved', 0))
            if name != h07.CONTROL:
                row.update(delta=_stat(rec['delta']), delta_cost15=_stat(rec['delta_cost15']),
                           halves={k: _stat(v) for k, v in (rec.get('delta_halves') or {}).items()},
                           passed=dec['per_variant'][name]['hypothesis'])
            variants.append(row)
        runs.append(dict(run_id=res['run_id'], period=res['period'], run_utc=res.get('run_utc'),
                         data_date=res.get('data_date'), code=str(res.get('code_sha', ''))[:7],
                         loaded=res.get('loaded'), failed=len(res.get('failures') or {}),
                         passed=dec['passed'], selected=dec['selected'],
                         final=None if not final else dict(variant=final['variant'], hypothesis=final['hypothesis'],
                                                           signal=final['signal']),
                         dev_run_id=res.get('dev_run_id'),
                         variants=variants, summary_zh=h07.plain_summary(res)))
    runs.sort(key=lambda r: r['run_utc'] or '')
    return dict(runs=runs, gate=dict(h07.GATE), ledger_url=LEDGER_URL)


RANKINGS = (x01.X01, x01.x02({}, pd.DatetimeIndex([]), pd.DatetimeIndex([]), 0, 0))       # names and gates only


def ranking_runs(results_dir: Path = RESULTS) -> dict:
    """The newest development record of each ranking study, for display only.

    As for H07: real data only, and every number and verdict shown is computed again from the periods in the record
    with the registered gates. A record that says something else stops the build."""
    runs = []
    for study in RANKINGS:
        paths = sorted(results_dir.glob(f'{study.name}-dev-*.json'))
        if not paths:
            continue
        res = json.loads(paths[-1].read_text(encoding='utf-8'))
        if (res.get('mode'), res.get('hypothesis'), res.get('period'), res.get('run_id')) != ('live', study.name, 'dev', paths[-1].stem):
            raise ValueError(f'{paths[-1].name}: not a real-data development record of {study.name}')
        kept = {v: res['variants'][v] for v in study.variants}
        again = x01.judge(study, {v: r['periods'] for v, r in kept.items()}, {v: r['skipped'] for v, r in kept.items()}, 'dev')
        if again['selected'] != res['selected'] or any(again['variants'][v][k] != kept[v][k] for v in kept for k in ('plain', 'checks', 'pays')):
            raise ValueError(f'{paths[-1].stem}: stored result differs from the registered gates')
        runs.append(dict(study=study.name, run_id=res['run_id'], run_utc=res['run_utc'], data_date=res['data_date'], code=res['code_sha'][:7],
                         loaded=res['loaded'], selected=again['selected'], variants=[
                             dict(name=v, zh=study.variants[v], periods=r['plain']['b']['n'], ahead=num(r['plain']['x']['mean'], 5),
                                  net=num(r['plain']['net']['mean'], 5), t=num(r['plain']['b']['t'], 2), passed=r['informative'], pays=r['pays'])
                             for v, r in again['variants'].items()]))
    return dict(runs=runs, t_min=x01.T_MIN, hold=x01.HOLD, ledger_url=LEDGER_URL)


def build(mode: str, refresh: bool, reps: int) -> dict:
    scan = scan_market(mode, refresh=refresh)
    names = pd.read_csv(ROOT / 'data' / 'hkex_securities.csv', dtype={'code': str}).set_index('code')
    simple = lambda name: unicodedata.normalize('NFKC', name).translate(SIMPLIFIED)
    rank = scan.ranking.copy()
    since = day(sessions(scan.date - pd.Timedelta(60, 'D'), scan.date)[-(PLAN_DAYS + 1)])            # a signal is held for PLAN_DAYS at most
    # Longer for the restored ones: a suspension can put the exit off, and the page tells it afterwards. Not for ever: a missing
    # day in the position would hide all later ones, as in simulate(). It also leaves the stock out for 61 sessions; 20 + 61 are 120 days.
    shown = journal.announced(JOURNAL_DIR, day(scan.date - pd.Timedelta(120, 'D'))) if mode == 'live' else []
    kept = kept_signals(scan, shown)
    announced = [r for r in shown if r['data_date'] >= since]
    rows = []
    for r in rank.itertuples():
        still = r.ticker in kept and (day(scan.date), r.side) in kept[r.ticker][1]
        if still:
            x = kept[r.ticker][0]
            x = x[x.date.eq(scan.date) & x.side.eq(r.side)].iloc[0]
            r = r._replace(**{k: x[k] for k in ('state', 'score', 'close', 'stop', 'stop_pct', 'target', 'failed_gates')})
        info = names.loc[r.code] if r.code in names.index else None
        gates = [g.strip() for g in str(r.failed_gates or '').split(';') if g.strip()]
        rows.append(dict(ticker=r.ticker, code=r.code, name=None if info is None else simple(info.name_zh),
                         name_hk=None if info is None else info.name_zh, sector=r.sector,
                         side=r.side, state=r.state, score=int(r.score), close=num(r.close), rs20=num(getattr(r, 'rs20', None)),
                         rs60=num(getattr(r, 'rs60', None)), stop=num(getattr(r, 'stop', None)), target=num(getattr(r, 'target', None)),
                         anchor=num(getattr(r, 'anchor', None)), stop_pct=num(getattr(r, 'stop_pct', None)),
                         break_date=day(getattr(r, 'break_date', None)), gates=gates,
                         rvol=num(getattr(r, 'rvol_break', None), 1), quiet=num(getattr(r, 'pullback_ratio', None), 2),
                         dropped=dropped(scan.features[r.ticker], scan.signals[r.ticker]) if r.state == 'NO_SETUP' else None,
                         open_range=open_range(r.close, r.stop, r.side) if r.state == 'READY' else None,
                         if_open=only_the_open(scan.features[r.ticker], r), kept=still,
                         board_lot=None if info is None else int(info.board_lot),
                         short_designated=None if info is None else info.short_designated))
    research, runs = {}, {}
    for h in HORIZONS:
        for rr in REWARDS:
            key = f'h{h}_r{int(rr)}'
            res = pooled(scan, h, rr, reps, runs=runs.setdefault(key, {}))
            res['verdict'] = verdict(res, mode=mode)
            research[key] = res
    told = journal.last_built(JOURNAL_DIR, day(scan.date)) if mode == 'live' else None
    now = pd.Timestamp.now(tz='UTC')
    upcoming = [day(d) for d in half_days() if scan.date < d <= scan.date + pd.Timedelta(120, 'D')]
    payload = dict(
        meta=dict(app=APP_VERSION, mode=mode, data_date=day(scan.date), half_day=scan.date in half_days(), built_utc=now.isoformat(timespec='seconds'),
                  built_hkt=now.tz_convert('Asia/Hong_Kong').strftime('%Y-%m-%d %H:%M'), code=git_sha(),
                  source=scan.source,
                  basis=BASIS if mode == 'live' else 'synthetic', universe_asof=(listed := universe().effective_date.max()),
                  universe_due=day(next_review(listed)) if mode == 'live' and universe_warning(scan.date) else None,
                  hkex_asof=str(names.as_of.iloc[0]), costs=COSTS,
                  strategy=dict(id=STRATEGY_ID, version=STRATEGY_VERSION, name_zh=STRATEGY_NAME_ZH),
                  # The branch exists since 14 Dec 2026: without its files the download failed, not "nothing recorded yet".
                  journal=(journal.summary(JOURNAL_DIR) if (JOURNAL_DIR / 'runs.csv').exists() else dict(unread=True)) if mode == 'live' else None,
                  snapshot=snapshot_window(scan.date), closes=next_closes(scan.date),
                  plan=dict(days=PLAN_DAYS, reward=PLAN_REWARD)),
        quality=dict(index_repairs=scan.index_repairs, requested=len(scan.requested), covered=len(scan.features), errors=scan.errors,
                     error_names={t: simple(names.name_zh[t[:-3].zfill(5)]) for t in scan.errors if t[:-3].zfill(5) in names.index},
                     error_names_hk={t: names.name_zh[t[:-3].zfill(5)] for t in scan.errors if t[:-3].zfill(5) in names.index},
                     stale=list(scan.stale), failed=list(scan.failed), no_volume=list(scan.no_volume), official=scan.official, upcoming_half_days=upcoming,
                     cancelled=[day(d) for d in sorted(cancelled)]),
        rank=rows,
        sectors=[{k: (num(v) if isinstance(v, float) else v) for k, v in rec.items()} for rec in scan.sectors.to_dict('records')],
        stocks={t: stock_payload(f, scan.signals[t], told, {key: done[t] for key, done in runs.items()}, kept.get(t)) for t, f in scan.features.items()},
        left_out=left_out_follow(scan.left_out, scan.date, told, scan.split, kept),
        research=research, prereg=dict(h07=h07_runs(), ranking=ranking_runs()), caveats=CAVEATS, gates_zh=GATES_ZH)
    for t, rows in lost_signals(scan, announced, kept).items():
        if t in payload['stocks']:
            payload['stocks'][t]['follow'] += rows
        else:
            payload['left_out'][t] = payload['left_out'].get(t, []) + rows
    return clean_json(payload)


def release_problem(payload: dict) -> str | None:
    """Why a live payload must not be published (None = publish). Demo builds are never deployed."""
    if payload['meta']['mode'] != 'live':
        return None
    q = payload['quality']
    if not q['covered']:
        return '没有任何股票有可用行情'
    if q.get('failed'):
        return f"{len(q['failed'])} 只股票处理异常，本次不上线，保留上一版"
    if len(q.get('stale', [])) > MAX_STALE:
        return (f"{len(q['stale'])} 只股票无法确认 {payload['meta']['data_date']} 的最新行情（最多容许 {MAX_STALE} 只），"
                '数据源可能还没更新完，本次不上线，保留上一版')
    half = pd.Timestamp(payload['meta']['data_date']) in half_days()
    limit = MAX_NO_VOLUME_HALF_DAY if half else MAX_NO_VOLUME
    if len(q.get('no_volume', [])) > limit:
        return (f"{len(q['no_volume'])} 只股票在 {payload['meta']['data_date']} {'收盘价完全没变' if half else '没有成交量'}（最多容许 {limit} 只），"
                '不像停牌，更像数据源还没更新完，本次不上线，保留上一版')
    return None


def page_json(payload: dict) -> str:
    """JSON safe inside <script type="application/json">: every '<' becomes the JSON escape \\u003c,
    so neither '</script' nor '<!--' can appear, and JSON.parse returns the original text."""
    return json.dumps(payload, allow_nan=False, ensure_ascii=False, separators=(',', ':')).replace('<', '\\u003c')


def write_site(payload: dict) -> Path:
    OUT.mkdir(exist_ok=True)
    data = page_json(payload)
    html = TEMPLATE.read_text(encoding='utf-8')
    assert html.count('__HSI_DATA__') == 1, 'template must contain exactly one __HSI_DATA__ placeholder'
    stamp = payload['meta']['built_utc']
    (OUT / 'index.html').write_text(html.replace('__BUILD_STAMP__', stamp).replace('__HSI_DATA__', data), encoding='utf-8')
    for name in ('manifest.webmanifest', 'sw.js'):
        text = (ROOT / 'web' / name).read_text(encoding='utf-8').replace('__BUILD_STAMP__', stamp)
        (OUT / name).write_text(text, encoding='utf-8')
    # What an open page asks for, to learn that this version has replaced it. The page itself needs no other file.
    (OUT / 'version.json').write_text(json.dumps(dict(built_utc=stamp, data_date=payload['meta'].get('data_date'))), encoding='utf-8')
    for icon in (ROOT / 'web' / 'icons').glob('*.png'):
        shutil.copy2(icon, OUT / icon.name)
    (OUT / '.nojekyll').write_text('', encoding='utf-8')
    return OUT / 'index.html'


def write_journal_input(payload: dict, path: Path = JOURNAL_INPUT) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    inp = journal.make_input(payload)
    inp.update(journal_window(inp['data_date']))
    path.write_text(json.dumps(inp, ensure_ascii=False, indent=1), encoding='utf-8')
    return path


def not_published(reason: str) -> int:
    """One plain line saying why; on GitHub also an annotation, so the run page shows it instead of "exit code 1"."""
    print(f'NOT PUBLISHED | {reason}')
    if os.environ.get('GITHUB_ACTIONS') == 'true':
        text = reason.replace('%', '%25').replace('\r', '%0D').replace('\n', '%0A')
        print(f'::error title=这次没有更新，手机上仍是上一版::{text}')
    return 1


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument('--mode', choices=['demo', 'live'], default='live')
    p.add_argument('--refresh', action='store_true')
    p.add_argument('--reps', type=int, default=5, help='random-control replicates per trade (0 = skip)')
    a = p.parse_args()
    try:
        return publish(a)
    except StaleDataError as exc:              # the index itself cannot be verified
        return not_published(str(exc))
    except Exception as exc:                   # a fault in the program: the details for whoever repairs it, one line for the owner
        traceback.print_exc()
        return not_published(f'程序出错，请把这次运行的网址交给 AI 修：{type(exc).__name__}：{exc}')


def publish(a) -> int:
    payload = build(a.mode, a.refresh, a.reps)
    q = payload['quality']
    if q.get('index_repairs'):
        print(payload['meta']['source'])
    problem = release_problem(payload)
    if problem:                                # no site, no journal input: the deploy and journal jobs stop
        for t in q.get('stale', []) + q.get('failed', []):
            print(f'  stale/failed: {t}: {q["errors"].get(t, "")}')
        return not_published(f"{payload['meta']['data_date']} | {q['covered']}/{q['requested']} covered | {problem}")
    out = write_site(payload)
    if a.mode == 'live':                       # synthetic data never goes into the journal
        write_journal_input(payload, JOURNAL_INPUT)
    if q.get('official'):
        print('港交所官方日报：', q['official'])
    print(f"{a.mode.upper()} | {payload['meta']['data_date']} | {q['covered']}/{q['requested']} covered | {out} ({out.stat().st_size/1e6:.2f} MB)")
    return 0 if q['covered'] else 1


if __name__ == '__main__':
    sys.path.insert(0, str(ROOT))
    raise SystemExit(main())
