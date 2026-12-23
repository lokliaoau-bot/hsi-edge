"""Code review 2026-12-14: the phone app must show the most recent signals, on both sides."""
import build_site
from edge.data import demo
from edge.strategy import Config, features, signals


def demo_signals(ticker):
    f = features(demo(ticker), demo('^HSI'), Config())
    return f, signals(f, Config())


def test_signals_are_in_date_order_long_before_short():
    for t in ('0005.HK', '0700.HK', '9988.HK'):
        _, s = demo_signals(t)
        assert s.date.is_monotonic_increasing
        assert list(s.index) == list(range(len(s)))
        key = list(zip(s.date, s.side))
        assert key == sorted(key)                       # 'LONG' < 'SHORT' on the same date


def test_stock_page_gets_the_30_most_recent_signals():
    # Before the fix signals() listed every LONG row and then every SHORT row, so tail(30) could hide
    # every recent LONG (buy) setup behind older SHORT rows. On the demo data that hit 42 of 95 stocks.
    hit = 0
    for t in ('0005.HK', '0700.HK', '9988.HK', '1299.HK', '0388.HK', '0941.HK'):
        f, s = demo_signals(t)
        shown = build_site.stock_payload(f, s)['signals']
        newest = s.sort_values(['date', 'side'], kind='stable').tail(30)
        assert [(r['date'], r['side']) for r in shown] == \
            [(str(d.date()), side) for d, side in zip(newest.date, newest.side)]
        hit += int((s.side == 'LONG').any() and (s.side == 'SHORT').sum() >= 30)
    assert hit                                          # at least one stock exercises the old failure
