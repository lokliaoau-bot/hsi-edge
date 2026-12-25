"""The Streamlit page must describe the prices the scanner actually uses (edge.data.BASIS)."""
from pathlib import Path

import pytest

from edge.data import BASIS

ROOT = Path(__file__).resolve().parents[1]


def test_streamlit_page_says_prices_are_dividend_adjusted():
    text = (ROOT / 'app.py').read_text(encoding='utf-8')
    assert BASIS.startswith('dividend_adjusted') and '已按分红复权' in text and '未做股息复权' not in text


def test_streamlit_page_works_with_the_newest_streamlit_and_says_the_record():
    text = (ROOT / 'app.py').read_text(encoding='utf-8')
    assert 'use_container_width' not in text            # Streamlit removes it "after 2025-12-31"; full width is the default now
    assert '不是买卖建议' in text and '过去是亏钱的' in text and '做多的成绩会偏好看，做空的会偏难看' in text


def test_streamlit_page_runs(monkeypatch):
    """Skipped in the cloud, which installs no Streamlit. A slippage of 10,000 bps or more ended in a traceback."""
    testing = pytest.importorskip('streamlit.testing.v1')
    monkeypatch.chdir(ROOT)
    at = testing.AppTest.from_file(str(ROOT / 'app.py'), default_timeout=120).run()
    at.sidebar.radio[1].set_value('自选股票').run()
    at.sidebar.button[0].click().run()
    assert not at.exception and '成功 4/4' in at.markdown[0].value and at.json
    costs = [n for n in at.number_input if n.label.startswith(('单边', '年化'))]
    assert [n.max for n in costs] == [1000, 1000, 100]
    for n in costs:
        n.set_value(n.max)
    assert not at.run().exception
