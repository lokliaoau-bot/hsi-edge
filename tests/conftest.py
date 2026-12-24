import pytest


@pytest.fixture(autouse=True)
def no_official_report(request, monkeypatch):
    """Tests feed invented prices; the real report must never be fetched and compared with them.
    A test that is about the comparison marks itself with `official_report` and supplies its own report."""
    if 'official_report' in request.keywords:
        return
    from edge import scanner
    from edge.hkex import ReportUnavailable

    def closed(*_):
        raise ReportUnavailable('测试不联网')
    monkeypatch.setattr(scanner, 'stock_quotes', closed)
    monkeypatch.setattr(scanner, 'hsi_close', closed)
