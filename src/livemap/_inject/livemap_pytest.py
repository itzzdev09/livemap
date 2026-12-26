"""Tells the recorder which test is running. Loaded through PYTEST_PLUGINS."""

import livemap_recorder
import pytest


# Only the call phase belongs to a test. Session fixtures would otherwise be charged
# to whichever test happens to run first.
@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_runtest_call(item):
    mine = livemap_recorder.begin(item.nodeid)
    try:
        yield
    finally:
        if mine:
            livemap_recorder.end()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    report = (yield).get_result()
    if report.when != "call" and not report.failed:
        return
    status = "xfailed" if hasattr(report, "wasxfail") else report.outcome
    error = None
    if report.failed and call.excinfo is not None:
        where = [(str(e.path), e.lineno + 1) for e in call.excinfo.traceback]
        error = (call.excinfo.typename, str(call.excinfo.value)[:300], where)
    livemap_recorder.result(item.nodeid, status, error)


def pytest_sessionfinish():
    # pytest-xdist workers can end without running atexit handlers.
    livemap_recorder.save()
