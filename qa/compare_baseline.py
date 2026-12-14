"""Compare the v1.1 strategy and simulator with this checkout on deterministic synthetic panels."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path

import pandas as pd
from edge import strategy, backtest
from edge.data import demo, universe

HASHES = {
    'strategy': '845c542fe9e5656477dc61553604d0c42273b31b170d6ff836ad6322b1f4c42d',
    'backtest': '4d49411633a026501744fc9a8973924295b94242a903f56028d10a44f87c523c',
}


def reference(root, name):
    path = root / 'edge' / (name+'.py')
    if hashlib.sha256(path.read_bytes()).hexdigest() != HASHES[name]:
        raise ValueError(f'{name} is not the prior handoff version')
    spec = importlib.util.spec_from_file_location('edge.reference_'+name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def compare(root):
    old = reference(root, 'strategy')
    original = reference(root, 'backtest')
    bench = demo('^HSI')
    n = rows = orders = 0
    for t in universe().ticker.tolist()+['diff-'+str(i) for i in range(18)]:
        f = demo(t)
        opts = {}
        if t.startswith('diff-'):
            f = f.drop(f.index[220:221])
            f.loc[f.index[300], 'volume'] = 0
            opts = dict(breakout_window=8, max_age=4+int(t.split('-')[1]), volume_multiple=1.1)
        prior, cfg = old.Config(**opts), strategy.Config(**opts)
        a, b = old.features(f,bench,prior), strategy.features(f,bench,cfg)
        pd.testing.assert_frame_equal(a,b,check_exact=True)
        # Row order is not part of the rules; current signals() returns date order.
        s1 = old.signals(a,prior).sort_values(['date','side'], kind='stable', ignore_index=True)
        s2 = strategy.signals(b,cfg)
        pd.testing.assert_frame_equal(s1,s2,check_exact=True)
        n += 1
        rows += len(s2)
        for horizon,rule in [(5,'fixed'),(20,'fixed'),(60,'ma20')]:
            t1 = original.simulate(a,s1,prior,horizon,exit_rule=rule)
            t2 = backtest.simulate(b,s2,cfg,horizon,exit_rule=rule)
            pd.testing.assert_frame_equal(t1,t2,check_exact=True)
            pd.testing.assert_frame_equal(t1.attrs['audit'],t2.attrs['audit'],check_exact=True)
            orders += len(t2.attrs['audit'])
    return dict(panels=n, signal_rows=rows, audit_rows=orders, simulations=3*n, difference=0)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('reference_root', type=Path)
    print(json.dumps(compare(parser.parse_args().reference_root)))
