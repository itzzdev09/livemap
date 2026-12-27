"""What gets recorded when real code runs."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import textwrap
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import PROJECT, calls, record

from livemap.model import Map
from livemap.runner import INJECT

PYTEST = (sys.executable, "-m", "pytest", "-q")
Make = Callable[..., Path]


def edge(m: Map, caller: str, callee: str):
    found = [e for e in m.edges if (m.label(e.caller), m.label(e.callee)) == (caller, callee)]
    assert len(found) == 1, f"{caller} -> {callee} not in {sorted(calls(m))}"
    return found[0]


def test_direct_calls_and_counts(shop: Map) -> None:
    assert edge(shop, "test code", "Cart.__init__").count == 2
    assert edge(shop, "countdown", "countdown").count == 3


def test_calls_that_reading_the_code_cannot_settle(shop: Map) -> None:
    # A subclass's method, a property, a decorator's wrapper.
    edge(shop, "Base.total", "Cart.amount")
    edge(shop, "Cart.checkout", "Cart.size")
    edge(shop, "logged.<locals>.wrapper", "Cart.checkout")
    assert ("Base.total", "Base.amount") not in calls(shop)


def test_calls_through_a_library_name_it(shop: Map) -> None:
    assert edge(shop, "shout", "upper").via == "re.sub"
    assert edge(shop, "Cart.checkout", "Base.total").via is None


def test_lambdas_and_generator_expressions_count_as_their_owner(shop: Map) -> None:
    edge(shop, "by_price", "parse")
    edge(shop, "Cart.amount", "parse")
    assert not any("<lambda>" in f.name or "<genexpr>" in f.name for f in shop.functions)


def test_decorators_run_from_top_level_code(shop: Map) -> None:
    edge(shop, "shop/cart.py (top level)", "logged")


def test_async_and_threads(shop: Map) -> None:
    edge(shop, "fetch", "answer")
    test = next(t for t in shop.tests if t.id.endswith("test_thread"))
    assert [shop.label(shop.edges[e].callee) for e, _ in test.calls] == ["clock"]


def test_what_never_ran(shop: Map) -> None:
    ran = shop.ran()
    never = {shop.functions[i].name for i in shop.real() if i not in ran}
    assert never == {"Base.amount", "never", "never.<locals>.inner"}


def test_statuses_and_failures(shop: Map, shop_root: Path) -> None:
    by_name = {t.id.partition("::")[2]: t for t in shop.tests}
    assert by_name["test_checkout"].status == "passed"
    assert by_name["test_nothing"].calls == []
    failed = by_name["test_empty"]
    assert failed.status == "failed" and failed.failure is not None
    assert (failed.failure.type, failed.failure.message) == ("ValueError", "empty cart")
    file, line = failed.failure.at[-1]
    source = (shop_root / shop.files[file]).read_text().splitlines()
    assert "raise ValueError" in source[line - 1]
    # The command's own exit code comes through, so CI still sees the failure.
    assert (shop_root / "exit-code").read_text() == "1"


def test_parallel_workers_give_the_same_map(shop: Map, make: Make) -> None:
    make(PROJECT)
    _, parallel = record(*PYTEST, "-n", "2")
    assert parallel is not None
    assert calls(parallel) == calls(shop)
    assert {t.id: t.status for t in parallel.tests} == {t.id: t.status for t in shop.tests}
    count = {t.id: sum(n for _, n in t.calls) for t in shop.tests}
    assert {t.id: sum(n for _, n in t.calls) for t in parallel.tests} == count


def test_any_command_and_its_children(make: Make) -> None:
    make(
        {
            "app/__init__.py": "def one(): return two()\ndef two(): pass\n",
            "main.py": """
                import subprocess, sys, app
                app.one()
                subprocess.run([sys.executable, "-c", "import app; app.two()"], check=True)
            """,
        }
    )
    code, m = record(sys.executable, "main.py")
    assert code == 0 and m is not None
    # There are no tests, so the whole run is the one story to follow.
    assert not m.tested
    (whole,) = m.tests
    assert whole.id == "python main.py" and len(whole.calls) == len(m.edges)
    assert {("test code", "one"), ("one", "two"), ("outside the project", "two")} == calls(m)


def test_src_layout_works_without_installing(make: Make) -> None:
    make(
        {
            "src/thing/__init__.py": "def f(): return 1\n",
            "tests/test_f.py": "import thing\ndef test_f(): assert thing.f() == 1\n",
        }
    )
    code, m = record(*PYTEST)
    assert code == 0 and m is not None
    assert calls(m) == {("test code", "f")}


def test_an_installed_copy_is_pointed_out(
    make: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    copy = tmp_path / "env/site-packages/thing/__init__.py"
    copy.parent.mkdir(parents=True)
    copy.write_text("def f(): return 1\n")
    make({"src/thing/__init__.py": "def f(): return 1\n"})
    monkeypatch.setenv("PYTHONPATH", str(copy.parent.parent))
    code, m = record(sys.executable, "-c", "import thing; thing.f()")
    assert (code, m) == (2, None)
    assert "pip install -e ." in capsys.readouterr().err


def test_nothing_recorded_says_why(make: Make, capsys: pytest.CaptureFixture[str]) -> None:
    make({"thing/__init__.py": "def f(): pass\n"})
    assert record(sys.executable, "-c", "pass") == (2, None)
    assert "never used thing" in capsys.readouterr().err


def test_unknown_command(make: Make, capsys: pytest.CaptureFixture[str]) -> None:
    make({"thing/__init__.py": ""})
    assert record("no-such-program") == (2, None)
    assert "can't run no-such-program" in capsys.readouterr().err


def recorder_env(root: Path, out: Path) -> dict[str, str]:
    out.mkdir()
    return {
        **os.environ,
        "LIVEMAP_OUT": str(out),
        "LIVEMAP_ROOT": str(root),
        "LIVEMAP_SOURCES": str(root),
        "PYTHONPATH": str(INJECT),
    }


def test_the_systems_own_sitecustomize_still_runs(tmp_path: Path) -> None:
    theirs = tmp_path / "theirs"
    theirs.mkdir()
    (theirs / "sitecustomize.py").write_text("print('theirs ran')\n")
    env = recorder_env(tmp_path, tmp_path / "out")
    env["PYTHONPATH"] = os.pathsep.join([str(INJECT), str(theirs)])
    done = subprocess.run([sys.executable, "-c", ""], env=env, capture_output=True, text=True)
    assert (done.stdout.strip(), done.stderr) == ("theirs ran", "")


def test_old_python_is_reported_not_crashed(tmp_path: Path) -> None:
    out = tmp_path / "out"
    env = recorder_env(tmp_path, out)
    del env["PYTHONPATH"]
    code = f"""
        import sys
        sys.path.insert(0, {str(INJECT)!r})
        sys.version_info = (3, 11, 4)
        import livemap_recorder
        livemap_recorder.start()
    """
    subprocess.run([sys.executable, "-c", textwrap.dedent(code)], env=env, check=True)
    (file,) = out.glob("*.json")
    assert "needs Python 3.12 or later, but the command ran Python 3.11" in file.read_text()


def test_deep_recursion_behaves_the_same(make: Make) -> None:
    make(
        {
            "deep/__init__.py": "def down(n): return down(n + 1)\n",
            "tests/test_deep.py": """
                import deep, pytest
                def test_deep():
                    with pytest.raises(RecursionError):
                        deep.down(0)
            """,
        }
    )
    code, m = record(*PYTEST)
    assert code == 0 and m is not None
    assert ("down", "down") in calls(m)


@pytest.mark.skipif(not hasattr(os, "fork"), reason="needs fork")
def test_forked_children_are_not_counted_twice(make: Make) -> None:
    make(
        {
            "app/__init__.py": "def before(): pass\ndef child(): pass\n",
            "main.py": """
                import os, sys, app
                app.before()
                pid = os.fork()
                if pid == 0:
                    app.child()
                    sys.exit()
                os.waitpid(pid, 0)
            """,
        }
    )
    _, m = record(sys.executable, "main.py")
    assert m is not None
    assert {m.label(e.callee): e.count for e in m.edges} == {"before": 1, "child": 1}


def test_a_result_belongs_to_its_own_call(make: Make) -> None:
    # Many calls in a row, one that is dropped while it waits, one started from C, and an
    # `await` inside an async generator, which isn't a value it yields.
    make(
        {
            "app/__init__.py": """
                import asyncio

                def double(n): return n * 2

                def total(n): return sum(double(i) for i in range(n)) + double(n)

                async def numbers():
                    await asyncio.sleep(0)
                    yield 5

                async def first(name):
                    async for n in numbers():
                        return f"{name} {n}"
            """,
            "tests/test_app.py": """
                import _thread, asyncio, threading
                from app import double, first, total

                def test_often():
                    assert total(500) == 250_500
                    assert total(3) == 12
                    assert double(4) == 8

                def test_async():
                    assert asyncio.run(first("only")) == "only 5"

                def test_dropped():
                    async def main():
                        waiting = first("dropped")
                        waiting.send(None)
                        waiting.close()
                        return await first("kept")
                    assert asyncio.run(main()) == "kept 5"

                def test_from_c():
                    for n in range(3):
                        done = threading.Event()
                        _thread.start_new_thread(lambda: (double(n), done.set()), ())
                        assert done.wait(5)
                        _thread.start_new_thread(double, (n,))
            """,
        }
    )
    code, m = record(*PYTEST)
    assert code == 0 and m is not None and not m.notes
    seen: dict[str, set[tuple[str, str]]] = {}
    for example in m.examples:
        given = ", ".join(value for _, value in example.given)
        seen.setdefault(m.label(example.function), set()).add((given, example.result))
    assert ("", "5") in seen["numbers"] and ("", "None") not in seen["numbers"]
    assert seen["first"] == {
        ("'only'", "'only 5'"),
        ("'kept'", "'kept 5'"),
        ("'dropped'", "GeneratorExit"),
    }
    assert {("500", "250500"), ("3", "12")} <= seen["total"]
    assert all(int(result) == 2 * int(n) for n, result in seen["double"] if result)
    assert edge(m, "total", "double").count == 505


def test_livemap_inside_livemap(make: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    files = {"app.py": "def one(): return 1\n", "main.py": "import app\napp.one()\n"}
    outer = make(files) / "outer"
    shutil.copytree(INJECT, outer)
    monkeypatch.setenv("PYTHONPATH", str(outer))
    code, m = record(sys.executable, "main.py", options=("-s", "app.py"))
    assert code == 0 and m is not None and not m.notes
    assert [e.count for e in m.edges if m.label(e.callee) == "one"] == [1]
