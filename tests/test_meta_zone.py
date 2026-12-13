import pandas as pd
import pytest
from edge.meta_zone import Band, confluence

DAY='2023-01-10'

def band(i,f,l,h,known=DAY,until='2023-01-31'):
    return Band(i,f,l,h,known,until)

def zone(bands,as_of=DAY,n=2):
    return confluence(bands,as_of=as_of,reference_price=101.,minimum_families=n)

def test_two_moving_averages_are_not_two_families():
    assert zone([band('ma10','MA',99,102),band('ma20','MA',100,103)]) is None

def test_zone_records_actual_intersection_and_sources():
    z=zone([band('ma10','MA',99,102),band('anchor','HORIZONTAL',100,103),
            band('other','WEEKLY',90,95)])
    assert (z.low,z.high)==(100,102)
    assert z.families==('HORIZONTAL','MA') and z.evidence_ids==('anchor','ma10')

def test_pairwise_chain_does_not_create_three_way_confluence():
    bands=[band('a','MA',99,101),band('b','HORIZONTAL',101,103),
           band('c','PIVOT',103,105)]
    assert zone(bands,n=3) is None
    assert zone(bands,n=2).families==('HORIZONTAL','MA')

def test_future_and_expired_bands_not_used():
    a=band('ma','MA',99,102)
    b=band('pivot','PIVOT',100,103,known='2023-01-11',until='2023-01-12')
    assert zone([a,b]) is None
    assert zone([a,b],as_of='2023-01-11') is not None
    assert zone([a,b],as_of='2023-01-13') is None

def test_selection_order_independent():
    a=[band('a','MA',99,102),band('b','HORIZONTAL',100,103)]
    assert zone(a)==zone(a[::-1])

def test_duplicate_evidence_rejected():
    a=band('a','MA',99,102)
    with pytest.raises(ValueError,match='duplicate'):
        zone([a,a])

def test_invalid_bounds_rejected():
    with pytest.raises(ValueError):
        band('x','MA',102,99)
