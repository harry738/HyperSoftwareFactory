"""Two jobs at once on disjoint paths (RM-049, slice 1): with `concurrency` 2, `factory run` works two claimed jobs
together only when their issues declare disjoint `## Paths`; overlapping or undeclared paths run one at a time.
The run is checked end to end on test_run.py's stand-ins for gh and claude, after its onboarding test.

Run from anywhere: python factory/test_concurrency.py
"""

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE / "bin"), str(HERE)]
import disjoint  # noqa: E402
import test_run as e2e  # noqa: E402


def body(*paths):
    return "Please add feature.txt\n\n## Paths\n\n" + "".join(f"- `{p}`\n" for p in paths)


def quoted(text):  # the way job writes issue.md
    return "# Issue #1\n\n## Body\n\n" + "\n".join("> " + line for line in text.splitlines()) + "\n"


def queue(n, text):
    e2e.gh_state(lambda s: s["issues"].append({"number": n, "title": f"Add feature {n}", "body": text,
                                               "labels": ["factory"], "state": "OPEN", "comments": []}))


def test_declared_paths_come_from_the_body_and_fail_closed():
    md = quoted(body("factory/bin/run", "./Docs/")) + "\n## Comments\n\n> ## Paths\n> - other.txt\n"
    assert disjoint.declared(md) == {"factory/bin/run", "docs"}, disjoint.declared(md)
    assert disjoint.declared(quoted("no paths here")) == set()
    for bad in ("/etc/x", "../up", ".", "src/*.py", "C:/x"):
        assert disjoint.declared(quoted(body("ok.txt", bad))) == set(), bad


def test_disjoint_means_no_path_is_or_lies_under_the_other():
    assert disjoint.disjoint({"docs"}, {"factory/bin"}) and disjoint.disjoint({"doc"}, {"docs/a.md"})
    assert not disjoint.disjoint({"docs"}, {"docs/a.md"}) and not disjoint.disjoint({"a.txt"}, {"a.txt"})
    assert not disjoint.disjoint(set(), {"a.txt"}) and not disjoint.disjoint({"a.txt"}, set())


def test_two_jobs_on_disjoint_paths_run_at_once():
    e2e.config(concurrency=2)
    queue(705, body("feature.txt"))
    queue(706, body("docs/"))
    res = e2e.factory("run", "demo")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "run at once on disjoint paths" in res.stdout, res.stdout
    assert {e2e.job_for_issue(n)["stage"] for n in (705, 706)} == {"needs-human"}


def test_overlapping_or_undeclared_paths_run_one_at_a_time():
    queue(707, body("docs"))
    queue(708, body("docs/a.md"))
    queue(709, "Please add feature.txt")
    res = e2e.factory("run", "demo")
    assert res.returncode == 0, res.stdout + res.stderr
    assert "run at once" not in res.stdout, res.stdout
    assert {e2e.job_for_issue(n)["stage"] for n in (707, 708, 709)} == {"needs-human"}
    e2e.config(concurrency=1)


if __name__ == "__main__":
    e2e.set_up()
    e2e.test_onboard_registers_clones_and_reports()
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
