# livemap

Run a Python project's tests and get a web of what really calls what. Every function is a
dot, every call that happened is a wire. Pick a test and watch its path light up, or put a
failing test next to a passing one and see where they part.

[![CI](https://github.com/itzzdev09/livemap/actions/workflows/ci.yml/badge.svg)](https://github.com/itzzdev09/livemap/actions/workflows/ci.yml)

**[Open the map of rich](https://itzzdev09.github.io/livemap/)**

<img src="docs/map.png" width="820" alt="The map of rich: a web of colored dots grouped into circles, one circle per file, with thousands of thin wires between them. A list of tests is on the right.">

## Why

To find your way in a repo you don't know, you need to know which functions matter and how
they work together. Tools that read the code have to guess at that. Python decides most calls
while it runs: which class a method belongs to, what a decorator wraps, when a property is
code. livemap doesn't guess. It runs the tests and writes down the calls.

## Use

Needs Python 3.12 or later. It has no dependencies.

```
pip install git+https://github.com/itzzdev09/livemap
cd some-project
livemap run --open
```

This runs `python -m pytest`, using the project's `.venv` if it has one, and opens the map.
For anything else, put the command at the end: `livemap run -- python -m pytest tests/test_api.py`,
or `livemap run -- python main.py`. The map is one HTML file that works offline. It contains
the project's code, so think before you share it, or leave the code out with `--no-code`.

**What does this test do?** Its calls play back one at a time along the wires. Click a function
to see its code, what calls it and which tests reach it.

<img src="docs/path.png" width="820" alt="The path of one test: numbered blue dots joined by blue wires across several files, and the same calls as an indented list.">

**Why does it fail?** livemap finds the passing test that does nearly the same, and shows the
first call where they differ. This one has a typo in the name of a color.

<img src="docs/why.png" width="820" alt="A failing and a passing test on the same web. Calls only the failing test makes are blue, calls only the passing one makes are orange, shared calls are grey.">

The same answers in the terminal, also handy for an AI agent:

| Command | Answers |
|---|---|
| `livemap tests [TEXT]` | Which tests are there, failures first |
| `livemap path TEST` | What does this test call, in order |
| `livemap why TEST [OTHER]` | Where does it leave a passing test |
| `livemap who FUNCTION` | What calls this, and which tests reach it |

## With graphify

[graphify](https://github.com/Graphify-Labs/graphify) builds its graph by reading the code.
`livemap graphify` lists the real calls that the graph doesn't have. `livemap graphify --write`
adds them, so that `graphify path` and `graphify query` can use them. It keeps the old graph
as `graph.json.bak`.

## Results

Measured on open-source projects, at the commits in [eval/repos.json](eval/repos.json), against
a graph that graphify built from the same commit without a language model.

<!-- table:summary -->
|  | Measured |
| --- | ---: |
| Projects | 16, with 17,978 tests |
| Calls between functions that really happened | 6,051 |
| Not in graphify's graph | **2,043 (34%)**, from 2% to 67% per project |
| What the missing calls go to | 1,197 to methods, 369 to functions, 340 to special methods such as `__init__` and `__eq__`, 137 to properties |
| Test results the same with and without livemap | 16 of 16 projects |
<!-- /table -->

A call counts as known if the graph links the two functions in either direction, in any way.
Calls from tests, from top-level code and from a function to itself aren't counted.

<details>
<summary>Every project</summary>

<!-- table:projects -->
| Project | Tests | Functions that ran | In a typical test | Real calls graphify misses |
| --- | ---: | ---: | ---: | ---: |
| boltons | 620 | 662 of 944 | 7 | 180 of 645 (28%) |
| click | 2,624 | 443 of 522 | 78 | 204 of 657 (31%) |
| humanize | 896 | 37 of 37 | 3 | 1 of 43 (2%) |
| inflect | 289 | 59 of 82 | 8 | 19 of 63 (30%) |
| jmespath.py | 992 | 178 of 181 | 28 | 65 of 301 (22%) |
| jsonpickle | 375 | 159 of 242 | 42 | 62 of 250 (25%) |
| more-itertools | 780 | 275 of 280 | 1 | 31 of 117 (26%) |
| natsort | 363 | 60 of 71 | 6 | 17 of 64 (27%) |
| num2words | 1,494 | 460 of 473 | 12 | 398 of 835 (48%) |
| packaging | left out: tests take over 170 seconds with livemap |  |  |  |
| pydash | 3,967 | 501 of 520 | 5 | 118 of 626 (19%) |
| python-tabulate | 348 | 76 of 76 | 36 | 22 of 99 (22%) |
| rich | 984 | 820 of 898 | 8 | 515 of 1,495 (34%) |
| sqlparse | 540 | 212 of 217 | 70 | 230 of 407 (57%) |
| tenacity | 184 | 153 of 174 | 16 | 101 of 219 (46%) |
| validators | 1,516 | 97 of 97 | 4 | 78 of 117 (67%) |
| w3lib | 2,006 | 93 of 95 | 10 | 2 of 113 (2%) |
<!-- /table -->

</details>

Recording makes tests slower. This is processor time, the best of three runs each:

<!-- table:speed -->
| Project | Tests alone | With livemap | Slower by |
| --- | ---: | ---: | ---: |
| boltons | 7.4 s | 9.4 s | 27% |
| jmespath.py | 4.6 s | 5.8 s | 27% |
| rich | 11.1 s | 14.0 s | 26% |
| sqlparse | 7.5 s | 11.6 s | 55% |
<!-- /table -->

To measure it yourself: `python -m eval.run`, then `python -m eval.run --speed`, then
`python -m eval.report`.

## Limits

- It only knows what ran. A hollow dot means that no test reached the function, not that
  nothing uses it.
- It sees Python functions. Code in C, and what happens inside libraries, isn't on the map. If a
  library calls back into the project, the wire says which one, such as `via re.sub`.
- Comparing two tests shows different paths, not different values. If both make the same calls,
  livemap says so.
- Work that a test starts in another process shows up on the map, but not in that test's path.

## How it works

`livemap run` starts your command with a small recorder that Python loads at startup. It uses
[`sys.monitoring`](https://docs.python.org/3/library/sys.monitoring.html), which can switch
itself off for code that isn't part of the project. A pytest plugin tells it which test is
running. Nothing is installed into the project or changed in it, apart from the `livemap-out`
folder with the result.

[Apache-2.0](LICENSE)
