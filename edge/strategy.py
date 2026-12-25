from dataclasses import dataclass, fields
from numbers import Integral, Real
import numpy as np
import pandas as pd

# The rules below are baseline B3 (METHODOLOGY.md ch.17): ChatGPT v0.2's approximation, not J Law's rules.
# Every rule and default is registered in RULE_REGISTRY.yaml; tests/test_registry.py keeps them in sync.
# Change a rule only after its hypothesis and pass gate are merged in research/PREREGISTRATION.md, and bump the version.
STRATEGY_ID = 'B3'
STRATEGY_VERSION = 'B3-v0.2-r6'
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
        for field in fields(self):
            value = getattr(self, field.name)
            if (isinstance(value, bool) or not isinstance(value, Real) or not np.isfinite(value)
                    or (field.type is int and not isinstance(value, Integral))):
                raise ValueError(f'Invalid strategy configuration: {field.name}')
        if not (self.breakout_window >= 2 and self.max_age >= 3 and self.volume_multiple > 0 and 0 < self.pullback_volume_ratio <= 1 and self.zone_atr > 0 and 0 <= self.min_score <= 100 and 0 < self.min_stop_pct <= self.max_stop_pct < 1 and self.min_turnover >= 0 and 0 < self.risk_fraction <= 1 and self.reward_r > 0):
            raise ValueError("Invalid strategy configuration")


def inside_band(value, low, high):
    """Inclusive fractional limits. Guard cancellation in (price - stop) / price."""
    eps = 8 * np.finfo(float).eps
    return bool(np.isfinite(value) and low - eps <= value <= high + eps)


def by_session(frame, cutoff=None):
    """Lower-case columns; Hong Kong calendar dates as a naive, sorted, unique index.

    Ambiguous daily records are refused: only the source can resolve conflicting revisions.
    Rows after `cutoff` are dropped first, so that they can never fail a check."""
    f = frame.copy()
    f.columns = [str(c).lower() for c in f.columns]
    f.index = pd.to_datetime(f.index, errors="raise")
    if f.index.tz is not None:
        f.index = f.index.tz_convert("Asia/Hong_Kong").tz_localize(None)
    f.index = f.index.normalize().rename(None)
    if cutoff is not None:
        f = f.loc[f.index.isna() | (f.index <= cutoff)]
    if f.index.hasnans or not f.index.is_unique or not f.columns.is_unique:
        raise ValueError('missing or duplicate trading date / duplicate price column')
    return f.sort_index()


def numeric_bars(frame):
    """Treat boolean provider fields as missing before pandas coerces them to 1/0."""
    numeric = frame.copy()
    for col in numeric.select_dtypes(include=['object', 'bool']).columns:
        flags = numeric[col].map(lambda v: isinstance(v, (bool, np.bool_)))
        numeric[col] = numeric[col].mask(flags)
    return numeric.apply(pd.to_numeric, errors="coerce").replace([np.inf, -np.inf], np.nan)


def clean(frame):
    f = by_session(frame)
    cols = ['open','high','low','close','volume']
    # close_raw: unadjusted close kept beside dividend-adjusted OHLC (live data); open_unknown: edge/data.py.
    flag = f.open_unknown.astype(bool) if 'open_unknown' in f.columns else None
    extra = [c for c in ('close_raw',) if c in f.columns]
    f = numeric_bars(f[cols+extra]).dropna()
    if extra:
        f = f.loc[f.close_raw > 0]
    if flag is not None:
        f['open_unknown'] = flag.loc[f.index]
    price = f[cols[:4]].to_numpy()                              # an array: twice as fast as three row-wise pandas reductions
    return f.loc[(price > 0).all(axis=1) & (f.volume >= 0) & (f.high == price.max(axis=1)) & (f.low == price.min(axis=1))]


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
    # The quoted close: an ex-dividend date rescales all earlier adjusted closes, traded or not.
    quoted = f.close_raw if 'close_raw' in f else f.close
    prev_close = quoted.shift()
    on_half_day = f.index.isin(pd.DatetimeIndex(half_days))
    moved = prev_close.notna() & (quoted != prev_close)         # price moved: it traded
    cand = flat0 & (moved | on_half_day)
    real = ~flat0
    vol_med = f.volume[real].rolling(20, min_periods=5).median().reindex(f.index).ffill()
    rng_med = (f.high - f.low)[real].rolling(20, min_periods=5).median().reindex(f.index).ffill()
    ok = cand & vol_med.gt(0) & rng_med.notna()
    half = .25 * rng_med[ok]
    f['volume'] = f.volume.astype(float)                        # estimates are not whole numbers
    f.loc[ok, 'volume'] = .5 * vol_med[ok]
    f.loc[ok, 'high'] = f.close[ok] + half
    f.loc[ok, 'low'] = (f.close[ok] - half).clip(lower=f.close[ok] * .5)
    f.loc[ok, 'est_bar'] = True
    f.loc[ok & ~moved, 'est_uncertain'] = True
    return f


def features(frame, benchmark, cfg=Config(), half_days=None):
    return features_from_closes(frame, clean(benchmark).close, cfg, half_days)


def features_from_closes(frame, bench, cfg=Config(), half_days=None):
    """Compute features with the same validated HSI closes for every stock."""
    if half_days is None:
        from .calendar import half_days as scheduled
        half_days = scheduled()
    f = repair_volume_defects(clean(frame), half_days)
    b = bench.reindex(f.index)
    # Keep real session gaps visible: no signal on a broken trailing 60-session window.
    from .calendar import sessions
    # Both providers may be missing the same day. Use the planned sessions
    # as denominator instead of allowing a common hole to disappear.
    calendar = sessions(f.index[0], f.index[-1]) if len(f) else pd.DatetimeIndex([])
    observed = (f.volume.gt(0) & b.notna()).reindex(calendar, fill_value=False)
    complete = observed.rolling(61).sum().eq(61).reindex(f.index, fill_value=False)
    f["calendar_complete"] = complete & f.volume.gt(0).rolling(61).sum().eq(61)
    c, h, l, v = f.close, f.high, f.low, f.volume
    for n in (10,20,50,200):
        f[f'ma{n}'] = c.rolling(n).mean()
    f['ema20'] = c.ewm(span=20, adjust=False, min_periods=20).mean()
    f['slope20'] = f.ma20 / f.ma20.shift(5) - 1
    f['slope50'] = f.ma50 / f.ma50.shift(5) - 1
    f['atr'] = np.fmax(np.fmax(h-l,(h-c.shift()).abs()),(l-c.shift()).abs()).rolling(14).mean()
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
    f['long_break'], f['short_break'] = _breaks(f, cfg)
    return f


def _breaks(f, cfg):
    loud = f.rvol >= cfg.volume_multiple
    return (f.close > f.prev_high) & loud & (f.close > f.open), (f.close < f.prev_low) & loud & (f.close < f.open)


SIGNAL_FIELDS = (
    'date side score state close stop stop_pct anchor break_date rvol_break '
    'pullback_ratio rs20 rs60 weekly liquid catalyst reasons target failed_gates'
).split()
_REQUIRED = ['atr', 'rs20', 'rs60', 'ma20', 'ma50', 'slope20', 'slope50',
             'turnover20', 'weekly_ma10', 'weekly_slope']


def _evaluate(r, br, side, prev_close, anchor, extreme, pullback, structure_ok, cfg):
    """Evaluate one mature candidate. A single ordered gate map determines both state and explanation."""
    retrace = side * (extreme - r.close) >= .5 * r.atr
    quiet = br.volume > 0 and r.volume3 <= cfg.pullback_volume_ratio * br.volume
    ma_near = any(abs(r.close - value) <= cfg.zone_atr * r.atr
                  for value in (r.ma20, r.ema20, r.ma10) if np.isfinite(value))
    anchor_near = abs(r.close - anchor) <= cfg.zone_atr * r.atr
    trend = side * r.slope20 > 0 and side * (r.ma20 - r.ma50) > 0
    medium = side * r.slope50 > 0
    weekly = side * (r.weekly_close - r.weekly_ma10) > 0 and side * r.weekly_slope > 0
    rs20, rs60 = side * r.rs20 > 0, side * r.rs60 > 0
    trigger = side * (r.close - r.open) > 0 and side * (r.close - prev_close) > 0
    liquid = r.turnover20 >= cfg.min_turnover and r.volume > 0 and bool(r.calendar_complete)

    parts = dict(breakout=20, quiet=15 * int(quiet), meta=20 * int(ma_near and anchor_near),
                 trend=10 * int(trend) + 5 * int(medium), rs=10 * int(rs20) + 5 * int(rs60),
                 weekly=10 * int(weekly), trigger=5 * int(trigger))
    score = sum(parts.values())
    boundary = min if side == 1 else max
    stop = boundary(pullback, anchor, r.ma20, r.ema20) - side * .25 * r.atr
    stop_pct = side * (r.close - stop) / r.close
    gates = dict(retrace=retrace, quiet=quiet, ma_near=ma_near, anchor_near=anchor_near,
                 structure=structure_ok, trend=trend, rs20=rs20, trigger=trigger,
                 liquid_calendar=liquid,
                 stop_range=inside_band(stop_pct, cfg.min_stop_pct, cfg.max_stop_pct) and stop > 0,
                 score=score >= cfg.min_score)
    failed = [k for k, met in gates.items() if not met]
    return dict(score=score, state='WATCH' if failed else 'READY', stop=stop, stop_pct=stop_pct,
                pullback_ratio=r.volume3/br.volume if br.volume else np.nan,
                rs20=r.rs20, rs60=r.rs60, weekly=weekly, liquid=liquid,
                reasons='; '.join(k for k, value in parts.items() if value),
                target=r.close + side * cfg.reward_r * abs(r.close-stop), failed_gates='; '.join(failed))


def signals(f, cfg=Config()):
    """B3 streaming state. Each direction visits each row once, without future windows.

    The directional extreme includes the breakout. The adverse pullback extreme
    and structure test start on the following bar. Age still counts observed bars.
    Rows are returned in date order (LONG before SHORT on the same date): callers such as the
    phone app's "recent signals" take the last rows and must get the most recent ones.
    """
    if not f.index.is_monotonic_increasing or not f.index.is_unique:
        raise ValueError('signal features require unique chronological dates')
    if not len(f):
        return pd.DataFrame(columns=SIGNAL_FIELDS)
    usable = np.isfinite(f[_REQUIRED].to_numpy(dtype=float, na_value=np.nan)).all(axis=1)
    usable &= f.atr.to_numpy(dtype=float, na_value=np.nan) > 0
    closes = f.close.to_numpy()
    bars = list(f.itertuples(index=False))
    rows = []
    for side, label in ((1, 'LONG'), (-1, 'SHORT')):
        last = None
        for i, r in enumerate(bars):
            breakout = r.long_break if side == 1 else r.short_break
            if breakout:
                last, br = i, r
                anchor = br.prev_high if side == 1 else br.prev_low
                extreme = br.high if side == 1 else br.low
                pullback = np.inf if side == 1 else -np.inf
                structure_ok = True
            if last is None:
                continue
            age = i - last
            if age > cfg.max_age:
                last = None
                continue
            if age:
                distance = side * (r.close - anchor)
                if distance < -cfg.zone_atr * r.atr:
                    last = None
                    continue
                structure_ok = structure_ok and distance >= -cfg.zone_atr * r.atr
                if side == 1:
                    extreme, pullback = max(extreme, r.high), min(pullback, r.low)
                else:
                    extreme, pullback = min(extreme, r.low), max(pullback, r.high)
            if i < 60:
                continue
            if age < 3:
                evidence = dict(score=20, state='WATCH', reasons='breakout', failed_gates='waiting_pullback')
            elif usable[i]:
                evidence = _evaluate(r, br, side, closes[i-1], anchor, extreme, pullback, structure_ok, cfg)
            else:
                continue
            rows.append(dict(date=f.index[i], side=label, close=r.close, anchor=anchor,
                             break_date=f.index[last], rvol_break=br.rvol, catalyst='UNVERIFIED', **evidence))
    return pd.DataFrame(rows, columns=SIGNAL_FIELDS).sort_values(['date', 'side'], kind='stable', ignore_index=True)


def if_opened(f, side, cfg=Config()):
    """The newest row of signals() for one side, had that day opened on the other side of its close (below it for LONG).

    For a day whose opening price is unknown. The rule only asks on which side of the close the open was, so this is its
    answer for every such open. For the phone's trial with the reader's own number; no scan or backtest uses it."""
    f = f.copy()
    f.loc[f.index[-1], 'open'] = f.close.iloc[-1] * (.999 if side == 'LONG' else 1.001)
    f['long_break'], f['short_break'] = _breaks(f, cfg)
    s = signals(f, cfg)
    s = s[(s.date == f.index[-1]) & (s.side == side)]
    return s.iloc[0] if len(s) else None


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
