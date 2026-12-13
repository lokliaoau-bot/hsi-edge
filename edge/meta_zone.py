"""Experimental META structural bands; geometry only, no trading recommendation.

F06: confluence is a common intersection of distinct structure families.
Band construction, tolerances and freshness are explicit research inputs.
"""
from dataclasses import dataclass
import math
import pandas as pd


def day(value):
    d=pd.Timestamp(value)
    if pd.isna(d) or d.tzinfo is not None or d!=d.normalize():
        raise ValueError('expected session date')
    return d


@dataclass(frozen=True)
class Band:
    evidence_id: str
    family: str
    low: float
    high: float
    known_at: pd.Timestamp
    valid_through: pd.Timestamp

    def __post_init__(self):
        if not self.evidence_id or not self.family:
            raise ValueError('missing band identity')
        if not all(math.isfinite(x) for x in (self.low,self.high)) or not 0<self.low<=self.high:
            raise ValueError('invalid band bounds')
        object.__setattr__(self,'known_at',day(self.known_at))
        object.__setattr__(self,'valid_through',day(self.valid_through))
        if self.known_at>self.valid_through:
            raise ValueError('invalid band validity')


@dataclass(frozen=True)
class Zone:
    low: float
    high: float
    families: tuple[str,...]
    evidence_ids: tuple[str,...]
    formed_at: pd.Timestamp
    valid_through: pd.Timestamp


def confluence(bands, *, as_of, reference_price, minimum_families):
    """Choose one reproducible intersection from bands known at as_of.

    Rank by number of independent families, then distance to the prior
    reference price, then narrower intersection and stable evidence IDs.
    Do not count multiple averages as independent evidence.
    """
    d=day(as_of)
    if type(minimum_families) is not int or minimum_families<1:
        raise ValueError('invalid minimum family count')
    if not math.isfinite(reference_price) or reference_price<=0:
        raise ValueError('invalid reference price')
    bands=tuple(bands)
    if len({b.evidence_id for b in bands})!=len(bands):
        raise ValueError('duplicate band identity')
    eligible=[b for b in bands if b.known_at<=d<=b.valid_through]
    options=[]
    for x in sorted({p for b in eligible for p in (b.low,b.high)}):
        selected=[b for b in eligible if b.low<=x<=b.high]
        families=tuple(sorted({b.family for b in selected}))
        if len(families)<minimum_families:
            continue
        low=max(b.low for b in selected); high=min(b.high for b in selected)
        ids=tuple(sorted(b.evidence_id for b in selected))
        distance=max(low-reference_price,reference_price-high,0.)
        zone=Zone(low,high,families,ids,d,min(b.valid_through for b in selected))
        options.append(((-len(families),distance,high-low,ids),zone))
    return min(options,key=lambda item:item[0])[1] if options else None
