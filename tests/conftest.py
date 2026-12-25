import os

import pytest


@pytest.fixture(autouse=True)
def no_personal_git_settings(monkeypatch):
    """The test repositories follow no setting of the person or machine that runs the tests. With commit.gpgsign every
    commit in them was signed, and where the key was missing 62 tests failed."""
    for name in ('GIT_CONFIG_GLOBAL', 'GIT_CONFIG_SYSTEM'):
        monkeypatch.setenv(name, os.devnull)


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


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """No test asks Yahoo or HKEX. If a program under test ever does so by mistake, the request ends on this machine."""
    for name in ('HTTPS_PROXY', 'HTTP_PROXY', 'ALL_PROXY'):
        monkeypatch.setenv(name, 'http://127.0.0.1:9')
        monkeypatch.setenv(name.lower(), 'http://127.0.0.1:9')
    for name in ('NO_PROXY', 'no_proxy'):
        monkeypatch.delenv(name, raising=False)
