"""RM-092 slice 1: a NEEDS-SPLIT child list is checked (acyclic, disjoint ownership) and filed with blocked_by."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "bin"))
import dag  # noqa: E402


def kids():
    return [{"key": "contract", "title": "Define the API contract", "body": "b", "owns": ["src/api/types.py"]},
            {"key": "server", "title": "Serve it", "body": "b", "owns": ["src/server/"], "after": ["contract"]},
            {"key": "client", "title": "Call it", "body": "b", "owns": ["src/client"], "after": ["contract"]}]


def test_parse_reads_the_children_block():
    spec = "STATUS: NEEDS-SPLIT\n\n## Why\n\nToo big.\n\n## Children\n\n```json\n" + json.dumps(kids()) + "\n```\n"
    assert dag.parse(spec) == kids()
    assert dag.parse("STATUS: NEEDS-SPLIT\n\n## Why\n\nToo big.\n") is None


def test_a_valid_list_passes_and_orders_blockers_first():
    assert dag.problems(kids()) == ""
    assert dag.order(kids()) == ["contract", "client", "server"]


def test_bad_lists_are_refused():
    def bad(change):
        c = kids()
        change(c)
        return dag.problems(c)
    assert "cycle" in bad(lambda c: c[0].update(after=["server"]))
    assert "not another child" in bad(lambda c: c[1].update(after=["nobody"]))
    assert "not another child" in bad(lambda c: c[1].update(after=["server"]))
    assert "both own src/server" in bad(lambda c: c[2].update(owns=["src/server/x.py"]))
    assert "both own src" in bad(lambda c: c[2].update(owns=["src"]))
    assert "used twice" in bad(lambda c: c[2].update(key="server"))
    assert "owns" in bad(lambda c: c[2].update(owns=[]))
    for path in ("/etc", "../x", "src/./client", "C:/x", "src\\client", "a//b"):
        assert "not a path inside" in bad(lambda c: c[2].update(owns=[path])), path
    assert "2 to" in dag.problems(kids()[:1]) and "2 to" in dag.problems({"key": "x"})
    assert dag.problems([{"key": "a", "title": "t", "body": "b", "owns": ["a"]},
                         {"key": "b", "title": "t", "body": "b", "owns": ["ab"]}]) == ""  # a prefix of the name only


class FakeGh:
    """A stand-in for gh: issues get numbers 720 up; fails once on the call numbered `fail_at`."""
    def __init__(self, fail_at=None):
        self.calls, self.next, self.fail_at = [], 720, fail_at

    def __call__(self, *args):
        if len(self.calls) == self.fail_at:
            self.fail_at = None
            raise RuntimeError("gh failed")
        self.calls.append(args)
        if args[:2] == ("issue", "create"):
            self.next += 1
            return f"https://github.com/your-org/project-alpha/issues/{self.next - 1}\n"
        if "--jq" in args:
            return f"9{args[1].rsplit('/', 1)[-1]}\n"  # the issue's internal id
        return ""


def test_file_creates_blockers_first_and_links_them():
    gh = FakeGh()
    filed = dag.file(kids(), 12, gh, {})
    assert {k: v["issue"] for k, v in filed.items()} == {"contract": 720, "client": 721, "server": 722}
    assert "Split from #12." in gh.calls[0][5] and "Owns: src/api/types.py" in gh.calls[0][5]
    links = [c for c in gh.calls if "POST" in c]
    assert links == [("api", "-X", "POST", "repos/{owner}/{repo}/issues/721/dependencies/blocked_by", "-F", "issue_id=9720"),
                     ("api", "-X", "POST", "repos/{owner}/{repo}/issues/722/dependencies/blocked_by", "-F", "issue_id=9720")]


def test_a_retry_files_only_what_is_missing():
    gh, filed = FakeGh(fail_at=3), {}  # the call after client's issue is made: its link fails
    try:
        dag.file(kids(), 12, gh, filed)
        assert False, "the gh failure should surface"
    except RuntimeError:
        pass
    assert {k: (v["issue"], v["linked"]) for k, v in filed.items()} == {"contract": (720, []), "client": (721, [])}
    dag.file(kids(), 12, gh, filed)
    creates = [c for c in gh.calls if c[:2] == ("issue", "create")]
    assert len(creates) == 3 and filed["client"]["linked"] == ["contract"] and filed["server"]["issue"] == 722


def test_a_changed_or_dropped_child_is_refused_before_any_gh_call():
    gh, filed = FakeGh(), {}
    dag.file(kids(), 12, gh, filed)
    for change in (lambda c: c[2].update(body="new"), lambda c: c[1].update(after=[]), lambda c: c.pop(1)):
        c, before = kids(), len(gh.calls)
        change(c)
        try:
            dag.file(c, 12, gh, filed)
            assert False, "a changed list should be refused"
        except ValueError as e:
            assert "was filed as #72" in str(e) and len(gh.calls) == before, e
    dag.file(kids(), 12, gh, filed)  # the list as filed still passes


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
