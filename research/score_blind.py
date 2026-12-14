"""Offline evaluation of a frozen, single-task blind review export. Does not read prices."""
import argparse
import hashlib
from io import BytesIO
import json
from pathlib import Path

import pandas as pd

from edge.accuracy import blind_agreement


def score(directory):
    blobs = {key: (Path(directory) / (key+'.csv')).read_bytes()
             for key in ('cases', 'labels', 'predictions')}
    cases, labels, calls = (pd.read_csv(BytesIO(b), dtype=str, keep_default_na=False)
                            for b in blobs.values())
    all_cases = blind_agreement(cases, labels, calls)
    sides = {}
    for direction, subset in cases.groupby('side'):
        sides[direction] = blind_agreement(subset, labels[labels.case_id.isin(subset.case_id)],
                                          calls[calls.case_id.isin(subset.case_id)])
    return dict(scope='pattern_agreement_only', all=all_cases, by_side=sides,
                sha256={k: hashlib.sha256(v).hexdigest() for k,v in blobs.items()})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    print(json.dumps(score(parser.parse_args().directory), indent=2, allow_nan=False))
