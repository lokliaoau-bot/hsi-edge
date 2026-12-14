import pytest
from edge.accuracy import blind_agreement
from test_accuracy_diagnostics import blind
from research.score_blind import score


def test_kappa_and_partial_identification():
    a,b,c = blind()
    result = blind_agreement(a,b,c)
    assert result['reviewer_known'] == 6
    assert result['reviewer_agreement'] == pytest.approx(5/6)
    assert result['reviewer_kappa'] == pytest.approx(2/3)
    assert result['precision_all_yes_bounds'] == [1/3,2/3]


def test_degenerate_kappa_and_zero_predictions():
    a,b,c = blind()
    result = blind_agreement(a,b.assign(review_a='YES', review_b='YES'),c.assign(call='UNKNOWN'))
    assert result['reviewer_kappa'] is None and result['precision_all_yes_bounds'] is None


def test_cli_preserves_leading_zeros_and_direction(tmp_path):
    a,b,c = blind()
    a.loc[0,'side'] = 'SHORT'
    for name, frame in zip(('cases','labels','predictions'),(a,b,c)):
        frame.case_id = ['01','1','3','4','5','6','7']
        frame.to_csv(tmp_path/(name+'.csv'),index=False)
    report = score(tmp_path)
    assert report['all']['cases'] == 7
    assert report['by_side']['LONG']['cases'] == 6
    assert report['by_side']['SHORT']['cases'] == 1
    assert len(report['sha256']['labels']) == 64
