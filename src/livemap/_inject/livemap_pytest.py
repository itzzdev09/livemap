"""Tells the recorder which test is running. Loaded through PYTEST_PLUGINS."""

import os

import livemap_recorder
import pytest

_session = None  # the outermost one: a test can run pytest itself


@pytest.hookimpl(tryfirst=True)
def pytest_sessionstart(session):
    global _session
    _session = _session or session


def pytest_collection_modifyitems(session, config, items):
    skip = os.environ.get("LIVEMAP_SKIP")
    if not skip or session is not _session:
        return
    with open(skip, encoding="utf-8") as file:
        names = set(file.read().split("\n"))
    left_out = [item for item in items if item.nodeid in names]
    if left_out:
        config.hook.pytest_deselected(items=left_out)
        items[:] = [item for item in items if item.nodeid not in names]


# Only the call phase belongs to a test. What happens in a fixture is charged to the
# fixture, because every test that uses it depends on that, not just the first.
@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_runtest_call(item):
    mine = livemap_recorder.begin(item.nodeid)
    try:
        yield
    finally:
        if mine:
            livemap_recorder.end()


@pytest.hookimpl(hookwrapper=True)
def pytest_fixture_setup(fixturedef, request):
    if request.session is not _session:
        yield
        return
    name, before = _name(fixturedef), []

    def enter():
        before.append(livemap_recorder.begin_fixture(name))

    def leave():
        if before:
            livemap_recorder.end_fixture(before.pop())

    # Finalizers run last to first, so these two end up around the fixture's own.
    fixturedef.addfinalizer(leave)
    enter()
    try:
        yield
    finally:
        leave()
        fixturedef.addfinalizer(enter)


def _name(fixturedef):
    return f"{fixturedef.baseid}::{fixturedef.argname}"


def _fixtures(item):
    known = getattr(getattr(item, "_fixtureinfo", None), "name2fixturedefs", {})
    names = getattr(item, "fixturenames", ())
    return [_name(fixture) for name in names for fixture in known.get(name) or ()]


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
    livemap_recorder.result(item.nodeid, status, error, _fixtures(item))


def pytest_sessionfinish():
    # pytest-xdist workers can end without running atexit handlers.
    livemap_recorder.save()
