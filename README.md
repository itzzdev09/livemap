# livemap

Run a Python project's tests, and get a web of what the code really does. Every function is a
dot. Every call that happened is a wire, with the real values that went in and came out.

[![CI](https://github.com/itzzdev09/livemap/actions/workflows/ci.yml/badge.svg)](https://github.com/itzzdev09/livemap/actions/workflows/ci.yml)

<img src="docs/film.webp" width="860" alt="The tests of rich lighting up the web one after another, then a search for “wrap long lines”, then the path of one test drawn call by call.">

**Try it: [the map of rich](https://itzzdev09.github.io/livemap/)**, and
[what a bug fix in humanize changed](https://itzzdev09.github.io/livemap/change.html#changes).

## Use

Needs Python 3.12 or later. It has no dependencies.

```
pip install git+https://github.com/itzzdev09/livemap
cd some-project
livemap run --open
```

This runs `python -m pytest`, using the project's `.venv` if it has one. Add `--live` to watch
the web grow while the tests run. For anything else, put the command at the end:
`livemap run -- python -m pytest tests/test_api.py`, or `livemap run -- python main.py`.

The map is one HTML file that works offline. It contains the project's code and values from
its tests, so think before you share it, or leave them out with `--no-code`.

## What you can ask

Everything below is on the page, and also a command.

**Where do I start?** `livemap tour` picks a few tests that together show most of the project,
in an order where each one adds something new.

**Where is the code for this?** `livemap find "wrap long lines"` searches in plain words. It
also knows which functions your tests for that topic ran, so it can find a function whose own
name doesn't say it.

**What does this function do?** `livemap who intword` shows real calls and their results:

```
intword  src/humanize/number.py:223
  Converts a large integer to a friendly text representation.
  intword(value='100') returned '100'
  intword(value='1000') returned '1.0 thousand'
  Called by clamp x1  src/humanize/number.py:460
  Calls decimal_separator x68  src/humanize/i18n.py:204
  Reached by 46 tests
```

**What happens in this test?** `livemap path TEST`, or press Play on the page and watch the
calls go by.

<img src="docs/path.webp" width="860" alt="The path of one test: numbered blue dots joined by thin blue wires on a dark web, and next to it the values of each call.">

**Why did the tests fail?** `livemap why` compares the failing tests with the passing ones and
lists the functions most likely to hold the bug, for each type of error. `livemap why TEST`
finds the passing test that does nearly the same, and shows where the two part.

<img src="docs/why.webp" width="860" alt="A failing test: “unable to parse purpel as color”. Eight suspicious functions glow orange on the web and are listed by rank, with Color.parse first.">

**What did my change do?** `livemap diff main` runs today's tests on the old code and on yours.
It shows calls that now return something else, calls that are new or gone, and changed
functions that no test runs. This is a fix in humanize:

<img src="docs/change.webp" width="860" alt="The effect of a commit: intword of a very large number returned “1000.0 sextillion” before and “1.0 septillion” after, and one test went from failed to passed.">

**Which tests should I run now?** `livemap affected` lists those that can notice your edits.
`livemap affected --run` runs them.

## In pull requests

This adds what a pull request changed to its summary page, with the map to download:

```yaml
- uses: actions/checkout@v7
- uses: actions/setup-python@v7
  with: { python-version: "3.12" }
- run: pip install -e . pytest
- uses: itzzdev09/livemap@main
```

## For coding agents

`livemap mcp` answers the same questions over the Model Context Protocol, from the last run.
For Claude Code: `claude mcp add livemap -- livemap mcp`. It only reads.

## With graphify

[graphify](https://github.com/Graphify-Labs/graphify) builds its graph by reading the code.
`livemap graphify` lists the real calls that the graph doesn't have. `livemap graphify --write`
adds them, so that `graphify path` and `graphify query` can use them. It keeps the old graph
as `graph.json.bak`.

## Results

Measured on open-source projects at pinned commits. To repeat it: `python -m eval.run`,
`python -m eval.run --speed`, `python -m eval.bugs`, `python -m eval.find`, then
`python -m eval.report`.

### Real calls that reading the code misses

Compared with a graph that graphify built from the same commit, without a language model. The
commits are in [eval/repos.json](eval/repos.json).

<!-- table:summary -->
|  | Measured |
| --- | ---: |
| Projects | 17, with 82,222 tests |
| Calls between functions that really happened | 7,019 |
| Not in graphify's graph | **2,320 (33%)**, from 2% to 67% per project |
| What the missing calls go to | 1,257 to methods, 481 to special methods such as `__init__` and `__eq__`, 382 to functions, 200 to properties |
| Test results the same with and without livemap | 16 of 17 projects |
<!-- /table -->

The project with another result is tenacity: one of its tests gives the code 1.1 milliseconds,
and recording takes longer than that.

A call counts as known if the graph links the two functions in either direction, in any way.
Calls from tests, from top-level code and from a function to itself aren't counted.

<details>
<summary>Every project</summary>

<!-- table:projects -->
| Project | Tests | Functions that ran | In a typical test | Real calls graphify misses |
| --- | ---: | ---: | ---: | ---: |
| boltons | 620 | 662 of 944 | 7 | 180 of 645 (28%) |
| click | 2,624 | 443 of 522 | 78 | 203 of 656 (31%) |
| humanize | 896 | 37 of 37 | 3 | 1 of 43 (2%) |
| inflect | 289 | 59 of 82 | 8 | 19 of 63 (30%) |
| jmespath.py | 992 | 178 of 181 | 28 | 65 of 301 (22%) |
| jsonpickle | 375 | 159 of 242 | 42 | 62 of 250 (25%) |
| more-itertools | 780 | 275 of 280 | 1 | 31 of 117 (26%) |
| natsort | 363 | 60 of 71 | 6 | 17 of 64 (27%) |
| num2words | 1,494 | 460 of 473 | 12 | 398 of 835 (48%) |
| packaging | 64,244 | 484 of 509 | 5 | 278 of 969 (29%) |
| pydash | 3,967 | 501 of 520 | 5 | 118 of 626 (19%) |
| python-tabulate | 348 | 76 of 76 | 36 | 22 of 99 (22%) |
| rich | 984 | 820 of 898 | 8 | 515 of 1,495 (34%) |
| sqlparse | 540 | 212 of 217 | 70 | 230 of 407 (57%) |
| tenacity | 184 | 153 of 174 | 16 | 101 of 219 (46%) |
| validators | 1,516 | 97 of 97 | 4 | 78 of 117 (67%) |
| w3lib | 2,006 | 93 of 95 | 10 | 2 of 113 (2%) |
<!-- /table -->

</details>

### Finding the bug

[eval/bugs.py](eval/bugs.py) breaks one line of a project, runs its tests, and looks at what
`livemap why` says. The ranking was settled on other projects than these. A first round of bugs
in these five showed two weaknesses, which I fixed. This is a second round, with new bugs.

<!-- table:bugs -->
| Project | Bugs a test noticed | livemap: first | in the top 3 | By the error: first | in the top 3 |
| --- | ---: | ---: | ---: | ---: | ---: |
| boltons | 18 | 67% | 83% | 44% | 44% |
| jsonpickle | 18 | 50% | 78% | 17% | 22% |
| num2words | 15 | 93% | 93% | 20% | 20% |
| pydash | 20 | 85% | 100% | 30% | 50% |
| w3lib | 16 | 69% | 88% | 19% | 19% |
| **All** | **87** | **72%** | **89%** | **26%** | **32%** |
<!-- /table -->

<!-- table:picked -->
For 85 of the 87 bugs, `livemap affected` picked every test that fails. In half of the cases that was under 1% of the tests.
<!-- /table -->

Of the other two, one test depends on a setting that another test leaves behind. The other has
a time limit, and never runs the broken function.

These are small, made-up bugs. Real ones can be harder to pin on one function.

### Finding the code

[eval/find.py](eval/find.py) searches for the titles of closed GitHub issues, and checks where
the first function that the fix changed comes in the answer. The search was settled on nine
other projects. Knowing what ran helps with the first place, and little beyond it.

<!-- table:find -->
| 246 issues, 9 projects | livemap find | Without what ran |
| --- | ---: | ---: |
| First | 38% | 34% |
| In the top 3 | 60% | 59% |
| In the top 5 | 67% | 66% |
<!-- /table -->

### What recording costs

Processor time on one core, the best of three runs:

<!-- table:speed -->
| Project | Tests alone | With livemap | Slower by |
| --- | ---: | ---: | ---: |
| boltons | 3.4 s | 4.3 s | 26% |
| jmespath.py | 2.3 s | 3.5 s | 51% |
| rich | 4.4 s | 6.5 s | 47% |
| sqlparse | 3.4 s | 6.0 s | 75% |
<!-- /table -->

## Limits

- It only knows what ran. A hollow dot means that no test reached the function, not that
  nothing uses it.
- It sees Python functions. Code in C, and what happens inside libraries, isn't on the map. If a
  library calls back into the project, the wire says which one, such as `via re.sub`.
- It keeps the values of the first call along each wire in a test, not of every call, and
  shortens long ones.
- Recording makes calls slower, so a test with a tight time limit can fail under livemap.
- Work that a test starts in another process shows up on the map, but not in that test's path.
- `livemap affected` can miss a test that depends on your edit without running the function,
  such as one that reads a data file.

## How it works

`livemap run` starts your command with a small recorder that Python loads at startup. It uses
[`sys.monitoring`](https://docs.python.org/3/library/sys.monitoring.html), which can switch
itself off for code that isn't part of the project. A pytest plugin tells it which test is
running. Nothing is installed into the project or changed in it, apart from the `livemap-out`
folder with the result. `livemap diff` checks out the old code in a temporary copy.

[Apache-2.0](LICENSE)
