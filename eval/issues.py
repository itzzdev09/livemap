"""Collects real issues, and which functions their fixes changed, into issues.json.

    python -m eval.issues CLONES    # needs git and a signed-in gh

CLONES is a folder to keep full clones in. Each project is pinned to its last commit
before 2024. An issue counts if a pull request merged after that closed it by changing
one to five functions that already existed at the pinned commit, so nothing about the
fix, or the tests that came with it, is in what gets searched.
"""

from __future__ import annotations

import functools
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from livemap import source

HERE = Path(__file__).parent
SINCE = "2024-01-01"
MOST = 90  # fixes to look at per project, oldest first
QUERY = """query($q: String!, $after: String) {
  search(query: $q, type: ISSUE, first: 50, after: $after) {
    pageInfo { hasNextPage endCursor }
    nodes { ... on PullRequest {
      mergeCommit { oid } files { totalCount }
      closingIssuesReferences(first: 3) { nodes { number title repository { nameWithOwner } } }
    } }
  }
}"""


def run(*args: str | Path) -> str:
    return subprocess.run(
        [str(a) for a in args], capture_output=True, text=True, encoding="utf-8", check=True
    ).stdout


def fixes(slug: str) -> list[tuple[int, str, str]]:
    """(issue, title, commit that fixed it)"""
    found, after = [], ""
    while True:
        wanted = f"repo:{slug} is:pr is:merged linked:issue merged:>={SINCE} sort:created-asc"
        more = ["-f", f"after={after}"] if after else []
        out = run("gh", "api", "graphql", "-f", f"query={QUERY}", "-f", f"q={wanted}", *more)
        page = json.loads(out)["data"]["search"]
        for pr in page["nodes"]:
            if pr["mergeCommit"] is None or pr["files"]["totalCount"] > 12:
                continue
            for issue in pr["closingIssuesReferences"]["nodes"]:
                if issue["repository"]["nameWithOwner"].lower() == slug.lower():
                    found.append((issue["number"], issue["title"], pr["mergeCommit"]["oid"]))
        if len(found) >= MOST or not page["pageInfo"]["hasNextPage"]:
            return found
        after = page["pageInfo"]["endCursor"]


@functools.cache
def functions_at(clone: Path, commit: str, file: str) -> dict[str, str]:
    try:
        text = run("git", "-C", clone, "show", f"{commit}:{file}")
    except subprocess.CalledProcessError:
        return {}  # not there at that commit
    return {f.name: f.hash for f in source.functions_in(text, 0) or [] if f.kind != "module"}


def collect(name: str, plan: dict[str, Any], clones: Path) -> dict[str, Any]:
    clone, slug = clones / name, plan["repo"]
    if not clone.exists():
        run("git", "clone", "-q", "--single-branch", f"https://github.com/{slug}", clone)
    base = run("git", "-C", clone, "rev-list", "-1", "--first-parent", f"--before={SINCE}", "HEAD")
    base = base.strip()
    mapped = tuple(f"{folder}/" for folder in plan["source"])
    issues: dict[int, dict[str, Any]] = {}
    for number, title, commit in fixes(slug):
        try:
            changed = run("git", "-C", clone, "diff", "--name-only", f"{commit}^", commit)
        except subprocess.CalledProcessError:
            continue  # merged somewhere else
        functions = []
        for file in changed.splitlines():
            if not file.endswith(".py") or not file.startswith(mapped):
                continue
            before = functions_at(clone, f"{commit}^", file)
            after = functions_at(clone, commit, file)
            known = functions_at(clone, base, file)
            functions += [[file, f] for f in before if f in known and after.get(f) != before[f]]
        if 1 <= len(functions) <= 5:
            issues.setdefault(number, {"issue": number, "title": title, "changed": functions})
    return {**plan, "commit": base, "issues": sorted(issues.values(), key=lambda i: i["issue"])}


def main() -> None:
    clones = Path(sys.argv[1])
    path = HERE / "issues.json"
    projects = json.loads(path.read_text(encoding="utf-8"))
    with ThreadPoolExecutor(6) as pool:
        done = pool.map(lambda n: collect(n, projects[n], clones), projects)
        projects = dict(zip(projects, done, strict=True))
    path.write_text(json.dumps(projects, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    for name, project in projects.items():
        print(f"{name}: {len(project['issues'])} issues at {project['commit'][:10]}")


if __name__ == "__main__":
    main()
