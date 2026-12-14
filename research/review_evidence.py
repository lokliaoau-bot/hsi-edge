"""Read one pinned archive and reproduce descriptive checks without fetching or trading."""
import hashlib
import json
import math
from pathlib import Path

from edge.history import MembershipHistory

ARCHIVE = Path(__file__).resolve().parent / 'results' / 'pooled_round3_review.json'
EXPECTED = 'f0d41f45c713f8fcfcca1d227f6ad49be46d7610b98e41b1070cda0637c52403'


def payout(s):
    """Average net win / average magnitude per non-win. Flat trades remain non-wins."""
    n, p, f, m = (s[k] for k in ('n','win_rate','profit_factor','mean'))
    if (type(n) is not int or n <= 0 or not all(type(x) in (int,float) and math.isfinite(x)
            for x in (p,f,m)) or not 0 < p < 1 or f <= 0 or math.isclose(f,1.0)
            or not math.isclose(n*p,round(n*p),abs_tol=1e-9) or m*(f-1) <= 0):
        raise ValueError('cannot recover payout from these aggregates')
    per_obs_loss = m / (f-1)
    win, loss = f * per_obs_loss / p, per_obs_loss / (1-p)
    breakeven = loss / (win+loss)
    return dict(wins=round(n*p), nonwins=n-round(n*p), mean_win_r=win, mean_nonwin_r=-loss,
                payout_ratio=win/loss, fixed_payout_break_even=breakeven, gap_pp=100*(breakeven-p))


def opening_interval(close, stop, *, slip=.001, gap=.03, minimum=.015, maximum=.06):
    """Illustration only. Range of LONG opening prints admitted by the B3 price gates."""
    vals = (close,stop,slip,gap,minimum,maximum)
    if (not all(type(x) in (int,float) and math.isfinite(x) for x in vals)
            or not 0 < minimum <= maximum < 1 or min(close,stop) <= 0
            or not 0 <= slip < 1 or not 0 <= gap < 1):
        raise ValueError('invalid price assumptions')
    lo = max(close*(1-gap), stop/((1+slip)*(1-minimum)))
    hi = min(close*(1+gap), stop/((1+slip)*(1-maximum)))
    return [lo,hi] if lo <= hi else None


def archive(path=ARCHIVE):
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != EXPECTED:
        raise ValueError('archive hash mismatch')
    d = json.loads(data)
    rows = {}
    for key,v in d['results'].items():
        a,l,s = v['all'],v['long'],v['short']
        if (a['n'] != l['n']+s['n'] or not math.isclose(a['mean']*a['n'],l['mean']*l['n']+s['mean']*s['n'])
                or sum(l['exits'].values()) != l['n'] or sum(s['exits'].values()) != s['n']):
            raise ValueError('directional aggregate mismatch')
        rows[key] = {k:v[k] for k in ('all','long','short','gross','signal_minus_random')}
        rows[key]['long_payout'] = payout(l)
        rows[key]['ready_residual'] = d['ready_signals'] - a['n'] - v['unresolved'] - sum(v['skipped'].values())
    main = d['results']['h20_r3']
    hist = MembershipHistory.load()
    covered = {}
    for left,right in [('2020-01-02','2023-12-29'),('2024-01-01',d['data_date'])]:
        c = hist.coverage(left,right)
        covered[left+'..'+right] = dict(verified=c['covered'], scheduled=c['covered']+len(c['missing']))
    return dict(scope='legacy_summary_only', archive_sha256=digest, data_date=d['data_date'],
                covered=d['covered'], requested=d['requested'], costs=d['costs'], membership=covered,
                results=rows, ready=d['ready_signals'], skipped_h20_r3=main['skipped'],
                unresolved_h20_r3=main['unresolved'], by_year_h20_r3=main['by_year'],
                illustrative_long_open_interval=opening_interval(100,97))


if __name__ == '__main__':
    print(json.dumps(archive(), ensure_ascii=False, indent=2, allow_nan=False))
