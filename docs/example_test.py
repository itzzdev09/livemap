"""Fails on purpose, so the demo page has a failure to explain.

docs/build.py adds it to rich's own tests. It isn't part of rich.
"""

import io

from rich.console import Console


def test_typo_in_a_color():
    console = Console(file=io.StringIO(), width=20)
    console.print("hello", style="bold purpel")
    assert "hello" in console.file.getvalue()
