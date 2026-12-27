"""factory/bin/incidents.py (RM-073 slice 2): the incident loop's config block, drop folder, ingest and state file.

Run from anywhere: python factory/test_incidents.py. No network and no model: every home is a temporary folder.
"""

import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import incidents  # noqa: E402
import proc  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="factory-incidents-test-"))
NOW = datetime(2026, 12, 6, 2, 10, tzinfo=timezone.utc)
SOURCES = {"staging-monitor": {"environment": "staging"}, "prod-monitor": {"environment": "production"}}


def make_home(central=None, project=None, runner="docker", **top):
    """A factory home with one project, `alpha`, whose incidents are on unless central or project says otherwise."""
    home = Path(tempfile.mkdtemp(dir=TMP))
    (home / "projects" / "alpha").mkdir(parents=True)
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


def ingest(home, now=NOW):
    with run_lock(home):
        return incidents.ingest(home, "alpha", now=now)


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
    home, limit = make_home(), incidents.INBOX_LIMIT
    incidents.INBOX_LIMIT = 2
    try:
        drop(home, "one")
        drop(home, "two", source="prod-monitor")
        assert "full" in why_refused(drop, home, "three")
    finally:
        incidents.INBOX_LIMIT = limit
    assert len(files(home)) == 2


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
    assert [(e["incident"], e["event"]) for e in events(home)] == [(i, "received") for i in found]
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
    home = make_home()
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
    why = why_refused(incidents.ingest, home, "alpha", now=NOW)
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
            assert name in " ".join(incidents.ingest(home, "alpha", now=NOW))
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


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
