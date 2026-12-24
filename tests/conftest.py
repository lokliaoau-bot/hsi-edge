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


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    from edge import hkex
    monkeypatch.setattr(hkex, 'PAUSE', 0, raising=False)


@pytest.fixture(autouse=True)
def no_real_journal(monkeypatch, tmp_path):
    """The deploy job runs the tests beside a checkout of the real journal, which grows every day. A real signal of a
    stock that a test also uses changed the page of that test, and one failing test stops every later update."""
    import build_site
    monkeypatch.setattr(build_site, 'JOURNAL_DIR', tmp_path / 'no-journal')
