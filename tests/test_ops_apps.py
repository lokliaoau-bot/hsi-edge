"""The Streamlit page must describe the prices the scanner actually uses (edge.data.BASIS)."""
from pathlib import Path

from edge.data import BASIS

ROOT = Path(__file__).resolve().parents[1]


def test_streamlit_page_says_prices_are_dividend_adjusted():
    text = (ROOT / 'app.py').read_text(encoding='utf-8')
    assert BASIS.startswith('dividend_adjusted') and '已按分红复权' in text and '未做股息复权' not in text
