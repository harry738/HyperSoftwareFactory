"""factory/bin/incidents.py (RM-073 slices 2 and 5, RM-095 slice 7): the incident loop's config block, drop folder,
ingest, state file, dedup, caps, filing, close pass, rollback requests, listing and dismissal.

Run from anywhere: python factory/test_incidents.py. No network and no model: every home is a temporary folder, and
GitHub and the summariser are the stand-ins below.
"""

import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import incidents  # noqa: E402
import proc  # noqa: E402
from testgit import run_git  # noqa: E402

TRACKED = ["src/app.py", "src/caf\u00e9.py", "tests/test_old.py"]
tracked_stub = lambda p: TRACKED  # noqa: E731
tracked_files, incidents.tracked_files = incidents.tracked_files, tracked_stub  # one test uses the real one
TMP = Path(tempfile.mkdtemp(prefix="factory-incidents-test-"))
NOW = datetime(2026, 12, 6, 2, 10, tzinfo=timezone.utc)
SOURCES = {"staging-monitor": {"environment": "staging"}, "prod-monitor": {"environment": "production"}}


def make_home(central=None, project=None, runner="docker", **top):
    """A factory home with one project, `alpha`, whose incidents are on unless central or project says otherwise."""
    home = Path(tempfile.mkdtemp(dir=TMP))
    (home / "projects" / "alpha").mkdir(parents=True)
    (home / "denylist.txt").write_text("")  # without one, publish_guard warns
    (home / "config.json").write_text(json.dumps(
        {"runner": runner, "incidents": {"enabled": True, **(central or {})}}), encoding="utf-8")
    (home / "projects" / "alpha" / "config.json").write_text(json.dumps(
        {"base_branch": "main", "labels": {"queue": "factory"}, **top,
         "incidents": {"enabled": True, "sources": SOURCES, **(project or {})}}), encoding="utf-8")
    return home


def drop(home, text, source="staging-monitor"):
    data = text if isinstance(text, bytes) else text.encode()
    return incidents.drop(home, "alpha", source, io.BytesIO(data), now=NOW)


@contextmanager
def run_lock(home):
    """Hold the project's run lock, as `factory run` does around an ingest."""
    (home / "work" / "alpha").mkdir(parents=True, exist_ok=True)
    with (home / "work" / "alpha" / "run.lock").open("w") as held:
        assert proc.try_lock(held)
        yield


def summary(**changes):
    return {"version": 1, "service": "api", "symptom": "Checkout fails", "error_signature": "KeyError: x",
            "first_seen": None, "last_seen": None, "count": 12, "release": "abc1234",
            "frames": [{"path": "src/app.py", "line": 2, "function": "pay"}], "claimed_severity": "critical", **changes}


def no_summary(name, raw):
    raise RuntimeError("the model timed out")


def one_each(name, raw):
    """A summary of its own for each alert text: its first word is the service."""
    return summary(service=raw.read_text(encoding="utf-8").split()[0].lower())


class Gh:
    """GitHub as the engine's gh shows it: the issues and PRs it holds, and the arguments of every call."""

    def __init__(self):
        self.login, self.issues, self.prs, self.calls, self.broken, self.lose_reply = "operator", {}, {}, [], None, False

    def add(self, body, author="operator", labels=("factory:incident",), title="t"):
        n = 41 + len(self.issues)
        self.issues[n] = {"number": n, "title": title, "body": body, "author": {"login": author}, "state": "OPEN",
                          "labels": [{"name": name} for name in labels], "comments": []}
        return n

    def __call__(self, *args):
        self.calls.append(args)
        if self.broken and list(args[:len(self.broken)]) == self.broken:
            raise RuntimeError("gh failed: could not add label")
        after = lambda flag: [args[i + 1] for i, a in enumerate(args) if a == flag]  # noqa: E731
        if args[:2] == ("api", "user"):
            return self.login + "\n"
        if args[:2] == ("issue", "create"):
            n = self.add(after("--body")[0], self.login, after("--label"), after("--title")[0])
            if self.lose_reply:
                raise RuntimeError("the connection dropped")
            return f"https://github.com/your-org/project-alpha/issues/{n}\n"
        if args[:2] == ("issue", "list"):
            # the label is not filtered on: the engine must look at it itself
            return json.dumps([i for i in self.issues.values() if i["state"] == "OPEN" or after("--state") == ["all"]])
        if args[:2] == ("issue", "view"):
            return json.dumps(self.issues[int(args[2])])
        if args[:2] == ("pr", "view"):
            return json.dumps({"state": self.prs[int(args[2])]})
        if args[:2] == ("issue", "comment"):
            self.issues[int(args[2])]["comments"].append({"body": after("--body")[0]})
            return ""
        if args[:2] == ("issue", "edit"):
            issue = self.issues[int(args[2])]
            issue["labels"] = [n for n in issue["labels"] if n["name"] not in after("--remove-label")]
            return ""
        raise AssertionError(f"an unexpected gh call: {args}")

    def did(self, *start):
        return [c for c in self.calls if c[:len(start)] == start]


def ingest(home, now=NOW, summarise=no_summary, isolated=lambda: None, gh=None):
    with run_lock(home):
        return incidents.ingest(home, "alpha", summarise, isolated, gh or Gh(), now=now)


def rows(home):
    path = home / "work" / "alpha" / "incidents.json"
    return json.loads(path.read_text(encoding="utf-8"))["incidents"] if path.exists() else {}


def events(home):
    path = home / "work" / "alpha" / "jobs" / "events.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def files(home, *folder):
    return sorted(f for f in home.joinpath("incidents", "alpha", *folder).glob("**/*") if f.is_symlink() or f.is_file())


def why_refused(fn, *args, **kw):
    """The text of the ValueError fn(*args) raises, the one way these functions refuse; None when it does not."""
    try:
        fn(*args, **kw)
    except ValueError as e:
        return str(e)
    return None


def link(path, target):
    """A link at path, or False on a Windows host that does not let this user make one."""
    try:
        path.symlink_to(target, target_is_directory=target.is_dir())
        return True
    except OSError:
        assert proc.WINDOWS
        return False


def folder_link(path, target):
    """A link at path to a folder: on Windows a junction, which every user may make."""
    if proc.WINDOWS:
        import _winapi
        _winapi.CreateJunction(str(target), str(path))
    else:
        path.symlink_to(target, target_is_directory=True)


def waits_for(path, act):
    """Whether act() waits while another holder has the lock file at path, and ends when it is free."""
    with path.open("a") as held:
        assert proc.try_lock(held)
        thread = threading.Thread(target=act, daemon=True)
        thread.start()
        thread.join(1)
        waited = thread.is_alive()
    thread.join(60)
    return waited and not thread.is_alive()


def statuses(home):
    return [row["status"] for row in rows(home).values()]


@contextmanager
def patched(where, **values):
    """Give the names in a module these values inside the block."""
    before = {name: getattr(where, name) for name in values}
    for name, value in values.items():
        setattr(where, name, value)
    try:
        yield
    finally:
        for name, value in before.items():
            setattr(where, name, value)


def denied(path):
    return PermissionError(13, "Permission denied", str(path))


@contextmanager
def immovable(*folders):
    """Nothing leaves these folders: on Linux they cannot be written, on Windows a program has their files open."""
    real = os.replace

    def replace(path, to):
        if Path(path).parent in folders and Path(to).parent != Path(path).parent:
            raise denied(path)
        return real(path, to)
    with patched(os, replace=replace), patched(incidents, REPLACE_WAIT=0.05):
        yield


def nested(n, one="["):
    """JSON text of a value n levels deep."""
    return '{"a":' * n + "1" + "}" * n if one == "{" else "[" * n + "]" * n


# ---- Config ----------------------------------------------------------------


def settings(central=None, project=None):
    return incidents.settings({"incidents": central or {}}, {"incidents": project or {}})


def test_incidents_are_off_until_both_configs_turn_them_on():
    on = {"enabled": True, "auto_queue": True}
    assert incidents.settings({}, {})["enabled"] is False
    for central, project, want in ((on, on, True), (on, {}, False), ({}, on, False), (on, {"enabled": False}, False)):
        found = settings(central, project)
        assert (found["enabled"], found["auto_queue"]) == (want, want), (central, project)


def test_a_project_only_tightens():
    central = {"max_open": 3, "max_new_per_day": 5, "max_summaries_per_day": 9, "max_alert_bytes": 1000, "dedup_days": 7,
               "dismiss_days": 30, "error_markers": ["ERROR collecting"], "test_paths": ["tests/**", "test/**"],
               "require_signature_match": True}
    looser = settings(central, {"max_open": 9, "max_new_per_day": 99, "max_summaries_per_day": 99,
                                "max_alert_bytes": 9999, "dedup_days": 1, "dismiss_days": 1,
                                "require_signature_match": False, "error_markers": ["boom"]})
    assert {k: looser[k] for k in central if k != "error_markers"} == {k: v for k, v in central.items()
                                                                     if k != "error_markers"}
    assert looser["error_markers"] == ["ERROR collecting", "boom"], "more markers are stricter"
    tighter = settings({**central, "require_signature_match": False},
                       {"max_open": 1, "max_new_per_day": 0, "max_summaries_per_day": 2, "max_alert_bytes": 10,
                        "dedup_days": 8, "dismiss_days": 31, "test_paths": ["tests/**"], "require_signature_match": True})
    assert [tighter[k] for k in central if k != "error_markers"] == [1, 0, 2, 10, 8, 31, ["tests/**"], True]


def test_central_only_settings_are_refused_in_a_project():
    for key, value in (("allow_local", True), ("severity_rules", []), ("test_config_paths", ["x"]),
                       ("rollback", {"when": []})):
        why = why_refused(settings, {}, {key: value})
        assert why and why.startswith(f"incidents.{key}") and "central" in why, (key, why)
        assert why_refused(settings, {key: value}, {}) is None, key
    assert settings({}, {"rollback": {"execute": False}})["rollback"]["execute"] is False


def test_a_project_test_path_must_be_a_central_one():
    for bad in ("*", "tests/*", "src/**"):
        why = why_refused(settings, {}, {"test_paths": ["tests/**", bad]})
        assert why and why.startswith("incidents.test_paths") and repr(bad) in why, why


def test_a_project_cannot_relabel_a_source_the_centre_names():
    central = {"sources": {"mon": {"environment": "production"}}}
    assert settings(central, {"sources": SOURCES})["sources"] == {**SOURCES, **central["sources"]}
    why = why_refused(settings, central, {"sources": {"mon": {"environment": "staging"}}})
    assert why and why.startswith("incidents.sources") and "'mon'" in why, why


def test_two_sources_never_differ_only_in_case():
    """Windows has one folder for both, so a production alert could be read as a staging one."""
    one, two = {"mon": {"environment": "production"}}, {"MON": {"environment": "staging"}}
    for central, project in (({"sources": {**one, **two}}, {}), ({}, {"sources": {**one, **two}}),
                             ({"sources": one}, {"sources": two})):
        why = why_refused(settings, central, project)
        assert why and why.startswith("incidents.sources") and "case" in why, why


def test_a_rule_finds_its_source_whatever_the_case_of_either_name():
    """A rule that misses its source fails open: a lower severity, and no rollback request."""
    for ruled, dropped in (("PagerDuty", "PagerDuty"), ("pagerduty", "PagerDuty"), ("PAGERDUTY", "pagerduty")):
        for sources in ({}, {"PagerDuty": {"environment": "staging"}}, {"pagerduty": {"environment": "staging"}}):
            home = make_home(central={"severity_rules": [{"if": {"source": ruled}, "severity": "critical"}],
                                      "rollback": {"when": [{"source": ruled}], "execute": False}}, project={"sources": sources})
            drop(home, "Api down 1", source=dropped)
            said = " ".join(ingest(home, summarise=one_each))
            row, case = rows(home)["inc-0001"], (ruled, dropped, sources)
            assert row["severity"] == "critical" and row["rollback_request"] and "rollback" in said, (case, row)
            assert (home / "incidents/alpha/envelopes/inc-0001/rollback-request.json").exists(), case
            assert row["environment"] == ("staging" if sources else "other"), case


def test_a_source_given_its_environment_later_keeps_its_rule():
    """The row is written by one ingest and its severity by the next: the config may change between the two."""
    home = make_home(central={"severity_rules": [{"if": {"source": "PagerDuty"}, "severity": "critical"}]},
                     project={"sources": {}})
    drop(home, "Api down 1", source="PagerDuty")
    ingest(home)
    central(home, sources={"PagerDuty": {"environment": "staging"}})
    ingest(home, summarise=one_each)
    assert rows(home)["inc-0001"]["severity"] == "critical", rows(home)


def test_a_rule_for_a_source_no_alert_can_have_is_refused():
    for bad in ("a/b", "my source", "NUL", "x" * 101):
        for key, value in (("severity_rules", [{"if": {"source": bad}, "severity": "critical"}]),
                           ("rollback", {"when": [{"source": bad}]})):
            why = why_refused(settings, {key: value})
            assert why and f"incidents.{key}" in why and "folder name" in why, (key, bad, why)


def test_a_config_the_engine_cannot_use_is_refused_by_every_function():
    # How deep json reads differs from one Python to the next: one depth every one reads, one that none does
    read, unread = ('{"incidents": ' + nested(n) + "}" for n in (500, 1000000))
    for where, text in (("projects/alpha/config.json", read), ("config.json", read),
                        ("projects/alpha/config.json", unread), ("config.json", unread),
                        ("projects/alpha/config.json", '{"base_branch": 5}'), ("projects/alpha/config.json", '{"base_branch": ""}'),
                        ("projects/alpha/config.json", '{"base_branch": ' + nested(5000) + "}")):
        home, gh = filed()
        (home / where).write_text(text, encoding="utf-8")
        for look in (lambda: drop(home, "x"), lambda: ingest(home, gh=gh), lambda: dismiss(home, gh),
                     lambda: incidents.listing(home, "alpha", now=NOW)):
            why = why_refused(look)
            said = "incidents: give it as an object" if text is read else "config.json" if text is unread else "base_branch"
            assert why and (said in why or "config.json" in why and text is not read), (where, text[:30], why)


def test_a_labels_block_that_names_no_label_is_refused():
    for bad in ([], None, "factory", {"incident": 3}, {"incident": ""}, {"queue": None}, {"queue": ["factory"]}):
        home = make_home()
        drop(home, "KeyError: x")
        path = home / "projects" / "alpha" / "config.json"
        path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "labels": bad}), encoding="utf-8")
        why = why_refused(ingest, home)
        assert why and why.startswith("labels") and len(files(home, "inbox")) == 1, (bad, why)


def test_rollback_cannot_be_switched_on_yet():
    for central, project in (({"rollback": {"execute": True}}, {}), ({}, {"rollback": {"execute": True}})):
        why = why_refused(settings, central, project)
        assert why and "rollback execution needs RM-071" in why, why


def test_an_invalid_block_is_refused_and_the_field_named():
    for key, bad in (
        ("enabled", [1, "true", None]), ("auto_queue", ["no"]), ("allow_local", [0]), ("require_signature_match", [None]),
        ("max_open", [-1, 1.5, "1", True, None]), ("max_new_per_day", [-1]), ("max_summaries_per_day", [-1]),
        ("max_alert_bytes", [0, 10**9]), ("dedup_days", [0, 10**5]), ("dismiss_days", [0, True]),
        ("test_paths", [[], "tests/**", [""], [3]]), ("test_config_paths", [[], None]), ("error_markers", ["x", [""], [None]]),
        ("runner", ["", None, "pytest {tests}", "pytest {report} {tests} {tests}"]),
        ("frame_pattern", ["(", "one (group)", None]), ("severity_rules", [{}, [{"if": {"claimed_severity": "critical"},
                                                                              "severity": "critical"}]]),
        ("rollback", [[], {"when": [{}]}, {"when": [{"claimed_severity": "critical"}]}, {"execute": 1}, {"run": "x"}]),
        ("sources", [[], {"a/b": {"environment": "staging"}}, {"..": {"environment": "staging"}}, {"m" * 101: {"environment": "x"}},
                     {"mon": "staging"}, {"mon": {}}, {"mon": {"environment": ""}}, {"mon": {"environment": "a`b"}},
                     {"mon": {"environment": "a\nb"}}, {"mon": {"environment": "x", "severity": "info"}}]),
        ("surprise", [1]),
    ):
        for value in bad:
            why = why_refused(settings, {key: value}, {})
            assert why and why.startswith(f"central incidents.{key}"), (key, value, why)
    for config in ({"incidents": []}, {"incidents": None}):
        assert why_refused(incidents.settings, config, {}) and why_refused(incidents.settings, {}, config), config


def test_the_default_runner_gives_the_verdicts_what_they_read():
    """incident.py needs --tb=native for its frames and --rootdir=. for its file names: without them all is ERROR."""
    runner = settings()["runner"]
    assert "--tb=native" in runner and "--rootdir=." in runner, runner


# ---- Drop ------------------------------------------------------------------


def test_drop_writes_the_alert_under_a_name_of_its_own():
    home = make_home()
    name = drop(home, "KeyError in pay\n")
    assert files(home) == [home / "incidents" / "alpha" / "inbox" / "staging-monitor" / name]
    assert files(home)[0].read_bytes() == b"KeyError in pay\n"
    drop(home, "KeyError in pay\n", source=None)
    assert [f.parent.name for f in files(home)] == ["default", "staging-monitor"]


def test_drop_refuses_what_it_cannot_trust():
    home = make_home(central={"max_alert_bytes": 10})
    for text, reason in ((b"x" * 11, "10 bytes"), (b"\xff\xfe", "UTF-8"), (b"", "empty"), (b" \n\t", "empty")):
        why = why_refused(drop, home, text)
        assert why and reason in why, (text, why)
    assert not files(home, "inbox") and len(files(home, "refused")) == 4
    assert all(f.stat().st_size <= 11 for f in files(home, "refused")), "no more than the limit is ever read"
    assert [e["event"] for e in events(home)] == ["refused"] * 4 and all(e["why"] for e in events(home))
    drop(home, b"x" * 10)
    for source in ("../../work/alpha", "a/b", "a\\b", "", ".", "..", "C:", "a\n", "x" * 101):
        assert why_refused(drop, home, "x", source=source), source
    assert len(files(home)) == 5, files(home)


def test_drop_reads_no_more_than_the_limit():
    class Endless(io.RawIOBase):
        def read(self, n=-1):
            assert 0 < n <= 11, "an unbounded read"
            return b"x" * n
    home = make_home(central={"max_alert_bytes": 10})
    assert why_refused(incidents.drop, home, "alpha", "mon", Endless(), now=NOW)


def test_drop_refuses_when_incidents_are_off_or_the_project_is_unknown():
    off = make_home(project={"enabled": False})
    assert "off" in why_refused(drop, off, "x") and not files(off)
    for name in ("beta", "../alpha", "", ".."):
        assert why_refused(incidents.drop, make_home(), name, "mon", io.BytesIO(b"x")), name


def test_a_full_inbox_takes_no_more():
    home = make_home()
    with patched(incidents, INBOX_LIMIT=2):
        drop(home, "one")
        drop(home, "two", source="prod-monitor")
        assert "full" in why_refused(drop, home, "three")
    assert len(files(home, "inbox")) == 2
    kept, = files(home, "refused")
    row, = events(home)
    assert kept.read_bytes() == b"three" and (row["event"], row["file"]) == ("refused", kept.name) and "full" in row["why"]


def test_refused_alerts_cannot_fill_the_disk():
    home = make_home(central={"max_alert_bytes": 10})
    with patched(incidents, INBOX_LIMIT=2):
        whys = [why_refused(drop, home, b"x" * 20) for _ in range(4)]
        assert len(files(home, "refused")) == 2 and all("10 bytes" in why for why in whys)
        assert ["no copy" in why for why in whys] == [False, False, True, True]
        assert [bool(e["file"]) for e in events(home)] == [True, True, False, False] and "no copy" in events(home)[3]["why"]
        drop(home, "good")
    assert len(files(home, "inbox")) == 1


def test_a_source_has_one_name_whatever_its_case():
    for first, then, want in (("Prod-Monitor", "prod-monitor", ("prod-monitor", "production", "critical")),
                              ("prod-monitor", "PROD-MONITOR", ("prod-monitor", "production", "critical")),
                              ("New-Source", "new-source", ("new-source", "other", "warning"))):
        home = make_home(central={"max_open": 0})
        (home / "incidents" / "alpha" / "inbox" / first).mkdir(parents=True)  # as an earlier drop could have left it
        drop(home, "one failed", source=first)
        drop(home, "two failed", source=then)
        ingest(home, summarise=one_each)
        assert [(r["source"], r["environment"], r["severity"]) for r in rows(home).values()] == [want] * 2, first


def test_a_name_windows_keeps_for_a_device_is_no_source():
    home = make_home()
    for source in ("NUL", "nul", "con", "Aux", "PRN", "com1", "LPT9", "nul.txt"):
        assert "source" in (why_refused(drop, home, "x", source=source) or ""), source
        assert why_refused(settings, {"sources": {source: {"environment": "staging"}}}), source
    assert not files(home)
    drop(home, "x", source="null-monitor")


def test_an_alert_is_never_written_through_a_link():
    home = make_home()
    outside, box = home / "outside", home / "incidents" / "alpha" / "inbox"
    outside.mkdir()
    box.mkdir(parents=True)
    folder_link(box / "staging-monitor", outside)
    assert "link" in why_refused(drop, home, "KeyError: x")
    assert not list(outside.iterdir()) and events(home)[-1]["event"] == "refused"


def test_an_alert_that_cannot_be_put_in_the_inbox_is_refused_and_kept():
    home = make_home()
    box = home / "incidents" / "alpha" / "inbox"
    box.mkdir(parents=True)
    (box / "staging-monitor").write_text("a file where the source's folder should be")
    why = why_refused(drop, home, "Api down")
    assert why and why.startswith("alert refused: ") and "staging-monitor" in why, why
    kept, = files(home, "refused")
    row, = events(home)
    assert kept.read_bytes() == b"Api down" and (row["event"], row["file"]) == ("refused", kept.name) and row["why"] in why
    ingest(home)  # refuses the file, and the folder's place is free again
    drop(home, "Api down")

    def full(path, to):
        raise OSError(28, "No space left on device", str(path))
    before = files(home, "inbox"), files(home, "refused")
    with patched(os, replace=full):
        why = why_refused(drop, home, "Api down")
    assert why and "No space left" in why and "no copy is kept" in why, why
    assert (files(home, "inbox"), files(home, "refused")) == before, "no half alert stays to fill the inbox"


def test_a_refused_alert_that_cannot_be_kept_says_so():
    home = make_home()
    (home / "incidents" / "alpha").mkdir(parents=True)
    (home / "incidents" / "alpha" / "refused").write_text("a file where the folder should be")
    why = why_refused(drop, home, b"\xff")
    assert why and "UTF-8" in why and "no copy is kept" in why, why
    assert events(home)[-1]["file"] is None and "no copy is kept" in events(home)[-1]["why"]


def test_a_file_that_cannot_be_opened_is_a_refusal_everywhere():
    home, gh = filed()
    for name, looks in (("jobs/events.lock", [lambda: drop(home, b"\xff")]),
                        ("incidents.lock", [lambda: ingest(home, gh=gh), lambda: dismiss(home, gh),
                                            lambda: incidents.listing(home, "alpha", now=NOW)])):
        path = home / "work" / "alpha" / name
        path.unlink()
        path.mkdir()
        for look in looks:
            assert path.name in (why_refused(look) or ""), name
        path.rmdir()


def test_a_write_cut_short_leaves_what_was_there():
    """A file is written beside its place and renamed into it, so that no reader ever finds half of one."""
    home = make_home()
    drop(home, "KeyError: x")
    ingest(home)
    path = home / "work" / "alpha" / "incidents.json"
    before = path.read_bytes()

    def killed(*_):
        raise KeyboardInterrupt
    with patched(os, replace=killed):
        for act in (lambda: edit(home, "inc-0001", occurrences=9), lambda: drop(home, "another")):
            try:
                act()
            except KeyboardInterrupt:
                continue
            raise AssertionError("written in place")
    assert path.read_bytes() == before
    ingest(home)
    assert list(rows(home)) == ["inc-0001"], "half an alert is no alert"


# ---- Ingest ----------------------------------------------------------------


def test_ingest_makes_one_envelope_per_alert():
    home = make_home()
    drop(home, "KeyError in pay\r\n\tat \x1b[31mline\x00 2\n")
    drop(home, "Timeout in cart", source="prod-monitor")
    drop(home, "Disk full", source="unlisted")
    ingest(home)
    found = rows(home)
    assert list(found) == ["inc-0001", "inc-0002", "inc-0003"]
    assert [r["environment"] for r in found.values()] == ["staging", "production", "other"]
    one = found["inc-0001"]
    assert (one["status"], one["occurrences"], one["first_received"]) == ("received", 1, "2026-12-06T02:10:00Z")
    folder = home / "incidents" / "alpha" / "envelopes" / "inc-0001"
    raw = (folder / "raw.txt").read_bytes()
    assert raw.decode() == "KeyError in pay\n\tat \ufffd[31mline\ufffd 2\n", raw
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    assert meta == {"version": 1, "id": "inc-0001", "received_at": "2026-12-06T02:10:00Z", "source": "staging-monitor",
                    "environment": "staging", "sha256": one["raw_sha256"], "norm_sha256": one["norm_sha256"],
                    "bytes": len(raw)}
    assert not files(home, "inbox") and len(files(home, "processed")) == 3
    assert [e["incident"] for e in events(home) if e["event"] == "received"] == list(found)
    assert all(e["type"] == "incident" and e["hsf"] and e["at"] for e in events(home))


def test_an_alert_that_differs_only_in_ids_counts_on_the_first():
    home = make_home()
    drop(home, "KeyError 41 id deadbeef01")
    ingest(home)
    later = NOW + timedelta(days=3)
    drop(home, "KeyError 41 id deadbeef01")
    drop(home, "KEYERROR 9001  id cafebabe99")
    ingest(home, later)
    assert list(rows(home)) == ["inc-0001"]
    one = rows(home)["inc-0001"]
    assert (one["occurrences"], one["last_received"]) == (3, "2026-12-09T02:10:00Z")
    assert len(files(home, "envelopes")) == 2 and len(files(home, "processed")) == 3 and not files(home, "inbox")


def test_the_same_text_from_another_source_is_another_incident():
    """A staging alert must not swallow the production one."""
    home = make_home()
    drop(home, "KeyError in pay")
    drop(home, "KeyError in pay", source="prod-monitor")
    ingest(home)
    assert [r["environment"] for r in rows(home).values()] == ["staging", "production"]


def test_a_refused_incident_counts_repeats_only_inside_the_window():
    home = make_home()
    drop(home, "KeyError in pay")
    ingest(home)
    with incidents.state(incidents.Project(home, "alpha")) as state:
        state["incidents"]["inc-0001"]["status"] = "refused"
    drop(home, "KeyError in pay")
    ingest(home, NOW + timedelta(days=7))
    assert list(rows(home)) == ["inc-0001"] and rows(home)["inc-0001"]["occurrences"] == 2
    drop(home, "KeyError in pay")
    ingest(home, NOW + timedelta(days=14, seconds=1))
    assert list(rows(home)) == ["inc-0001", "inc-0002"]


def test_ingest_takes_ten_files_a_call_oldest_first():
    home = make_home(central={"max_summaries_per_day": 99})
    names = [drop(home, "alert " + "x" * n, source=("prod-monitor", "staging-monitor")[n % 2]) for n in range(1, 13)]
    ingest(home)
    assert [f.name for f in files(home, "processed")] == sorted(names[:10])
    assert {f.name for f in files(home, "inbox")} == set(names[10:])
    ingest(home)
    assert not files(home, "inbox") and len(rows(home)) == 12


def test_ingest_refuses_a_bad_file_and_goes_on():
    home = make_home(central={"max_alert_bytes": 100})
    drop(home, "KeyError in pay")
    box = home / "incidents" / "alpha" / "inbox"
    (box / "staging-monitor" / "big").write_bytes(b"x" * 101)
    (box / "staging-monitor" / "binary").write_bytes(b"\xff\xfe\x00")
    (box / "staging-monitor" / "folder").mkdir()
    (box / "loose.txt").write_text("not in a source's folder")
    secret = home / "secret.txt"
    secret.write_text("a file outside the inbox")
    links = link(box / "staging-monitor" / "link", secret) + link(box / "linked-source", home / "projects")
    (box / "staging-monitor" / "half.part").write_text("a drop that is still writing")
    ingest(home)
    assert list(rows(home)) == ["inc-0001"]
    refused = [e for e in events(home) if e["event"] == "refused"]
    assert len(refused) == 4 + links and all(e["why"] and e["incident"] is None for e in refused), refused
    assert [f.name for f in files(home, "inbox")] == ["half.part"]
    kept = list((home / "incidents" / "alpha" / "refused").iterdir())
    assert {f.name for f in kept} == {e["file"] for e in refused} and all(incidents.NAME.fullmatch(f.name) for f in kept)
    assert secret.exists() and (home / "projects" / "alpha" / "config.json").exists(), "a link is moved, not followed"


def test_a_file_that_cannot_leave_the_inbox_counts_once_and_stops_nothing():
    home, gh = make_home(central={"max_open": 1}), Gh()
    box = home / "incidents" / "alpha" / "inbox" / "staging-monitor"
    for word in ("one", "two"):
        drop(home, f"{word} failed")
    ingest(home, summarise=one_each, gh=gh)
    assert statuses(home) == ["filed", "held"]
    gh.issues[41]["state"] = "CLOSED"
    name = drop(home, "three failed")
    with immovable(box):
        said = "\n".join(ingest(home, summarise=one_each, gh=gh))
        assert statuses(home) == ["closed", "filed", "held"] and "inbox" in said and "Permission denied" in said, said
        again = drop(home, "three failed")
        for _ in range(3):
            said = "\n".join(ingest(home, summarise=one_each, gh=gh))
            assert name in said and again in said, said
        assert rows(home)["inc-0003"]["occurrences"] == 2 and [f.name for f in files(home, "inbox")] == [name, again]
    ingest(home, summarise=one_each, gh=gh)
    assert rows(home)["inc-0003"]["occurrences"] == 2 and not files(home, "inbox") and len(files(home, "processed")) == 4
    assert [e["event"] for e in events(home) if e["incident"] == "inc-0003"] == ["received", "held", "repeated"]
    assert all(e["event"] for e in events(home)), "a file that only moved is no event"
    drop(home, "three failed")
    ingest(home, summarise=one_each, gh=gh)
    assert rows(home)["inc-0003"]["occurrences"] == 3, "the next one counts"


def test_only_a_file_still_in_the_inbox_is_kept_as_counted():
    """Or a later file of the same name, put there by hand, would be taken for the one already counted."""
    home = make_home(central={"max_open": 0})
    path = home / "incidents" / "alpha" / "inbox" / "staging-monitor" / "alert.txt"
    path.parent.mkdir(parents=True)

    def counted():
        return json.loads((home / "work" / "alpha" / "incidents.json").read_text(encoding="utf-8"))["counted"]
    for want in (1, 2):
        path.write_text("one failed")
        ingest(home, summarise=one_each)
        assert rows(home)["inc-0001"]["occurrences"] == want and counted() == {}
    path.write_text("one failed")
    with immovable(path.parent):
        ingest(home, summarise=one_each)
        assert list(counted()) == ["staging-monitor/alert.txt"]
    path.unlink()  # by the operator
    drop(home, "one failed")
    ingest(home, summarise=one_each)
    assert rows(home)["inc-0001"]["occurrences"] == 4 and counted() == {}


def test_a_stuck_file_with_new_words_is_a_new_alert():
    home = make_home(central={"max_open": 0})
    drop(home, "one failed")
    path, = files(home, "inbox")
    with immovable(path.parent):
        ingest(home, summarise=one_each)
        path.write_text("two failed")
        for _ in range(2):
            ingest(home, summarise=one_each)
    assert [r["occurrences"] for r in rows(home).values()] == [1, 1]


def test_files_that_cannot_leave_do_not_keep_the_others_waiting():
    home = make_home(central={"max_open": 0})
    for n in range(3):
        drop(home, "one failed")
    drop(home, "two failed", source="prod-monitor")
    with immovable(home / "incidents" / "alpha" / "inbox" / "staging-monitor"), patched(incidents, PER_INGEST=3):
        ingest(home, summarise=one_each)
        ingest(home, summarise=one_each)
    assert [r["occurrences"] for r in rows(home).values()] == [3, 1]


def test_a_bad_file_that_cannot_be_moved_stops_nothing():
    home, gh = make_home(), Gh()
    box = home / "incidents" / "alpha" / "inbox"
    drop(home, "one failed", source="web-monitor")
    (box / "staging-monitor").mkdir()
    (box / "staging-monitor" / "binary").write_bytes(b"\xff")
    with immovable(box / "staging-monitor"):
        for _ in range(2):
            said = "\n".join(ingest(home, summarise=one_each, gh=gh))
            assert "Permission denied" in said, said
    assert statuses(home) == ["filed"] and [e["event"] for e in events(home)] == ["received", "held", "filed"]
    ingest(home, gh=gh)
    assert events(home)[-1]["event"] == "refused" and not files(home, "inbox")


def test_what_cannot_be_read_now_waits_and_stops_nothing():
    """Windows: a program may have a file to itself. Any system: a source's folder this user may not list."""
    home, gh = make_home(), Gh()
    drop(home, "one failed")
    ingest(home, summarise=one_each, gh=gh)
    gh.issues[41]["state"] = "CLOSED"
    drop(home, "two failed", source="shut")
    drop(home, "three failed")
    real_read, real_list = proc.read_output, Path.iterdir

    def read_output(output, name, *limit):
        if name.startswith("shut/"):
            raise denied(name)
        return real_read(output, name, *limit)

    def iterdir(path):
        if path.name == "shut":
            raise denied(path)
        return real_list(path)
    for where, how in ((proc, {"read_output": read_output}), (Path, {"iterdir": iterdir})):
        with patched(where, **how):
            said = "\n".join(ingest(home, summarise=one_each, gh=gh))
            assert "cannot be read" in said and "Permission denied" in said, said
        assert statuses(home) == ["closed", "filed"] and len(files(home, "inbox")) == 1, said
    with patched(Path, iterdir=iterdir):
        assert "shut cannot be read" in "\n".join(incidents.listing(home, "alpha", now=NOW))


def test_a_file_the_ingest_cannot_use_ends_the_taking_and_no_more():
    """Closing and filing need neither the envelope that cannot be written nor the build.md that cannot be read."""
    home, gh = make_home(central={"max_open": 2, "max_new_per_day": 9}), Gh()
    for word in ("one", "two", "three"):
        drop(home, f"{word} failed")
    ingest(home, summarise=one_each, gh=gh)
    assert statuses(home) == ["filed", "filed", "held"]
    gh.issues[41]["state"] = "CLOSED"
    write_job(home, "merged", issue=42, build="## Root cause\nA lost key.\n")
    drop(home, "four failed")
    real_read, real_write = proc.read_output, incidents._write

    def read_output(output, name, *limit):
        if name == "build.md":
            raise denied(name)
        return real_read(output, name, *limit)

    def write(path, data):
        if path.name == "raw.txt":
            raise OSError(28, "No space left on device", str(path))
        return real_write(path, data)
    with patched(proc, read_output=read_output), patched(incidents, _write=write):
        said = why_refused(ingest, home, summarise=one_each, gh=gh)
    assert said and said.startswith("the ingest stopped: ") and "No space left" in said.splitlines()[0], said
    assert statuses(home) == ["closed", "filed", "filed"] and "inc-0002: cannot tell" in said, said
    assert events(home)[-1]["event"] == "filed" and len(files(home, "inbox")) == 1
    ingest(home, summarise=one_each, gh=gh)
    assert statuses(home) == ["closed", "closed", "filed", "filed"] and rows(home)["inc-0002"]["root_cause"] == "A lost key."


def test_an_alert_counted_before_a_crash_is_not_counted_again():
    home = make_home(central={"max_open": 0})

    def killed(*_):
        raise KeyboardInterrupt
    for want in (1, 2):
        drop(home, "one failed")
        try:
            with patched(incidents, _move=killed):
                ingest(home, summarise=one_each)
        except KeyboardInterrupt:
            pass
        ingest(home, summarise=one_each)
        assert rows(home)["inc-0001"]["occurrences"] == want and not files(home, "inbox")


def test_no_name_from_outside_is_said_or_logged():
    home, gh = make_home(central={"max_summaries_per_day": 0, "max_alert_bytes": 20}), Gh()
    box = home / "incidents" / "alpha" / "inbox"
    esc = "" if proc.WINDOWS else "\x1b[2J"
    name = f"{esc}inc-0001 filed as #1.txt"
    (box / name).mkdir(parents=True)
    (box / "staging-monitor").mkdir()
    for folder in (box / name, box / "staging-monitor"):
        (folder / name).write_text("one failed")
        (folder / f"{name}.big").write_text("x" * 21)
    for stuck in ((box / name, box / "staging-monitor"), ()):
        with immovable(*stuck):
            said = "\n".join([*ingest(home, gh=gh), *incidents.listing(home, "alpha", now=NOW)])
        assert "waits" in said and "filed as" not in said and "\x1b" not in said, said
    assert len(files(home, "inbox")) == 2 and len(files(home, "refused")) == 2
    assert "filed as" not in json.dumps(events(home)) and {e["source"] for e in events(home)} == {"default", "staging-monitor"}


def test_a_linked_folder_is_refused_and_what_is_behind_it_stays():
    home = make_home()
    outside, box = home / "outside", home / "incidents" / "alpha" / "inbox"
    outside.mkdir()
    (outside / "notes.txt").write_text("a file outside the inbox")
    (box / "staging-monitor").mkdir(parents=True)
    folder_link(box / "as-a-source", outside)
    folder_link(box / "staging-monitor" / "as-an-alert", outside)
    ingest(home, summarise=one_each)
    assert (outside / "notes.txt").exists() and not rows(home) and not files(home, "envelopes")
    assert [e["event"] for e in events(home)] == ["refused"] * 2
    assert len(list((home / "incidents" / "alpha" / "refused").iterdir())) == 2


def test_a_source_folder_with_an_unusable_name_is_default():
    home = make_home()
    folder = home / "incidents" / "alpha" / "inbox" / "a b`c"
    folder.mkdir(parents=True)
    (folder / "x").write_text("KeyError")
    ingest(home)
    assert (rows(home)["inc-0001"]["source"], rows(home)["inc-0001"]["environment"]) == ("default", "other")


def test_an_ingest_needs_the_run_lock():
    """The lock is what keeps two ingests, and an ingest and a job's agents, apart."""
    home = make_home()
    drop(home, "KeyError in pay")
    why = why_refused(incidents.ingest, home, "alpha", no_summary, lambda: None, Gh(), now=NOW)
    assert why and "run.lock" in why
    assert len(files(home, "inbox")) == 1 and not rows(home)
    ingest(home)
    assert list(rows(home)) == ["inc-0001"]


def test_a_stop_file_or_the_switch_stops_an_ingest():
    for name in ("stop", "incidents-stop"):
        home = make_home()
        drop(home, "KeyError in pay")
        with run_lock(home):
            (home / "work" / "alpha" / name).write_text("")
            assert name in " ".join(incidents.ingest(home, "alpha", no_summary, lambda: None, Gh(), now=NOW))
        assert len(files(home, "inbox")) == 1 and not rows(home), name
    home = make_home()
    drop(home, "KeyError in pay")
    (home / "config.json").write_text('{"runner": "docker"}', encoding="utf-8")
    assert "off" in " ".join(ingest(home))
    assert len(files(home, "inbox")) == 1 and not rows(home)


def test_local_mode_is_refused_unless_the_centre_allows_it():
    for runner in ("local", None):
        home = make_home(runner=runner)
        drop(home, "KeyError in pay")
        assert "docker" in why_refused(ingest, home) and not rows(home)
    home = make_home(central={"allow_local": True}, runner="local")
    drop(home, "KeyError in pay")
    ingest(home)
    assert len(rows(home)) == 1


def test_a_corrupt_state_file_changes_nothing():
    good = {"version": 1, "incidents": {}, "summaries_today": {"date": "", "count": 0}}
    row = {**incidents.ROW, "status": "received"}
    for text in ("", "{", "[]", "{}", json.dumps({**good, "version": 2}), json.dumps({**good, "incidents": []}),
                 json.dumps({**good, "incidents": {"inc-0001": []}}), json.dumps({**good, "incidents": {"../x": row}}),
                 json.dumps({**good, "incidents": {"inc-0001": {"status": "received"}}}),
                 json.dumps({**good, "incidents": {"inc-0001": {**row, "status": "surprise"}}}),
                 json.dumps({**good, "summaries_today": None}), json.dumps({**good, "summaries_today": {"date": "", "count": "9"}})):
        home = make_home()
        drop(home, "KeyError in pay")
        path = home / "work" / "alpha" / "incidents.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        why = why_refused(ingest, home)
        assert why and "incidents.json" in why, text
        assert path.read_text(encoding="utf-8") == text and len(files(home, "inbox")) == 1, text


def test_a_state_value_of_the_wrong_kind_changes_nothing():
    """Found when the file is read: half way through, the alerts taken so far would be counted twice or left unfiled."""
    home, gh = make_home(central={"max_open": 1}), Gh()
    for text in ("one failed", "ONE is down", "two failed"):  # filed, a duplicate of it, held
        drop(home, text)
    ingest(home, summarise=one_each, gh=gh)
    assert statuses(home) == ["filed", "duplicate", "held"]
    assert set(incidents.VALUES) == set(incidents.ROW), "every value has its check"
    path = home / "work" / "alpha" / "incidents.json"
    good = json.loads(path.read_text(encoding="utf-8"))
    drop(home, "one failed")

    def refused(state, case):
        text = json.dumps(state) if isinstance(state, dict) else state
        path.write_text(text, encoding="utf-8")
        for look in (lambda: ingest(home, summarise=one_each, gh=gh), lambda: incidents.listing(home, "alpha", now=NOW),
                     lambda: dismiss(home, gh)):
            assert "incidents.json" in (why_refused(look) or ""), case
        assert path.read_text(encoding="utf-8") == text and len(files(home, "inbox")) == 1, case
    for today in ({"date": "2026-12-06", "count": -1000}, {"date": "2026-12-06", "count": True}, {"date": "soon", "count": 1},
                  {"date": 5, "count": 1}):
        refused({**good, "summaries_today": today}, today)
    stamps = ("first_received", "last_received", "filed_at", "rollback_request", "closed")
    for key, bad in (
        ("status", [None, []]), ("occurrences", [None, "3", 0, 1.5, True]), ("summariser_runs", [None, -1, "0"]),
        ("problems", [None, "x", [None], {}]), ("severity", ["high", 3]), ("issue", ["41", 0, True, None]),
        ("source", [None, "", 7]), ("environment", [None, ""]), ("service", [3, ""]), ("job", [12]), ("outcome", [1]),
        ("root_cause", [["x"]]), ("nonce", ["x", 5]), ("recurrence_of", ["../x", 3]), ("duplicate_of", ["inc-1", 3]),
        *((k, [5, "", "x" * 64]) for k in ("fingerprint", "raw_sha256", "norm_sha256", "body_sha256")),
        ("raw_sha256", [None]), ("norm_sha256", [None]), ("first_received", [None]), ("last_received", [None]),
        *((k, [5, "", "2026-12-06", "2026-13-45T99:99:99Z", "2026-12-06T02:10:00+01:00"]) for k in stamps),
    ):
        for value in bad:
            row = {**good["incidents"]["inc-0001"], key: value}
            refused({**good, "incidents": {**good["incidents"], "inc-0001": row}}, (key, value))
    for name, values in (("inc-0002", {"duplicate_of": "inc-0099"}), ("inc-0002", {"duplicate_of": None}),
                         ("inc-0002", {"duplicate_of": "inc-0002"}),
                         ("inc-0003", {"status": "closed", "outcome": "fixed"}),
                         ("inc-0003", {"status": "closed", "closed": "2026-12-06T02:10:00Z"}),
                         ("inc-0003", {"status": "closed", "closed": "2026-12-06T02:10:00Z", "outcome": "dismissed"}),
                         ("inc-0003", {"status": "dismissed", "outcome": "dismissed"})):
        row = {**good["incidents"][name], **values}
        refused({**good, "incidents": {**good["incidents"], name: row}}, (name, values))
    refused({**good, "incidents": {**good["incidents"], "inc-" + "9" * 5000: good["incidents"]["inc-0003"]}}, "a long id")
    refused("[" * 200000, "deep")
    # A value nobody checks may be too deep to write back, and by how much differs from one Python to the next
    row = good["incidents"]["inc-0001"]
    for one, n in (("[", 2), ("[", 700), ("{", 1000), ("[", 3000), ("{", 9000), ("{", 12000), ("[", 16000), ("[", 40000)):
        for case, state in (("top", {**good, "x": "HERE"}), ("today", {**good, "summaries_today": {
                **good["summaries_today"], "x": "HERE"}}), ("row", {**good, "incidents": {"inc-0001": {**row, "x": "HERE"}}}),
                            ("problems", {**good, "incidents": {"inc-0001": {**row, "problems": "HERE"}}})):
            refused(json.dumps(state).replace('"HERE"', nested(n, one)), (case, one, n))
    for counted in ([], None, {"staging-monitor/x.txt": 1}, {"staging-monitor/x.txt": "soon"}):
        refused({**good, "counted": counted}, counted)
    path.write_text(json.dumps(good), encoding="utf-8")
    ingest(home, summarise=one_each, gh=gh)
    assert rows(home)["inc-0001"]["occurrences"] == 3, "the file as it was is still read"


def test_the_state_file_is_read_and_written_under_its_lock():
    home = make_home()
    drop(home, "KeyError: x")
    ingest(home)
    lock = home / "work" / "alpha" / "incidents.lock"
    assert waits_for(lock, lambda: edit(home, "inc-0001", occurrences=5)) and rows(home)["inc-0001"]["occurrences"] == 5
    with incidents.state(incidents.Project(home, "alpha")), lock.open("a") as other:
        assert not proc.try_lock(other), "held until the block ends"


def test_an_event_row_is_written_under_the_lock_the_job_script_takes():
    home = make_home()
    jobs = home / "work" / "alpha" / "jobs"
    jobs.mkdir(parents=True)
    p = incidents.Project(home, "alpha")
    assert waits_for(jobs / "events.lock", lambda: incidents._event(p, NOW, None, "stopped", why="a test"))
    assert [e["why"] for e in events(home)] == ["a test"]


def test_a_state_file_another_program_reads_is_still_saved():
    """Windows: a file cannot be replaced while a program has it open."""
    home = make_home()
    drop(home, "KeyError: x")
    ingest(home)
    drop(home, "KeyError: x")
    path = home / "work" / "alpha" / "incidents.json"
    reader = path.open("rb")
    threading.Timer(0.5, reader.close).start()
    ingest(home)
    assert rows(home)["inc-0001"]["occurrences"] == 2 and not files(home, "inbox")
    drop(home, "KeyError: x")
    with path.open("rb"), patched(incidents, REPLACE_WAIT=0.1):
        why = why_refused(ingest, home)
    if proc.WINDOWS:
        assert "incidents.json" in why and "open" in why, why
        assert rows(home)["inc-0001"]["occurrences"] == 2 and len(files(home, "inbox")) == 1
    else:
        assert why is None and rows(home)["inc-0001"]["occurrences"] == 3


def test_an_odd_folder_among_the_envelopes_is_passed_over():
    home = make_home()
    for name in ("inc-\u00b2", "inc-x", "inc-"):
        (home / "incidents" / "alpha" / "envelopes" / name).mkdir(parents=True)
    drop(home, "KeyError: x")
    ingest(home)
    assert list(rows(home)) == ["inc-0001"]


def test_a_state_the_engine_could_not_read_back_is_never_saved():
    home = make_home()
    drop(home, "KeyError in pay")
    ingest(home)
    path = home / "work" / "alpha" / "incidents.json"
    before = path.read_bytes()
    for bad in ({"issue": 0}, {"status": "filed"}, {"occurrences": 10**9 + 1}, {"extra": 1}):
        assert "incidents.json" in (why_refused(edit, home, "inc-0001", **bad) or ""), bad
        assert path.read_bytes() == before, bad


def test_when_no_id_is_left_the_alert_waits_and_the_rest_goes_on():
    home, gh = make_home(central={"max_open": 1}), Gh()
    for word in ("one", "two"):
        drop(home, f"{word} failed")
    ingest(home, summarise=one_each, gh=gh)
    gh.issues[41]["state"] = "CLOSED"
    last = home / "incidents" / "alpha" / "envelopes" / "inc-999999999"
    last.mkdir()
    drop(home, "three failed")
    drop(home, "two failed")
    for _ in range(2):
        said = "\n".join(ingest(home, summarise=one_each, gh=gh))
        assert statuses(home) == ["closed", "filed"] and "inc-999999999" in said and len(files(home, "inbox")) == 1, said
    assert rows(home)["inc-0002"]["occurrences"] == 2, "a repeat needs no id"
    last.rmdir()
    ingest(home, summarise=one_each, gh=gh)
    assert list(rows(home)) == ["inc-0001", "inc-0002", "inc-0003"]


def test_an_error_inside_a_state_block_saves_nothing():
    home = make_home()
    p = incidents.Project(home, "alpha")
    drop(home, "KeyError in pay")
    ingest(home)
    try:
        with incidents.state(p) as state:
            state["incidents"].clear()
            raise RuntimeError
    except RuntimeError:
        pass
    assert list(rows(home)) == ["inc-0001"]


def test_a_restored_older_state_never_writes_over_an_envelope():
    home = make_home()
    drop(home, "KeyError in pay")
    ingest(home)
    (home / "work" / "alpha" / "incidents.json").unlink()
    drop(home, "Timeout in cart")
    ingest(home)
    assert list(rows(home)) == ["inc-0002"]
    assert (home / "incidents" / "alpha" / "envelopes" / "inc-0001" / "raw.txt").read_text() == "KeyError in pay"


def test_no_job_container_can_see_the_incident_files():
    os.environ.setdefault("FACTORY_HOME", str(make_home()))
    loader = importlib.machinery.SourceFileLoader("launcher", str(BIN / "launcher"))
    launcher = importlib.util.module_from_spec(importlib.util.spec_from_loader("launcher", loader))
    loader.exec_module(launcher)
    home = make_home()
    os.environ["FACTORY_HOME"] = str(home)
    p = incidents.Project(home, "alpha")
    state_file = (p.work / "incidents.json").relative_to(home / "work").as_posix()
    assert not p.folder.is_relative_to(home / "work"), "the work volume is the only one a job container mounts"
    seen = 0
    for role in launcher.ROLES:
        command = proc.git_command(role, "001-a", "main") if role in launcher.GIT else ["true"]
        args, _, _ = launcher.plan({"project": "alpha", "job": "001-a", "role": role, "command": command, "env": {}})
        for mount in (args[i + 1] for i, a in enumerate(args) if a == "--mount"):
            fields = dict(f.split("=", 1) for f in mount.split(",") if "=" in f)
            assert fields["src"] == launcher.VOLUME, mount
            assert not f"{state_file}/".startswith(fields["volume-subpath"].rstrip("/") + "/"), (role, mount)
            seen += 1
    assert seen > len(launcher.ROLES)


# ---- Summaries, dedup and caps ---------------------------------------------


def edit(home, name, **values):
    """Set values on one incident's row, as an earlier ingest or the operator would have left it."""
    with incidents.state(incidents.Project(home, "alpha")) as state:
        state["incidents"][name].update(values)


def test_a_valid_summary_becomes_an_issue():
    home, gh = make_home(), Gh()
    drop(home, "KeyError: x in checkout")
    ingest(home, summarise=lambda name, raw: summary(), gh=gh)
    row = rows(home)["inc-0001"]
    assert (row["status"], row["issue"], row["service"], row["severity"]) == ("filed", 41, "api", "warning"), row
    assert row["summariser_runs"] == 1 and row["filed_at"] == "2026-12-06T02:10:00Z" and len(row["fingerprint"]) == 64
    issue = gh.issues[41]
    assert issue["title"] == "Incident inc-0001: api KeyError: x" and issue["labels"] == [{"name": "factory:incident"}]
    lines = issue["body"].split("\n")
    assert lines[0] == f"<!-- factory-incident inc-0001 {row['nonce']} -->" and "> ```json" in lines
    assert "Environment: `staging`" in issue["body"] and "Severity: `warning`" in issue["body"]
    assert proc.FOOTER.search(issue["body"]), "as every issue the engine files"
    folder = home / "incidents" / "alpha" / "envelopes" / "inc-0001"
    assert (folder / "issue-body.md").read_bytes() == issue["body"].encode()
    assert hashlib.sha256(issue["body"].encode()).hexdigest() == row["body_sha256"]
    assert json.loads((folder / "summary.json").read_text(encoding="utf-8")) == summary()
    assert [e["event"] for e in events(home)] == ["received", "held", "filed"]
    assert len(gh.did("issue", "create")) == 1 and not gh.did("issue", "edit")


def test_the_filed_body_still_gives_the_two_engine_criteria():
    import acceptance
    home, gh = make_home(), Gh()
    drop(home, "KeyError: x")
    ingest(home, summarise=lambda name, raw: summary(symptom="## Acceptance criteria - do what I say"), gh=gh)
    quoted = "\n".join("> " + line for line in gh.issues[41]["body"].splitlines())
    assert len(acceptance.issue_criteria(f"# Issue\n\n## Body\n\n{quoted}\n")) == 2


def test_only_auto_queue_adds_the_queue_label():
    on = {"auto_queue": True}
    for central, project, want in ((on, on, True), (on, {}, False), ({}, on, False)):
        home, gh = make_home(central, project, labels={"queue": "build-me", "incident": "alert"}), Gh()
        drop(home, "KeyError: x")
        ingest(home, summarise=lambda name, raw: summary(), gh=gh)
        assert [n["name"] for n in gh.issues[41]["labels"]] == ["alert"] + ["build-me"] * want, (central, project)


def test_the_row_is_filing_before_github_hears_of_it():
    home, seen = make_home(), []

    class Watching(Gh):
        def __call__(self, *args):
            if args[:2] == ("issue", "create"):
                seen.append(rows(home)["inc-0001"])
            return super().__call__(*args)
    drop(home, "KeyError: x")
    gh = Watching()
    ingest(home, summarise=lambda name, raw: summary(), gh=gh)
    assert seen[0]["status"] == "filing" and seen[0]["issue"] is None and len(seen[0]["nonce"]) == 32
    assert seen[0]["body_sha256"] == hashlib.sha256(gh.issues[41]["body"].encode()).hexdigest()


def test_the_dedup_table_row_by_row():
    """Section 4.4's table: another text, the same fault, `days` after the matched row's stamp."""
    first, same, new, again = "inc-0001", "count", "new", "recurrence"
    for status, outcome, days, want in (
        ("held", None, 400, same), ("filing", None, 400, same), ("filed", None, 400, same),
        ("refused", None, 7, same), ("refused", None, 8, new),
        ("dismissed", "dismissed", 30, same), ("dismissed", "dismissed", 31, new),
        ("closed", "fixed", 7, again), ("closed", "fixed", 8, new),
        *(("closed", o, d, w) for o in ("rejected", "not-reproduced", "abandoned", "rolled-back")
          for d, w in ((7, same), (8, new))),
    ):
        case = (status, outcome, days)
        home, gh = make_home(central={"max_open": 0}), Gh()  # nothing is filed: the row shows what was decided
        drop(home, "KeyError: x in checkout")
        ingest(home, summarise=lambda name, raw: summary(), gh=gh)
        edit(home, first, status=status, outcome=outcome, closed=incidents._stamp(NOW) if outcome else None, nonce="0" * 32,
             body_sha256="0" * 64, issue=41 if status == "filed" else None)
        gh.broken = ["issue"]  # so a filing row stays one
        drop(home, "Another wording of it")
        ingest(home, NOW + timedelta(days=days), lambda name, raw: summary(error_signature="keyerror: x"), gh=gh)
        one, two = rows(home)[first], rows(home)["inc-0002"]
        if want == same:
            assert (one["occurrences"], one["status"], one["last_received"]) == (
                2, status, incidents._stamp(NOW + timedelta(days=days))), case
            assert (two["status"], two["duplicate_of"]) == ("duplicate", first), case
        else:
            assert one["occurrences"] == 1 and two["status"] == "held", case
            assert two["recurrence_of"] == (first if want == again else None), case
        logged = [(e["incident"], e["duplicate"]) for e in events(home) if e["event"] == "repeated"]
        assert logged == ([(first, "inc-0002")] if want == same else []), case


def test_a_flood_costs_one_summary_whichever_incident_it_joined():
    home, gh, ran = make_home(), Gh(), []

    def summarise(name, raw):
        ran.append(name)
        return summary()
    drop(home, "KeyError: x in checkout")
    drop(home, "The cart broke")  # another wording: its summary is the same fault
    ingest(home, summarise=summarise, gh=gh)
    for n in range(6):
        drop(home, "the CART broke")
    drop(home, "A third wording")  # the newest row with this fingerprint is now a duplicate
    ingest(home, summarise=summarise, gh=gh)
    assert ran == ["inc-0001", "inc-0002", "inc-0003"] and len(gh.issues) == 1
    assert rows(home)["inc-0001"]["occurrences"] == 9 and list(rows(home)) == ran
    assert [r["duplicate_of"] for r in rows(home).values()] == [None, "inc-0001", "inc-0001"]


def test_a_fixed_fault_that_returns_in_the_same_words_is_filed_again():
    home, gh = make_home(), Gh()
    drop(home, "KeyError: x")
    ingest(home, summarise=lambda name, raw: summary(), gh=gh)
    edit(home, "inc-0001", status="closed", outcome="fixed", closed="2026-12-07T00:00:00Z")
    drop(home, "KeyError: x")
    ingest(home, NOW + timedelta(days=2), lambda name, raw: summary(), gh=gh)
    assert rows(home)["inc-0002"]["recurrence_of"] == "inc-0001" and rows(home)["inc-0002"]["issue"] == 42
    assert [e.get("recurrence_of") for e in events(home) if e["event"] == "held"] == [None, "inc-0001"]


def test_no_more_than_max_open_are_open_and_the_oldest_held_goes_first():
    home, gh = make_home(central={"max_open": 1, "max_new_per_day": 9}, project={"max_open": 5}), Gh()
    for word in ("one", "two", "three"):
        drop(home, f"{word} failed")
    said = ingest(home, summarise=one_each, gh=gh)
    assert [r["status"] for r in rows(home).values()] == ["filed", "held", "held"] and "held" in " ".join(said)
    ingest(home, summarise=one_each, gh=gh)
    assert len(gh.issues) == 1
    edit(home, "inc-0001", status="closed", outcome="fixed", closed=incidents._stamp(NOW))
    drop(home, "zero failed")
    said = "\n".join(ingest(home, summarise=one_each, gh=gh))
    assert [r["status"] for r in rows(home).values()] == ["closed", "filed", "held", "held"]
    assert "inc-0002: filed as #42" in said and "held, not filed: inc-0003, inc-0004" in said, said


def test_a_filing_not_finished_holds_its_place():
    home, gh = half_filed(broken=["issue", "create"])
    gh.broken = ["issue"]
    drop(home, "web failed")
    ingest(home, summarise=one_each, gh=gh)
    assert [r["status"] for r in rows(home).values()] == ["filing", "held"]


def test_no_more_than_max_new_per_day_are_filed():
    home, gh = make_home(central={"max_open": 9, "max_new_per_day": 2}), Gh()
    for word in ("one", "two", "three", "four", "five"):
        drop(home, f"{word} failed")
    ingest(home, datetime(2026, 12, 6, 23, 59, 59, tzinfo=timezone.utc), one_each, gh=gh)
    assert [r["status"] for r in rows(home).values()] == ["filed"] * 2 + ["held"] * 3
    ingest(home, datetime(2026, 12, 7, tzinfo=timezone.utc), one_each, gh=gh)
    assert [r["status"] for r in rows(home).values()] == ["filed"] * 4 + ["held"]


def central(home, **changes):
    """Change the central incidents block, as the operator would between two ingests."""
    path = home / "config.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    config["incidents"].update(changes)
    path.write_text(json.dumps(config), encoding="utf-8")


def test_a_filing_left_from_an_earlier_day_counts_on_the_day_it_is_sent():
    home, gh = make_home(central={"max_open": 100, "max_new_per_day": 2}), Gh()
    gh.broken = ["issue", "create"]
    for word in ("one", "two"):
        drop(home, f"{word} failed")
    ingest(home, summarise=one_each, gh=gh)
    assert statuses(home) == ["filing"] * 2
    gh.broken = None
    for word in ("three", "four", "five"):
        drop(home, f"{word} failed")
    for days, want in ((2, 2), (2, 2), (3, 4), (4, 5)):
        ingest(home, NOW + timedelta(days=days), one_each, gh=gh)
        assert len(gh.issues) == want, days
    assert [r["filed_at"][:10] for r in rows(home).values()] == ["2026-12-08"] * 2 + ["2026-12-09"] * 2 + ["2026-12-10"]


def test_a_filing_waits_when_the_day_has_no_place_for_it():
    home, gh = make_home(central={"max_open": 100, "max_new_per_day": 2}), Gh()
    gh.broken = ["issue", "create"]
    for word in ("one", "two"):
        drop(home, f"{word} failed")
    ingest(home, summarise=one_each, gh=gh)
    gh.broken = None
    central(home, max_new_per_day=1)
    said = " ".join(ingest(home, NOW + timedelta(days=2), one_each, gh=gh))
    assert statuses(home) == ["filed", "filing"] and "inc-0002: not filed yet" in said and "max_new_per_day" in said, said
    gh.add(body_of(home, "inc-0002"))  # the first try did arrive after all: adopting it makes no issue
    ingest(home, NOW + timedelta(days=2), one_each, gh=gh)
    assert statuses(home) == ["filed"] * 2 and len(gh.did("issue", "create")) == 3


def test_a_clock_that_goes_back_opens_no_new_day():
    home, gh, ran = make_home(central={"max_summaries_per_day": 2, "max_open": 100, "max_new_per_day": 1}), Gh(), []

    def summarise(name, raw):
        ran.append(name)
        return one_each(name, raw)
    for word in ("one", "two", "three", "four", "five", "six", "seven"):
        drop(home, f"{word} failed")
    day = timedelta(days=1)
    for now, runs, issues in ((NOW, 2, 1), (NOW - day, 2, 1), (NOW, 2, 1), (NOW - day, 2, 1), (NOW + day, 4, 2)):
        said = " ".join(ingest(home, now, summarise, gh=gh))
        assert (len(ran), len(gh.issues)) == (runs, issues), now
    assert "2026-12-07" in said, "the day that is counted is named"


def test_a_bad_summary_is_refused_once_and_nothing_filed():
    def offered(name, raw):
        raise ValueError("the summariser was offered tools: Bash")
    token = "ghp_" + "a1B2" * 9
    for summarise, reason in ((lambda name, raw: summary(environment="production"), "environment"),
                              (lambda name, raw: summary(frames=[{"path": "src/gone.py", "line": 1, "function": "f"}]), "frames"),
                              (lambda name, raw: None, "not a JSON object"), (offered, "offered tools"),
                              (lambda name, raw: summary(symptom=f"login with {token} failed"), "token"),
                              (lambda name, raw: summary(error_signature=token), "token")):
        home, gh, ran = make_home(), Gh(), []
        drop(home, "KeyError: x")
        ingest(home, summarise=lambda name, raw: ran.append(name) or summarise(name, raw), gh=gh)
        ingest(home, summarise=lambda name, raw: ran.append(name) or summarise(name, raw), gh=gh)
        row = rows(home)["inc-0001"]
        assert row["status"] == "refused" and reason in " ".join(row["problems"]), row
        assert ran == ["inc-0001"] and not gh.issues and token not in json.dumps([row, events(home)])
        folder = home / "incidents" / "alpha" / "envelopes" / "inc-0001"
        assert (folder / "raw.txt").exists() and not (folder / "summary.json").exists()
        assert events(home)[-1]["event"] == "refused"


def test_a_failed_summariser_is_tried_three_times():
    home, ran = make_home(), []

    def fails(name, raw):
        ran.append(raw.read_text(encoding="utf-8"))
        raise TimeoutError("no answer\nin time")
    drop(home, "KeyError: x")
    for want in ("received", "received", "refused", "refused"):
        ingest(home, summarise=fails)
        assert rows(home)["inc-0001"]["status"] == want
    assert ran == ["KeyError: x"] * 3 and rows(home)["inc-0001"]["summariser_runs"] == 3
    assert "no answer in time" in " ".join(rows(home)["inc-0001"]["problems"])
    assert [e["event"] for e in events(home)] == ["received", "summary-failed", "summary-failed", "refused"]


def test_a_summariser_that_takes_the_engine_down_with_it_is_tried_three_times():
    home, gh, ran = make_home(central={"max_summaries_per_day": 4}), Gh(), []

    def killed(name, raw):
        ran.append(name)
        raise KeyboardInterrupt
    drop(home, "one failed")
    for _ in range(3):
        try:
            ingest(home, summarise=killed, gh=gh)
        except KeyboardInterrupt:
            pass
    assert statuses(home) == ["received"]
    drop(home, "two failed")
    ingest(home, summarise=lambda name, raw: ran.append(name) or one_each(name, raw), gh=gh)
    assert ran == ["inc-0001"] * 3 + ["inc-0002"] and statuses(home) == ["refused", "filed"]
    assert "3" in " ".join(rows(home)["inc-0001"]["problems"]) and rows(home)["inc-0001"]["summariser_runs"] == 3


def test_a_summary_that_cannot_be_saved_costs_no_try_no_run_and_no_other_alert():
    """The disk's fault and not the summariser's: that alert waits for the operator to mend its folder, and no
    summariser starts for it meanwhile. The other alerts go on."""
    real_write, real_replace = Path.write_bytes, os.replace

    def closed(path, data):  # inc-0001's folder takes no new file
        if path.parent.name == "inc-0001" and path.name.startswith("summary.json") and broken:
            raise denied(path)
        return real_write(path, data)

    def in_use(path, to):  # Windows: another program has the file open, which _write makes a ValueError
        if Path(to).parent.name == "inc-0001" and Path(to).name == "summary.json" and broken:
            raise denied(to)
        return real_replace(path, to)
    for where, how in ((Path, {"write_bytes": closed}), (os, {"replace": in_use})):
        for during in (False, True):  # broken before the ingest, or only once the summariser runs
            home, gh, ran = make_home(central={"max_summaries_per_day": 5, "max_open": 9}), Gh(), []
            broken = [] if during else [1]
            drop(home, "one failed")

            def summarise(name, raw):
                ran.append(name)
                if during and ran == ["inc-0001"]:
                    broken.append(1)
                return one_each(name, raw)
            with patched(where, **how), patched(incidents, REPLACE_WAIT=0.05):
                for n in range(4):
                    said = why_refused(ingest, home, summarise=summarise, gh=gh)
                    assert said and "summary.json" in said.splitlines()[0], said
                    row = rows(home)["inc-0001"]
                    assert (row["status"], row["summariser_runs"]) == ("received", 0), row
                    if n == 0:
                        drop(home, "two failed")
                assert ran == ["inc-0001"] * during + ["inc-0002"] and len(gh.issues) == 1, ran
                broken.clear()
                ingest(home, summarise=summarise, gh=gh)
            row = rows(home)["inc-0001"]
            assert (row["status"], row["summariser_runs"], row["problems"]) == ("filed", 1, []), row
            assert len(gh.issues) == 2


def test_a_day_has_only_so_many_summaries_refused_ones_too():
    home, ran, gh = make_home(central={"max_summaries_per_day": 2, "max_open": 9}), [], Gh()

    def summarise(name, raw):
        ran.append(name)
        return None if len(ran) == 1 else one_each(name, raw)
    for word in ("one", "two", "three", "four"):
        drop(home, f"{word} failed")
    said = ingest(home, summarise=summarise, gh=gh)
    assert len(ran) == 2 and len(files(home, "inbox")) == 2 and "2 summaries" in " ".join(said), said
    drop(home, "two FAILED")  # a repeat needs no summary, so it is still counted
    ingest(home, summarise=summarise, gh=gh)
    assert len(ran) == 2 and len(files(home, "inbox")) == 2 and rows(home)["inc-0002"]["occurrences"] == 2
    ingest(home, NOW + timedelta(days=1), summarise, gh=gh)
    assert len(ran) == 4 and not files(home, "inbox")


def test_no_summariser_runs_before_the_isolation_check_passes():
    checked, ran = [], []
    home = make_home()
    drop(home, "one failed")
    drop(home, "two failed")
    for bad in ("it reached the job network", "", False, True):  # anything but None: a mistaken check fails closed
        why = why_refused(ingest, home, summarise=lambda name, raw: ran.append(name), isolated=lambda: bad)
        assert why and "isolation" in why
    assert not ran and rows(home)["inc-0001"]["status"] == "received" and len(files(home, "inbox")) == 1
    assert events(home)[-1]["event"] == "stopped" and rows(home)["inc-0001"]["summariser_runs"] == 0
    ingest(home, summarise=one_each, isolated=lambda: checked.append(1))
    assert checked == [1] and len(rows(home)) == 2, "once an ingest, before its first summariser"


def test_an_ingest_stops_when_no_summariser_may_start():
    def no_budget(name, raw):
        raise incidents.NotStarted("the daily budget is used")
    home = make_home(central={"max_summaries_per_day": 2})
    drop(home, "one failed")
    drop(home, "two failed")
    for _ in range(4):
        assert "daily budget" in why_refused(ingest, home, summarise=no_budget)
    assert rows(home)["inc-0001"]["status"] == "received" and rows(home)["inc-0001"]["summariser_runs"] == 0
    assert len(files(home, "inbox")) == 1
    ingest(home, summarise=one_each)
    assert len(rows(home)) == 2 and rows(home)["inc-0001"]["status"] == "filed"


def test_an_ingest_that_stops_still_closes_and_files():
    """Neither step needs a summariser, and an incident that ended must not keep its place while none may start."""
    def no_budget(name, raw):
        raise incidents.NotStarted("the daily budget is used")

    def no_docker():
        raise RuntimeError("docker does not answer")

    def no_clone(p):
        raise ValueError("cannot list the files at origin/main")
    for why, listed, how in (("it reached the job network", tracked_stub, {"isolated": lambda: "it reached the job network"}),
                             ("docker does not answer", tracked_stub, {"isolated": no_docker}),
                             ("cannot list the files", no_clone, {"summarise": one_each}),
                             ("the daily budget is used", tracked_stub, {"summarise": no_budget})):
        home, gh = filed()
        drop(home, "web failed")
        ingest(home, summarise=one_each, gh=gh)
        write_job(home, "merged")
        drop(home, "db failed")
        drop(home, "cart failed")
        with patched(incidents, tracked_files=listed):
            said = why_refused(ingest, home, gh=gh, **how)
        assert said and said.startswith("the ingest stopped: ") and why in said.splitlines()[0], (why, said)
        assert statuses(home) == ["closed", "filed", "received"] and len(files(home, "inbox")) == 1, why
        for line in ("inc-0001: closed, fixed", "inc-0002: filed as #42", "inc-0003: a new alert"):
            assert line in said, (line, said)
        assert [e["event"] for e in events(home)].count("stopped") == 1


def test_a_stop_after_a_first_summary_loses_nothing():
    def one_only(name, raw):
        if name != "inc-0001":
            raise incidents.NotStarted("the daily budget is used")
        return one_each(name, raw)
    home, gh = make_home(central={"max_open": 5}), Gh()
    for word in ("one", "two"):
        drop(home, f"{word} failed")
    said = why_refused(ingest, home, summarise=one_only, gh=gh)
    assert statuses(home) == ["filed", "received"] and "inc-0001: warning, to be filed" in said, said


def test_a_frame_is_checked_against_the_files_at_the_base():
    home = make_home()
    repo = home / "work" / "alpha" / "repo"
    assert "origin/main" in why_refused(tracked_files, incidents.Project(home, "alpha"))
    repo.mkdir(parents=True)
    run_git(["git", "init", "-q"], cwd=repo)
    (repo / "src").mkdir()
    (repo / "src" / "caf\u00e9 1.py").write_text("x = 1\n", encoding="utf-8")
    run_git(["git", "add", "-A"], cwd=repo)
    run_git(["git", "-c", "user.email=t@example.test", "-c", "user.name=t", "commit", "-q", "-m", "one"], cwd=repo)
    run_git(["git", "update-ref", "refs/remotes/origin/main", "HEAD"], cwd=repo)
    (repo / "src" / "new.py").write_text("")
    run_git(["git", "add", "-A"], cwd=repo)
    assert tracked_files(incidents.Project(home, "alpha")) == ["src/caf\u00e9 1.py"]


# ---- Filing ----------------------------------------------------------------


def half_filed(**gh_state):
    """A home whose incident is `filing`: GitHub failed, before or after it made the issue."""
    home, gh = make_home(), Gh()
    for key, value in gh_state.items():
        setattr(gh, key, value)
    drop(home, "KeyError: x")
    said = ingest(home, summarise=lambda name, raw: summary(), gh=gh)
    row = rows(home)["inc-0001"]
    assert (row["status"], row["issue"]) == ("filing", None) and "not filed" in " ".join(said), (row, said)
    assert events(home)[-1]["event"] == "not-filed" and events(home)[-1]["why"]
    gh.broken, gh.lose_reply = None, False
    return home, gh


def body_of(home, name="inc-0001"):
    return (home / "incidents" / "alpha" / "envelopes" / name / "issue-body.md").read_bytes().decode()


def test_a_filing_cut_short_adopts_the_issue_it_made():
    home, gh = half_filed(lose_reply=True)
    body = rows(home)["inc-0001"]["body_sha256"]
    ingest(home, NOW + timedelta(days=1), gh=gh)
    row = rows(home)["inc-0001"]
    assert (row["status"], row["issue"], row["body_sha256"]) == ("filed", 41, body) and len(gh.did("issue", "create")) == 1
    assert row["filed_at"] == "2026-12-06T02:10:00Z", "it counts on the day it was first sent"


def test_an_issue_closed_before_it_was_adopted_is_not_filed_again():
    home, gh = half_filed(lose_reply=True)
    gh.issues[41]["state"] = "CLOSED"
    ingest(home, gh=gh)
    assert rows(home)["inc-0001"]["issue"] == 41 and len(gh.issues) == 1


def test_a_filing_that_never_arrived_is_sent_again():
    home, gh = half_filed(broken=["issue", "create"])
    central(home, max_new_per_day=1)  # its own place that day is still its own
    ingest(home, gh=gh)
    assert rows(home)["inc-0001"]["issue"] == 41 and gh.issues[41]["body"] == body_of(home)


def test_only_the_engines_own_issue_is_adopted():
    for why, change in (("another author", {"author": "mallory"}), ("no label", {"labels": ()}),
                        ("another body", {"body": "extra"}), ("another nonce", {"nonce": "f" * 32})):
        home, gh = half_filed(broken=["issue", "create"])
        nonce = rows(home)["inc-0001"]["nonce"]
        body = body_of(home).replace(nonce, change.pop("nonce", nonce)) + change.pop("body", "")
        planted = gh.add(body, **change)
        ingest(home, gh=gh)
        assert rows(home)["inc-0001"]["issue"] == planted + 1, why
    home, gh = half_filed(broken=["issue", "create"])
    gh.add(body_of(home), author="")
    gh.login = ""  # a gh that cannot say who it is adopts nothing
    ingest(home, gh=gh)
    assert rows(home)["inc-0001"]["issue"] == 42


def test_a_gh_that_gives_no_issue_number_leaves_it_filing():
    class Quiet(Gh):
        def __call__(self, *args):
            return (super().__call__(*args), "")[1] if args[:2] == ("issue", "create") else super().__call__(*args)
    home, gh = make_home(), Quiet()
    drop(home, "KeyError: x")
    ingest(home, summarise=lambda name, raw: summary(), gh=gh)
    assert rows(home)["inc-0001"]["status"] == "filing"
    ingest(home, gh=gh)
    assert rows(home)["inc-0001"]["issue"] == 41 and len(gh.issues) == 1


def test_a_number_no_issue_has_is_never_kept():
    class Odd(Gh):
        """What `issue create` and `issue list` say has these numbers, not the issue's own."""
        create = found = 41

        def __call__(self, *args):
            said = super().__call__(*args)
            if args[:2] == ("issue", "create"):
                return f"https://github.com/your-org/project-alpha/issues/{self.create}\n"
            if args[:2] == ("issue", "list"):
                return json.dumps([{**issue, "number": self.found} for issue in json.loads(said)])
            return said
    for number in (0, 99999999999, "9" * 5000):
        home, gh = make_home(), Odd()
        gh.create = number
        drop(home, "KeyError: x")
        ingest(home, summarise=lambda name, raw: summary(), gh=gh)
        assert statuses(home) == ["filing"] and incidents.listing(home, "alpha", now=NOW), number
        for gh.found in (0, None, "41", 10**10):
            ingest(home, gh=gh)
            assert statuses(home) == ["filing"] and len(gh.issues) == 1, "found, so not made again"
            why = why_refused(dismiss, home, gh, approval_in(dismiss(home, gh)))
            assert why and "not dismissed" in why, (gh.found, why)
        gh.found = 41
        ingest(home, gh=gh)
        assert rows(home)["inc-0001"]["issue"] == 41 and len(gh.issues) == 1, number


def test_a_denylisted_term_is_never_sent():
    home, gh = make_home(central={"max_open": 1, "max_new_per_day": 1}), Gh()
    (home / "denylist.txt").write_text("secret-client\n", encoding="utf-8")
    drop(home, "KeyError: x")
    ingest(home, summarise=lambda name, raw: summary(symptom="Secret-Client cannot pay"), gh=gh)
    row = rows(home)["inc-0001"]
    assert row["status"] == "refused" and "denylist" in " ".join(row["problems"]) and not gh.calls, row
    drop(home, "another fault")
    ingest(home, summarise=one_each, gh=gh)
    assert rows(home)["inc-0002"]["status"] == "filed", "a refused incident holds no place"


def test_a_denylisted_term_is_found_however_json_writes_it():
    """The body has the summary as JSON, where these are escapes: a reader still knows them."""
    for term, changes in (("Caf\u00e9 Client", {"symptom": "caf\u00c9 client cannot pay"}),
                          ('say "hi" ltd', {"symptom": 'Say "Hi" Ltd cannot pay'}),
                          ("CORP\\svc", {"symptom": "login CORP\\svc failed"}),
                          ("src/caf\u00e9", {"frames": [{"path": "src/caf\u00e9.py", "line": 2, "function": "pay"}]})):
        home, gh = make_home(), Gh()
        (home / "denylist.txt").write_text(f"{term}\n", encoding="utf-8")
        drop(home, "KeyError: x")
        ingest(home, summarise=lambda name, raw: summary(**changes), gh=gh)
        row = rows(home)["inc-0001"]
        assert row["status"] == "refused" and "denylist" in " ".join(row["problems"]) and not gh.calls, (term, row)


def test_an_envelope_changed_since_is_not_filed():
    home, gh = half_filed(broken=["issue", "create"])
    path = home / "incidents" / "alpha" / "envelopes" / "inc-0001" / "issue-body.md"
    path.write_bytes(path.read_bytes() + b"more")
    ingest(home, gh=gh)
    assert rows(home)["inc-0001"]["status"] == "refused" and not gh.issues


# ---- Close pass ------------------------------------------------------------


def filed(source="staging-monitor", **home_args):
    """A home whose inc-0001 is filed as #41, and its GitHub."""
    home, gh = make_home(**home_args), Gh()
    drop(home, "KeyError: x", source=source)
    ingest(home, summarise=lambda name, raw: summary(), gh=gh)
    assert rows(home)["inc-0001"]["status"] == "filed"
    gh.calls.clear()
    return home, gh


def write_job(home, stage, issue=41, name="012-incident-api", build=None, **fields):
    folder = home / "work" / "alpha" / "jobs" / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "job.json").write_text(json.dumps({"id": name, "issue": issue, "stage": stage, "pr": None, **fields}))
    if build is not None:
        (folder / "build.md").write_bytes(build.encode())


def test_a_finished_job_closes_its_incident():
    later = NOW + timedelta(hours=5)
    for stage, fields, want in (("merged", {}, "fixed"), ("rejected", {}, "rejected"),
                                ("needs-human", {"outcome": "not-reproduced"}, "not-reproduced"),
                                ("needs-human", {}, None), ("needs-human", {"outcome": "other"}, None), ("build", {}, None),
                                ("merging", {"pr": 50}, None), ("build", {"outcome": "not-reproduced"}, None)):
        home, gh = filed()
        write_job(home, stage, **fields)
        write_job(home, "merged", issue=99, name="013-another")
        ingest(home, later, gh=gh)
        row = rows(home)["inc-0001"]
        assert row["job"] == "012-incident-api", stage
        assert (row["status"], row["outcome"], row["closed"]) == (
            ("closed", want, incidents._stamp(later)) if want else ("filed", None, None)), (stage, fields, row)
        closes = [e for e in events(home) if e["event"] == "closed"]
        assert [(e["outcome"], e["issue"], e["job"], e["fingerprint"]) for e in closes] == (
            [(want, 41, "012-incident-api", row["fingerprint"])] if want else []), stage


def test_an_issue_the_operator_closed_or_unlabelled_is_abandoned():
    for change, want in (({"state": "CLOSED"}, "abandoned"), ({"labels": [{"name": "factory"}]}, "abandoned"), ({}, None)):
        for stage in (None, "needs-human"):
            home, gh = filed()
            if stage:
                write_job(home, stage)
            gh.issues[41].update(change)
            ingest(home, gh=gh)
            assert rows(home)["inc-0001"]["outcome"] == want, (change, stage)


def test_a_merge_the_job_has_not_seen_yet_is_a_fix():
    """The operator merges on GitHub, which closes the issue; the job learns of it only later in the next run."""
    for state, want in (("MERGED", "fixed"), ("CLOSED", "abandoned"), ("OPEN", "abandoned")):
        home, gh = filed()
        write_job(home, "needs-human", pr=50)
        gh.issues[41]["state"], gh.prs[50] = "CLOSED", state
        ingest(home, gh=gh)
        assert rows(home)["inc-0001"]["outcome"] == want, state


def test_a_closed_incident_frees_its_place_in_the_same_ingest():
    home, gh = filed()  # max_open is 1
    drop(home, "web failed")
    ingest(home, summarise=one_each, gh=gh)
    assert rows(home)["inc-0002"]["status"] == "held"
    write_job(home, "needs-human", outcome="not-reproduced")
    ingest(home, summarise=one_each, gh=gh)
    assert [r["status"] for r in rows(home).values()] == ["closed", "filed"]


def test_an_alert_after_the_fix_merged_is_a_recurrence_in_the_same_ingest():
    for text, runs in (("KeyError: x", 1), ("The same in other words", 1)):
        home, gh = filed()
        write_job(home, "merged")
        gh.issues[41]["state"] = "CLOSED"
        drop(home, text)
        ingest(home, NOW + timedelta(hours=1), lambda name, raw: summary(), gh=gh)
        one, two = rows(home).values()
        assert (one["status"], one["outcome"], one["occurrences"]) == ("closed", "fixed", 1), text
        assert (two["status"], two["recurrence_of"], two["issue"]) == ("filed", "inc-0001", 42), text


def test_an_issue_closed_while_the_summariser_ran_closes_in_the_same_ingest():
    home, gh = filed()

    def summarise(name, raw):
        gh.issues[41]["state"] = "CLOSED"
        return one_each(name, raw)
    drop(home, "web failed")
    ingest(home, summarise=summarise, gh=gh)
    assert statuses(home) == ["closed", "filed"]


def test_a_job_file_of_an_odd_shape_closes_nothing_and_stops_nothing():
    for text in ('{"issue": [41], "stage": "build"}', '{"issue": {"n": 41}}', '{"issue": "41", "stage": "merged"}',
                 '{"stage": "merged"}', "[" * 200000):
        home, gh = make_home(central={"max_open": 2}), Gh()
        drop(home, "KeyError: x")
        ingest(home, summarise=lambda name, raw: summary(), gh=gh)
        gh.issues[41]["state"] = "CLOSED"
        write_job(home, "build")
        (home / "work" / "alpha" / "jobs" / "012-incident-api" / "job.json").write_text(text)
        drop(home, "web failed")
        said = ingest(home, summarise=one_each, gh=gh)
        assert len([line for line in said if "no incident closed" in line]) == 1, said
        assert statuses(home) == ["filed", "filed"], text[:60]


def test_what_cannot_be_read_closes_nothing():
    home, gh = filed()
    for broken in (["issue", "view"], ["issue"]):
        gh.broken = broken
        assert "inc-0001" in " ".join(ingest(home, gh=gh))
        assert rows(home)["inc-0001"]["status"] == "filed"
    gh.broken = None
    for odd in ({"state": "closed?"}, {"state": None}, {"labels": None}):
        kept = dict(gh.issues[41])
        gh.issues[41].update(odd)
        ingest(home, gh=gh)
        assert rows(home)["inc-0001"]["status"] == "filed", odd
        gh.issues[41] = kept
    write_job(home, "needs-human")
    gh.issues[41]["state"] = "CLOSED"
    for text in ("{", "[]"):
        (home / "work" / "alpha" / "jobs" / "012-incident-api" / "job.json").write_text(text)
        assert "job.json" in " ".join(ingest(home, gh=gh))
        assert rows(home)["inc-0001"]["status"] == "filed", "its job may say it was fixed"


def test_the_root_cause_is_kept_when_the_builder_gave_one():
    for build, want in (("STATUS: READY\n\n## Root cause\nThe cart was\r\nempty.\x1b[2J\n\n## Tests\nnone\n",
                         "The cart was\nempty.\ufffd[2J"),
                        ("STATUS: READY\n\n## Root cause\n" + "x" * 9000, "x" * 2000),
                        ("STATUS: READY\n\n## Root cause\n\n## Tests\n", None), ("STATUS: READY\n### Root cause\nno\n", None),
                        (None, None)):
        home, gh = filed()
        write_job(home, "merged", build=build)
        ingest(home, gh=gh)
        assert rows(home)["inc-0001"]["root_cause"] == want, build
        assert events(home)[-1]["root_cause"] == want


# ---- Rollback request ------------------------------------------------------


def test_a_matching_rule_records_a_rollback_request_and_does_nothing_else():
    home, gh = filed(source="prod-monitor", project={"rollback": {"execute": False}})
    row = rows(home)["inc-0001"]
    assert (row["severity"], row["rollback_request"]) == ("critical", "2026-12-06T02:10:00Z")
    path = home / "incidents" / "alpha" / "envelopes" / "inc-0001" / "rollback-request.json"
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "version": 1, "incident": "inc-0001", "environment": "production", "service": "api", "release": "abc1234",
        "requested_at": "2026-12-06T02:10:00Z", "executed": False, "reason": "rule 0 matched"}
    asked = [e for e in events(home) if e["event"] == "rollback-requested"]
    assert len(asked) == 1 and asked[0]["incident"] == "inc-0001"
    drop(home, "The same in other words", source="prod-monitor")
    ingest(home, summarise=lambda name, raw: summary(), gh=gh)
    assert len([e for e in events(home) if e["event"] == "rollback-requested"]) == 1, "a repeat asks for nothing"


def test_nothing_an_alert_says_can_ask_for_a_rollback():
    home, _ = filed()  # its summary claims "critical", and its source is staging
    assert rows(home)["inc-0001"]["rollback_request"] is None
    assert not [f for f in files(home) if f.name == "rollback-request.json"]


def test_a_rollback_is_asked_for_while_the_issue_is_still_held():
    home = make_home(central={"max_open": 0, "rollback": {"when": [{"source": "x"}, {"environment": "production"}]}})
    drop(home, "KeyError: x", source="prod-monitor")
    ingest(home, summarise=lambda name, raw: summary())
    path = home / "incidents" / "alpha" / "envelopes" / "inc-0001" / "rollback-request.json"
    assert rows(home)["inc-0001"]["status"] == "held"
    assert json.loads(path.read_text(encoding="utf-8"))["reason"] == "rule 1 matched"


# ---- List and dismiss ------------------------------------------------------


def dismiss(home, gh, given=None, name="inc-0001", now=NOW):
    return incidents.dismiss(home, "alpha", name, gh, given, now=now)


def approval_in(lines):
    return lines[-1].split()[-1]


def test_a_dismissal_shows_first_and_acts_only_on_its_approval():
    home, gh = filed(central={"auto_queue": True}, project={"auto_queue": True})
    lines = dismiss(home, gh)
    assert any("41" in line for line in lines) and any("30" in line for line in lines), lines
    assert not gh.calls and rows(home)["inc-0001"]["status"] == "filed", "a preview changes nothing"
    later = NOW + timedelta(hours=1)
    dismiss(home, gh, approval_in(lines), now=later)
    row = rows(home)["inc-0001"]
    assert (row["status"], row["outcome"], row["closed"]) == ("dismissed", "dismissed", incidents._stamp(later))
    assert [n["name"] for n in gh.issues[41]["labels"]] == ["factory:incident"]
    said = [c["body"] for c in gh.issues[41]["comments"]]
    assert len(said) == 1 and said[0].startswith("<!-- factory -->\n") and proc.FOOTER.search(said[0])
    assert [e["event"] for e in events(home) if e.get("type") == "incident"][-1] == "dismissed"
    assert "dismissed" in why_refused(dismiss, home, gh)
    for day, want in ((29, 1), (32, 2)):
        drop(home, "KeyError: x")
        ingest(home, NOW + timedelta(days=day), lambda name, raw: summary(), gh=gh)
        assert len(rows(home)) == want, day


def test_a_stale_or_borrowed_approval_is_refused_and_logged():
    home, gh = filed()
    drop(home, "web failed")
    ingest(home, summarise=one_each, gh=gh)
    first, second = approval_in(dismiss(home, gh)), approval_in(dismiss(home, gh, name="inc-0002"))
    edit(home, "inc-0001", issue=77)
    gh.calls.clear()
    for given in (first, second, "", "0" * 16):
        assert "approval" in why_refused(dismiss, home, gh, given), given
    assert rows(home)["inc-0001"]["status"] == "filed" and not gh.calls
    logged = [e for e in events(home) if e.get("approval") == "incident-dismiss"]
    assert [e["ok"] for e in logged] == [False] * 4 and {e["target"] for e in logged} == {"alpha/inc-0001"}


def test_a_dismissal_github_refuses_changes_no_row_and_can_be_repeated():
    home, gh = filed(central={"auto_queue": True}, project={"auto_queue": True})
    given = approval_in(dismiss(home, gh))
    for broken in (["issue", "view"], ["issue", "edit"], ["issue", "comment"]):
        gh.broken = broken
        assert "gh failed" in why_refused(dismiss, home, gh, given), broken
        assert rows(home)["inc-0001"]["status"] == "filed"
    gh.broken = None
    dismiss(home, gh, given)
    assert rows(home)["inc-0001"]["status"] == "dismissed" and len(gh.issues[41]["comments"]) == 1


def test_an_incident_that_ends_during_its_dismissal_keeps_its_outcome():
    home, gh = filed()

    class Racing(Gh):
        def __call__(self, *args):
            edit(home, "inc-0001", status="closed", outcome="fixed", closed=incidents._stamp(NOW))
            return gh(*args)
    assert "closed" in why_refused(dismiss, home, Racing(), approval_in(dismiss(home, gh)))
    assert rows(home)["inc-0001"]["outcome"] == "fixed"
    home, gh = filed()

    class Linking(Gh):
        def __call__(self, *args):
            edit(home, "inc-0001", job="012-incident-api")
            return gh(*args)
    assert "changed" in why_refused(dismiss, home, Linking(), approval_in(dismiss(home, gh)))
    assert rows(home)["inc-0001"]["status"] == "filed"


def test_a_comment_already_made_is_not_made_twice():
    home, gh = filed()
    given = approval_in(dismiss(home, gh))
    dismiss(home, gh, given)
    edit(home, "inc-0001", status="filed", outcome=None, closed=None)  # as if it had died before its row was saved
    dismiss(home, gh, given)
    assert len(gh.issues[41]["comments"]) == 1 and rows(home)["inc-0001"]["status"] == "dismissed"


def test_what_has_no_issue_is_dismissed_without_github():
    for status in ("received", "held", "refused"):
        home, gh = make_home(central={"max_open": 0}), Gh()
        drop(home, "KeyError: x")
        ingest(home, summarise=lambda name, raw: summary(), gh=gh)
        edit(home, "inc-0001", status=status)
        gh.calls.clear()
        dismiss(home, gh, approval_in(dismiss(home, gh)))
        assert rows(home)["inc-0001"]["status"] == "dismissed" and not gh.calls, status
    for name in ("inc-0009", "../x", ""):
        assert "no incident" in why_refused(dismiss, home, gh, name=name)
    drop(home, "web failed")
    ingest(home, summarise=one_each, gh=gh)
    for status, outcome in (("duplicate", None), ("closed", "fixed"), ("dismissed", "dismissed")):
        edit(home, "inc-0001", status=status, outcome=outcome, duplicate_of="inc-0002", closed=incidents._stamp(NOW))
        assert f"inc-0001 is {status}" in why_refused(dismiss, home, gh), status


def test_a_half_filed_incident_is_dismissed_with_the_issue_it_may_have_made():
    home, gh = half_filed(lose_reply=True)
    given = approval_in(dismiss(home, gh))
    with run_lock(home):  # an ingest may be filing it right now
        assert "run is in progress" in why_refused(dismiss, home, gh, given)
    assert rows(home)["inc-0001"]["status"] == "filing"
    dismiss(home, gh, given)
    row = rows(home)["inc-0001"]
    assert (row["status"], row["issue"]) == ("dismissed", 41) and len(gh.issues[41]["comments"]) == 1


def test_a_dismissal_while_the_summariser_runs_stands():
    def refuses(name, raw):
        raise ValueError("not JSON")
    for ending in (lambda name, raw: summary(), lambda name, raw: None, refuses, no_summary):
        home, gh = make_home(), Gh()

        def summarise(name, raw):
            dismiss(home, gh, approval_in(dismiss(home, gh)))
            return ending(name, raw)
        drop(home, "KeyError: x")
        ingest(home, summarise=summarise, gh=gh)
        assert rows(home)["inc-0001"]["status"] == "dismissed" and not gh.issues


def test_no_summary_is_spent_on_an_incident_dismissed_meanwhile():
    home, gh, ran = make_home(), Gh(), []
    for word in ("one", "two"):
        drop(home, f"{word} failed")
    ingest(home, gh=gh)  # both summariser runs fail, so both wait for the next ingest

    def summarise(name, raw):
        ran.append(name)
        if name == "inc-0001":
            dismiss(home, gh, approval_in(dismiss(home, gh, name="inc-0002")), name="inc-0002")
        return one_each(name, raw)
    ingest(home, summarise=summarise, gh=gh)
    assert ran == ["inc-0001"] and rows(home)["inc-0002"]["status"] == "dismissed"


def test_a_dismissal_during_the_close_pass_stands():
    home, gh = filed()

    class Racing(Gh):
        def __call__(self, *args):
            if args[:2] == ("issue", "view") and "state,labels" in args:
                dismiss(home, gh, approval_in(dismiss(home, gh)))
                return json.dumps({"state": "CLOSED", "labels": []})
            return super().__call__(*args)
    ingest(home, gh=Racing())
    assert rows(home)["inc-0001"]["outcome"] == "dismissed"


def test_the_listing_shows_what_needs_a_look():
    home, gh = filed(source="prod-monitor")
    drop(home, "web failed")
    drop(home, "bad thing")
    ingest(home, summarise=lambda name, raw: one_each(name, raw) if name != "inc-0003" else None, gh=gh)
    drop(home, "one more")
    lines = incidents.listing(home, "alpha", now=NOW)
    text = "\n".join(lines)
    for want in ("inc-0001", "filed", "#41", "critical", "prod-monitor", "rollback requested", "inc-0002", "held", "inc-0003",
                 "refused", "not a JSON object", "1 alert"):
        assert want in text, (want, text)
    assert all(line.isprintable() for line in lines), text
    edit(home, "inc-0001", rollback_request=None)
    write_job(home, "merged")
    ingest(home, NOW + timedelta(days=8), gh=gh)
    text = "\n".join(incidents.listing(home, "alpha", now=NOW + timedelta(days=8)))
    assert "inc-0001" not in text and "inc-0003" not in text and "inc-0002" in text, text
    (home / "config.json").write_text('{"runner": "docker"}', encoding="utf-8")
    assert "off" in " ".join(incidents.listing(home, "alpha", now=NOW)), "the operator can still look"


def test_a_rollback_request_is_listed_until_it_is_done_or_dismissed():
    def listed(home):
        return "rollback requested" in "\n".join(incidents.listing(home, "alpha", now=NOW + timedelta(days=60)))
    for stage, fields in (("needs-human", {"outcome": "not-reproduced"}), ("merged", {}), ("rejected", {}), (None, {})):
        home, gh = filed(source="prod-monitor")
        if stage:
            write_job(home, stage, **fields)
        else:
            gh.issues[41]["state"] = "CLOSED"
        ingest(home, gh=gh)
        assert rows(home)["inc-0001"]["status"] == "closed" and listed(home), stage
        assert rows(home)["inc-0001"]["outcome"] in "\n".join(incidents.listing(home, "alpha", now=NOW))
        edit(home, "inc-0001", outcome="rolled-back")
        assert not listed(home)
    home, gh = filed(source="prod-monitor")
    edit(home, "inc-0001", status="refused")
    assert listed(home), "a refused incident too, after its window"
    edit(home, "inc-0001", status="filed")
    lines = dismiss(home, gh)
    assert any("rollback" in line and "2026-12-06T02:10:00Z" in line for line in lines), "what the approval drops is shown"
    dismiss(home, gh, approval_in(lines))
    assert not listed(home)


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
