from dataclasses import dataclass
import numpy as np
import pandas as pd

# The rules below are baseline B3 (METHODOLOGY.md ch.17): ChatGPT v0.2's approximation, not J Law's rules.
# Every rule and default is registered in RULE_REGISTRY.yaml; tests/test_registry.py keeps them in sync.
# Change a rule only after its hypothesis and pass gate are merged in research/PREREGISTRATION.md, and bump the version.
STRATEGY_ID = 'B3'
STRATEGY_VERSION = 'B3-v0.2-r3'
STRATEGY_NAME_ZH = 'v0.2 技术基线（近似规则，不是 J Law 原规则）'

@dataclass(frozen=True)
class Config:
    breakout_window: int = 20
    max_age: int = 15
    volume_multiple: float = 1.5
    pullback_volume_ratio: float = .70
    zone_atr: float = .75
    min_score: int = 70
    min_stop_pct: float = .015
    max_stop_pct: float = .06
    min_turnover: float = 20_000_000  # HKD, approximate using close * volume
    risk_fraction: float = .003
    reward_r: float = 3.

    def __post_init__(self):
        if not (self.breakout_window >= 2 and self.max_age >= 3 and self.volume_multiple > 0 and 0 < self.pullback_volume_ratio <= 1 and self.zone_atr > 0 and 0 <= self.min_score <= 100 and 0 < self.min_stop_pct <= self.max_stop_pct < 1 and self.min_turnover >= 0 and 0 < self.risk_fraction <= 1 and self.reward_r > 0):
            raise ValueError("Invalid strategy configuration")


def clean(frame):
    f = frame.copy()
    f.columns = [str(c).lower() for c in f.columns]
    f.index = pd.to_datetime(f.index, errors="raise")
    if f.index.tz is not None:
        f.index = f.index.tz_convert("Asia/Hong_Kong").tz_localize(None)
    f.index = f.index.normalize()
    f = f.sort_index().loc[lambda x: ~x.index.duplicated(keep='last')]
    cols = ['open','high','low','close','volume']
    # close_raw: unadjusted close kept beside dividend-adjusted OHLC (live data); est_bar: repaired placeholder.
    extra = [c for c in ('close_raw',) if c in f.columns]
    f = f[cols+extra].apply(pd.to_numeric, errors="coerce").replace([np.inf,-np.inf],np.nan).dropna()
    return f.loc[(f[cols[:4]] > 0).all(axis=1) & (f.volume >= 0) & (f.high >= f[['open','close','low']].max(axis=1)) & (f.low <= f[['open','close','high']].min(axis=1))]


def repair_volume_defects(f, half_days=()):
    """Yahoo prints HKEX half-day sessions (and some feed outages, e.g. 2024-01-15) as flat
    zero-volume placeholder bars. They are not suspensions: the close is real, O/H/L/V are lost.

    Rule (same as the user's ASX radar, round 7): a flat zero-volume bar whose close differs from
    the previous close traded that day; on a scheduled half-day it traded even if unchanged.
    Keep the close, estimate volume and range as HALF the median of the previous 20 real bars,
    and flag est_bar=True. Estimates are not data. Flat zero-volume bars with an unchanged close
    on a full session stay as suspensions. Uses only the bar itself and earlier bars.

    An unchanged flat bar on a half-day is ambiguous: the stock may have traded flat, or been
    suspended (an open exchange does not prove a stock traded). It is still estimated so rolling
    windows stay usable, but flagged est_uncertain: the scan skips the stock that day and the
    backtest assumes no fill and no exit on it, exactly as for a suspension."""
    f = f.copy()
    f['est_bar'] = False
    f['est_uncertain'] = False
    flat0 = (f.volume <= 0) & (f.open == f.high) & (f.high == f.low) & (f.low == f.close)
    if not flat0.any():
        return f
    prev_close = f.close.shift()
    on_half_day = f.index.isin(pd.DatetimeIndex(half_days))
    moved = prev_close.notna() & (f.close != prev_close)        # price moved: it traded
    cand = flat0 & (moved | on_half_day)
    real = ~flat0
    vol_med = f.volume[real].rolling(20, min_periods=5).median().reindex(f.index).ffill()
    rng_med = (f.high - f.low)[real].rolling(20, min_periods=5).median().reindex(f.index).ffill()
    ok = cand & vol_med.gt(0) & rng_med.notna()
    half = .25 * rng_med[ok]
    f.loc[ok, 'volume'] = .5 * vol_med[ok]
    f.loc[ok, 'high'] = f.close[ok] + half
    f.loc[ok, 'low'] = (f.close[ok] - half).clip(lower=f.close[ok] * .5)
    f.loc[ok, 'est_bar'] = True
    f.loc[ok & ~moved, 'est_uncertain'] = True
    return f


def features(frame, benchmark, cfg=Config(), half_days=None):
    if half_days is None:
        from .calendar import half_days as scheduled
        half_days = scheduled()
    f = repair_volume_defects(clean(frame), half_days)
    bench = clean(benchmark).close
    b = bench.reindex(f.index)
    # Keep real session gaps visible: no signal on a broken trailing 60-session window.
    observed = pd.Series(1, index=f.index).reindex(bench.index, fill_value=0)
    complete = observed.rolling(61).sum().eq(61).reindex(f.index, fill_value=False)
    f["calendar_complete"] = complete & f.volume.gt(0).rolling(61).sum().eq(61)
    c, h, l, v = f.close, f.high, f.low, f.volume
    for n in (10,20,50,200):
        f[f'ma{n}'] = c.rolling(n).mean()
    f['ema20'] = c.ewm(span=20, adjust=False, min_periods=20).mean()
    f['slope20'] = f.ma20 / f.ma20.shift(5) - 1
    f['slope50'] = f.ma50 / f.ma50.shift(5) - 1
    f['atr'] = pd.concat([h-l,(h-c.shift()).abs(),(l-c.shift()).abs()],axis=1).max(axis=1).rolling(14).mean()
    f['rvol'] = v / v.shift().rolling(20).mean().replace(0,np.nan)
    # Turnover in real HKD: unadjusted close when available (dividend adjustment rescales old prices).
    f['turnover20'] = ((f.close_raw if 'close_raw' in f else c)*v).rolling(20).median()
    for n in (20,60):
        # Same stock dates for benchmark, no forward fill. Missing comparison -> NaN.
        f[f'rs{n}'] = c.pct_change(n,fill_method=None) - b.pct_change(n,fill_method=None)
    f['prev_high'] = h.shift().rolling(cfg.breakout_window).max()
    f['prev_low'] = l.shift().rolling(cfg.breakout_window).min()
    f['volume3'] = v.rolling(3).mean()
    # Previous completed calendar week only, avoiding partial-week leakage.
    w = c.resample('W-FRI').last()
    wm = w.rolling(10).mean()
    weekly = pd.DataFrame({'weekly_close':w,'weekly_ma10':wm,'weekly_slope':wm.diff()})
    week_key = f.index.to_period('W-FRI').end_time.normalize() - pd.Timedelta(days=7)
    for col in weekly:
        f[col] = weekly[col].reindex(week_key).to_numpy()
    f['long_break'] = (c > f.prev_high) & (f.rvol >= cfg.volume_multiple) & (c > f.open)
    f['short_break'] = (c < f.prev_low) & (f.rvol >= cfg.volume_multiple) & (c < f.open)
    return f


def signals(f, cfg=Config()):
    """Chronological setup detection; only observations at or before each signal date."""
    rows=[]
    for side in (1,-1):
        label='LONG' if side==1 else 'SHORT'
        breaks=f['long_break' if side==1 else 'short_break'].to_numpy()
        last=None
        for i,(date,r) in enumerate(f.iterrows()):
            if breaks[i]: last=i
            if last is not None and (i-last>cfg.max_age or (i>last and side*(r.close-(f.iloc[last].prev_high if side==1 else f.iloc[last].prev_low)) < -cfg.zone_atr*r.atr)):
                last=None
            if i<60 or last is None or i-last>cfg.max_age:
                continue
            if i-last<3:
                br=f.iloc[last]; rows.append(dict(date=date,side=label,score=20,state='WATCH',close=r.close,anchor=br.prev_high if side==1 else br.prev_low,break_date=f.index[last],rvol_break=br.rvol,catalyst='UNVERIFIED',reasons='breakout',failed_gates='waiting_pullback')); continue
            if not np.isfinite(r[['atr','rs20','rs60','ma20','ma50','slope20','slope50','turnover20','weekly_ma10','weekly_slope']].astype(float)).all() or r.atr<=0:
                continue
            br=f.iloc[last]; window=f.iloc[last+1:i+1]
            anchor=br.prev_high if side==1 else br.prev_low
            extreme=f.iloc[last:i+1].high.max() if side==1 else f.iloc[last:i+1].low.min()
            retrace=side*(extreme-r.close) >= .5*r.atr
            quiet=br.volume>0 and r.volume3<=cfg.pullback_volume_ratio*br.volume
            # MA and EMA form one family, not independent votes.
            ma_zone=[r.ma20,r.ema20,r.ma10]
            ma_near=any(abs(r.close-x)<=cfg.zone_atr*r.atr for x in ma_zone if np.isfinite(x))
            anchor_near=abs(r.close-anchor)<=cfg.zone_atr*r.atr
            structure_ok=side*(r.close-anchor)>=-cfg.zone_atr*r.atr
            # No close through breakout anchor beyond buffer during pullback.
            structure_ok=structure_ok and (side*(window.close-anchor)>=-cfg.zone_atr*window.atr).all()
            trend=side*r.slope20>0 and side*(r.ma20-r.ma50)>0
            medium=side*r.slope50>0
            weekly=side*(r.weekly_close-r.weekly_ma10)>0 and side*r.weekly_slope>0
            rs20=side*r.rs20>0; rs60=side*r.rs60>0
            trigger=side*(r.close-r.open)>0 and side*(r.close-f.iloc[i-1].close)>0
            liquid=r.turnover20>=cfg.min_turnover and r.volume>0 and bool(r.calendar_complete)
            # Scores describe technical evidence, not probabilities. No catalyst score in V0.1.
            parts={'breakout':20,'quiet':15*int(quiet),'meta':20*int(ma_near and anchor_near),'trend':10*int(trend)+5*int(medium),'rs':10*int(rs20)+5*int(rs60),'weekly':10*int(weekly),'trigger':5*int(trigger)}
            score=sum(parts.values())
            stop=(min(window.low.min(),anchor,r.ma20,r.ema20)-.25*r.atr if side==1 else max(window.high.max(),anchor,r.ma20,r.ema20)+.25*r.atr)
            stop_pct=side*(r.close-stop)/r.close
            eligible=bool(retrace and quiet and ma_near and anchor_near and structure_ok and trend and rs20 and trigger and liquid and cfg.min_stop_pct<=stop_pct<=cfg.max_stop_pct and score>=cfg.min_score and stop>0)
            gates={'retrace':retrace,'quiet':quiet,'ma_near':ma_near,'anchor_near':anchor_near,'structure':structure_ok,'trend':trend,'rs20':rs20,'trigger':trigger,'liquid_calendar':liquid,'stop_range':cfg.min_stop_pct<=stop_pct<=cfg.max_stop_pct and stop>0,'score':score>=cfg.min_score}
            rows.append(dict(failed_gates='; '.join(k for k,val in gates.items() if not val),date=date,side=label,score=score,state='READY' if eligible else 'WATCH',close=r.close,stop=stop,stop_pct=stop_pct,anchor=anchor,break_date=f.index[last],rvol_break=br.rvol,pullback_ratio=r.volume3/br.volume if br.volume else np.nan,rs20=r.rs20,rs60=r.rs60,weekly=weekly,liquid=liquid,catalyst='UNVERIFIED',reasons='; '.join(k for k,val in parts.items() if val),target=r.close+side*cfg.reward_r*abs(r.close-stop)))
    return pd.DataFrame(rows,columns=['date','side','score','state','close','stop','stop_pct','anchor','break_date','rvol_break','pullback_ratio','rs20','rs60','weekly','liquid','catalyst','reasons','target','failed_gates'])


def sector_context(all_features, universe, date):
    """Current snapshot; never used for historical trades. Only aligned observations."""
    rows=[]
    for rec in universe.itertuples():
        f=all_features.get(rec.ticker)
        if f is None or date not in f.index: continue
        r=f.loc[date]
        if pd.isna(r.rs20) or pd.isna(r.ma20): continue
        rows.append({'ticker':rec.ticker,'sector':rec.sector,'rs20':r.rs20,'above_ma20':r.close>r.ma20})
    summary=pd.DataFrame(rows,columns=['ticker','sector','rs20','above_ma20']).groupby('sector').agg(coverage=('ticker','count'),rs20_median=('rs20','median'),above_ma20=('above_ma20','mean')).reset_index()
    summary=universe.groupby('sector').size().rename('total').reset_index().merge(summary,on='sector',how='left')
    summary['coverage']=summary.coverage.fillna(0).astype(int)
    summary['coverage_ratio']=summary.coverage/summary.total
    return summary
