"""The central lab ledger (RM-074, multi-lab design slice 7a): factory/bin/labs.py reserves stage slots of a lab
other than claude across every project, under one lock, and refuses every doubtful case. Every refusal is first
shown passing against a stub headroom check that accepts everything, then refused by the real one.

Run from anywhere: python factory/test_labs_ledger.py
Temporary FACTORY_HOME and quota folders only; no factory command, no model, no network. The process race starts two
plain `python -c` workers.
"""

import copy
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
sys.path.insert(0, str(BIN))
import labs  # noqa: E402

ROOT = tempfile.mkdtemp(prefix="test-labs-ledger-")  # every test's folders; removed when the run ends
REAL = labs.lab_headroom
STUB = lambda *args, **kwargs: None  # noqa: E731  (accepts everything)
NOW = 1_800_000_000.0
CODEX = {"family": "openai", "models": {"gpt-x": "openai"}, "roles": ["reviewer-code"], "projects": ["project-alpha"],
         "credential": "static", "max_stages_5h": 3, "max_stages_7d": 10, "max_stages_per_job": 5,
         "quota_5h_pct": 90, "quota_7d_pct": 90}
CENTRAL = {"runner": "docker", "labs": {"claude": {"family": "anthropic", "models": {"m": "anthropic"}, "roles": "*"},
                                          "codex": CODEX}}


def central(**limits):
    c = copy.deepcopy(CENTRAL)
    c["labs"]["codex"].update(limits)
    return c


def reserve(home, quota, n=1, project="project-alpha", job="001", c=CENTRAL, p=None, **kw):
    return labs.lab_reserve(c, p or {}, project, "codex", job, "reviewer", n=n, home=home, quota_dir=quota,
                            now=kw.pop("now", NOW), **kw)


def write_rows(home, *rows):
    """Append ledger rows: (age in seconds, state) or (age, state, lab, project, job), or a raw string line."""
    (home / "labs").mkdir(parents=True, exist_ok=True)
    with (home / "labs" / "ledger.jsonl").open("a", encoding="utf-8", newline="\n") as f:
        for i, r in enumerate(rows):
            if isinstance(r, str):
                f.write(r + "\n")
                continue
            age, state, lab, project, job = (*r, "codex", "project-alpha", "001")[:5] if len(r) == 2 else r
            f.write(json.dumps({"id": f"r{i}-{age}", "lab": lab, "project": project, "job": job, "agent": "x",
                                "at": NOW - age, "state": state}) + "\n")


def ledger(home):
    path = home / "labs" / "ledger.jsonl"
    return path.read_bytes() if path.exists() else b""


def homes():
    """A fresh (folder, home, quota dir) under ROOT."""
    tmp = Path(tempfile.mkdtemp(dir=ROOT))
    (tmp / "home").mkdir()
    (tmp / "quota").mkdir()
    return tmp, tmp / "home", tmp / "quota"


def scenario(setup, want, **kw):
    """Run one setup twice: the stub headroom lets the reserve through, then the real one refuses naming `want`."""
    for check in (STUB, REAL):
        tmp, home, quota = homes()
        setup(home, quota)
        before = ledger(home)
        labs.lab_headroom = check
        try:
            ids, why = reserve(home, quota, **kw)
        finally:
            labs.lab_headroom = REAL
        if check is STUB:
            assert ids and why is None, why
            assert ledger(home).count(b"\n") == before.count(b"\n") + len(ids)
        else:
            assert ids == [] and want in why, why
            assert ledger(home) == before


def test_import_does_no_io():
    tmp = Path(tempfile.mkdtemp(dir=ROOT))
    saved, cwd = os.environ.pop("FACTORY_HOME", None), os.getcwd()
    try:
        os.chdir(tmp)
        spec = importlib.util.spec_from_file_location("labs_fresh", BIN / "labs.py")
        spec.loader.exec_module(importlib.util.module_from_spec(spec))
        assert list(tmp.iterdir()) == []
    finally:
        os.chdir(cwd)
        if saved is not None:
            os.environ["FACTORY_HOME"] = saved
    source = (BIN / "labs.py").read_text(encoding="utf-8")
    imports = {line.split()[1] for line in source.splitlines() if line.startswith(("import ", "from "))}
    assert imports == {"json", "math", "os", "threading", "time", "uuid", "contextlib", "datetime", "pathlib", "proc"}
    assert b"\r\n" not in (BIN / "labs.py").read_bytes()


def test_state_files_and_factory_home_default():
    tmp, home, quota = homes()
    saved = os.environ.get("FACTORY_HOME")
    os.environ["FACTORY_HOME"] = str(home)
    try:
        ids, why = labs.lab_reserve(CENTRAL, {}, "project-alpha", "codex", "001", "reviewer", quota_dir=quota)
        labs.mark_down("codex", "x")
    finally:
        if saved is None:
            del os.environ["FACTORY_HOME"]
        else:
            os.environ["FACTORY_HOME"] = saved
    assert len(ids) == 1 and why is None
    assert sorted(p.name for p in (home / "labs").iterdir()) == ["codex.down", "labs.lock", "ledger.jsonl"]


def test_reserve_n_rows():
    tmp, home, quota = homes()
    ids, why = labs.lab_reserve(central=CENTRAL, project={}, project_name="project-alpha", lab="codex", job="001",
                                agent="reviewer", n=2, home=home, quota_dir=quota, now=NOW)
    assert why is None and len(ids) == 2
    rows = [json.loads(line) for line in ledger(home).decode().splitlines()]
    assert [r["id"] for r in rows] == ids
    for r in rows:
        assert set(r) == {"id", "lab", "project", "job", "agent", "at", "state"}
        assert (r["lab"], r["project"], r["job"], r["agent"], r["at"], r["state"]) == \
            ("codex", "project-alpha", "001", "reviewer", NOW, "reserved")
    write_rows(home, (0, "used"))  # 3 of 3 five-hour slots held: n=2 with none left refuses and writes nothing
    labs.lab_use(ids[:1], home=home)
    before = ledger(home)
    ids, why = reserve(home, quota, n=2)
    assert ids == [] and "max_stages_5h" in why and ledger(home) == before


def test_refused_before_state():
    tmp, home, quota = homes()
    assert labs.lab_reserve(CENTRAL, {}, "project-alpha", "claude", "001", "x", home=home) == \
        ([], "claude is accounted in dollars")
    for n in (0, -1, 1.5, True, "2"):
        ids, why = reserve(home, quota, n=n)
        assert ids == [] and why.startswith("n:")
    for key in ("max_stages_5h", "max_stages_7d", "max_stages_per_job"):
        c = central()
        del c["labs"]["codex"][key]
        ids, why = reserve(home, quota, c=c)
        assert ids == [] and key in why
        for bad in ("9", 10 ** 400):  # the second passes labs_problem, and is past any float
            ids, why = reserve(home, quota, c=central(**{key: bad}))
            assert ids == [] and key in why
    ids, why = reserve(home, quota, p={"labs": {"codex": False}})
    assert ids == [] and "codex" in why
    assert list(home.iterdir()) == []


def test_feature_off():
    tmp, home, quota = homes()
    ids, why = labs.lab_reserve({}, {}, "project-alpha", "codex", "001", "reviewer", home=home, quota_dir=quota)
    assert ids == [] and why
    assert not (home / "labs").exists()
    root = BIN.parent.parent
    for folder in (root / "factory" / "bin", root / "scripts", root / "deploy"):
        for path in folder.rglob("*"):
            if path.is_file() and path.name != "labs.py" and path.suffix in ("", ".py") \
                    and "__pycache__" not in path.parts:
                text = path.read_text(encoding="utf-8", errors="replace")
                allowed = {"run": {"quota_status"}, "factory": {"down", "reset"},  # slice 7b
                           "route": {"counts"}}  # slice 7d: headroom in the route row, nothing else
                if path.name in allowed:
                    used = set(re.findall(r"\blabs\.(\w+)\(", text))
                    assert used <= allowed[path.name], (path, used)
                    assert path.name != "factory" or text.count("labs.reset(") == 1, path  # only in lab-reset
                else:
                    assert "import labs" not in text and "from labs" not in text, path


def test_bad_lab_names_raise():
    tmp, home, quota = homes()
    calls = (lambda lab: labs.lab_reserve(CENTRAL, {}, "project-alpha", lab, "001", "x", home=home, quota_dir=quota),
             lambda lab: labs.mark_down(lab, "x", home=home), lambda lab: labs.down(lab, home=home),
             lambda lab: labs.reset(lab, home=home), lambda lab: labs.counts(lab, home=home),
             lambda lab: REAL(CODEX, "project-alpha", lab, "001", 1, [], home=home))
    for bad in ("../x", "Codex", "", None, "1lab"):
        for call in calls:
            try:
                call(bad)
            except ValueError:
                continue
            raise AssertionError(f"{bad!r} was accepted")
    assert list(home.iterdir()) == []


def test_refused_down():
    scenario(lambda home, quota: labs.mark_down("codex", "auth_error", home=home), "codex.down")
    tmp, home, quota = homes()
    labs.mark_down("codex", "auth_error", home=home)
    assert "auth_error" in reserve(home, quota)[1]


def quota_file(window, used, reset_at="2099-01-01T00:00:00Z"):
    def setup(home, quota):
        (quota / "codex.json").write_text(json.dumps({window: {"utilization": used, "status": "allowed",
                                                               "reset_at": reset_at}}), encoding="utf-8")
    return setup


def test_refused_quota():
    scenario(quota_file("5h", 0.9), "quota_5h_pct")
    scenario(quota_file("7d", 0.95), "quota_7d_pct")
    scenario(quota_file("5h", 0.8), "quota_5h_pct", p={"labs": {"codex": {"quota_5h_pct": 80}}})  # project tightens
    for setup in (quota_file("5h", 0.9, "2020-01-01T00:00:00Z"), quota_file("5h", 0.89),
                  lambda home, quota: (quota / "codex.json").write_text("{}")):  # no window: the caps hold
        tmp, home, quota = homes()
        setup(home, quota)
        assert reserve(home, quota)[1] is None
    for text in ("not json", "[1]", "", "[" * 100000, '\ufeff{"5h": {"utilization": 0.1}}'):  # it may say full
        tmp, home, quota = homes()
        (quota / "codex.json").write_text(text, encoding="utf-8")
        ids, why = reserve(home, quota)
        assert ids == [] and "codex.json" in why and "cannot be read" in why, (text[:20], why)
    # a reading before its reset that is not a number below the gate refuses
    for used in ("Infinity", "1e999", "NaN", "-Infinity", "-1e999", '"1"', "null", "true", "1" + "0" * 400):
        tmp, home, quota = homes()
        (quota / "codex.json").write_text(f'{{"5h": {{"utilization": {used}, "reset_at": "2099-01-01T00:00:00Z"}}}}',
                                          encoding="utf-8")
        ids, why = reserve(home, quota)
        assert ids == [] and "quota_5h_pct" in why, (used, why)
    for pct in ("90", None, float("nan")):  # a gate that is not a number refuses, with or without a reading
        for setup in (quota_file("5h", 0.5), lambda home, quota: None):
            tmp, home, quota = homes()
            setup(home, quota)
            ids, why = reserve(home, quota, c=central(quota_5h_pct=pct))
            assert ids == [] and "quota_5h_pct" in why, why
    tmp, home, quota = homes()  # QUOTA_FILE's folder is the default
    quota_file("5h", 1.0)(home, quota)
    saved = os.environ.get("QUOTA_FILE")
    os.environ["QUOTA_FILE"] = str(quota / "quota.json")
    try:
        ids, why = labs.lab_reserve(CENTRAL, {}, "project-alpha", "codex", "001", "x", home=home, now=NOW)
    finally:
        if saved is None:
            del os.environ["QUOTA_FILE"]
        else:
            os.environ["QUOTA_FILE"] = saved
    assert ids == [] and "quota_5h_pct" in why


def test_a_full_reading_with_no_reset_refuses():
    """Room is below the gate, or a reset that has passed (design 5.6). A reading with neither is not room."""
    def ask(window, now=NOW, **rest):
        tmp, home, quota = homes()
        (quota / "codex.json").write_text(json.dumps({"5h": window, **rest}), encoding="utf-8")
        return reserve(home, quota, now=now)[1]
    ahead = labs.stamp(NOW + 3600)
    for reset in ({}, {"reset_at": None}, {"reset_at": NOW + 3600}, {"reset_at": ahead.replace("T", " ")}):
        assert "quota_5h_pct" in ask({"utilization": 1.0, **reset}), reset
        assert ask({"utilization": 0.5, **reset}) is None, reset
    for window in ({"status": "rejected"}, {"status": "rejected", "utilization": 0.5, "reset_at": ahead}, None, 1, {}):
        assert "quota_5h_pct" in ask(window, limited_at=labs.stamp(NOW - 5)), window
    assert ask({"status": "rejected", "reset_at": labs.stamp(NOW)}) is None  # its reset has passed
    # with no reset reported, a window has passed once its whole length has, counted from the last time it was seen
    seen = {"observed_at": labs.stamp(NOW - 100), "limited_at": labs.stamp(NOW)}
    why = ask({"utilization": 1.0}, now=NOW + 5 * 3600 - 1, **seen)
    assert "quota_5h_pct" in why and why.reset_at is None, why
    assert ask({"utilization": 1.0}, now=NOW + 5 * 3600, **seen) is None
    assert "quota_5h_pct" in ask({"utilization": 1.0}, now=NOW + 9e9, observed_at="yesterday")


def test_a_reset_in_another_format_holds_for_the_later_of_two_rules():
    """A full window whose reset_at is not as the ledger writes times is full while that text sorts after now, and
    until its whole length has passed since the reading."""
    def ask(reset_at, age, now=NOW):
        tmp, home, quota = homes()
        (quota / "codex.json").write_text(json.dumps({"5h": {"utilization": 0.95, "reset_at": reset_at},
                                                      "observed_at": labs.stamp(now - age)}), encoding="utf-8")
        return reserve(home, quota, now=now)[1]
    old, day = 6 * 3600, 86400
    ahead = labs.stamp(NOW + day)
    for reset in (ahead.replace("Z", "+00:00"), ahead.replace("Z", ".123Z"), ahead[:10], "soon"):
        why = ask(reset, old)
        assert why and "quota_5h_pct" in why and reset in why and why.reset_at is None, (reset, why)
    assert "quota_5h_pct" in ask("2027-1-15T07:00:00Z", old)  # an hour ago, but it sorts after 2027-01-15T08:00:00Z
    past = ahead.replace("Z", "+00:00")
    assert ask(past, old, now=NOW + 2 * day) is None
    assert "quota_5h_pct" in ask(past, old - 2 * 3600, now=NOW + 2 * day)  # sorts before now, but read 4 hours ago


def test_refused_stage_limits():
    other = ("codex", "project-beta", "001")  # rows from another project count against the windows
    scenario(lambda home, quota: write_rows(home, (60, "used"), (60, "reserved", *other), (100, "used", *other)),
             "max_stages_5h")
    scenario(lambda home, quota: write_rows(home, *[(6 * 3600, "used", *other)] * 10), "max_stages_7d")
    scenario(lambda home, quota: write_rows(home, *[(6 * 3600, "used")] * 5), "max_stages_per_job",
             c=central(max_stages_7d=100))
    scenario(lambda home, quota: write_rows(home, (60, "used")), "max_stages_5h",
             p={"labs": {"codex": {"max_stages_5h": 1}}})  # a project that lowers a limit is held to it
    tmp, home, quota = homes()  # rows of other labs, other jobs and older than 7 days do not count where they don't
    write_rows(home, (60, "used", "other-lab", "project-alpha", "001"),
               *[(8 * 86400, "used", "codex", "project-alpha", "003")] * 9,
               *[(6 * 3600, "used", "codex", "project-alpha", "002")] * 5,
               *[(6 * 3600, "used", "codex", "project-beta", "001")] * 4)
    ids, why = reserve(home, quota, c=central(max_stages_7d=10))
    assert why is None, why


def test_release_and_use():
    tmp, home, quota = homes()
    c = central(max_stages_5h=1)
    ids, why = reserve(home, quota, c=c)
    assert why is None and "max_stages_5h" in reserve(home, quota, c=c)[1]
    labs.lab_release(ids, home=home)
    assert json.loads(ledger(home))["state"] == "released"
    ids, why = reserve(home, quota, c=c)  # a released row frees its slot
    assert why is None
    labs.lab_use(ids, home=home)
    assert json.loads(ledger(home).splitlines()[1])["state"] == "used"
    labs.lab_release(ids, home=home)  # a used row stays used
    assert json.loads(ledger(home).splitlines()[1])["state"] == "used"
    before = ledger(home)
    labs.lab_use(["nope"], home=home)
    labs.lab_release([], home=home)
    assert ledger(home) == before
    assert sorted(p.name for p in (home / "labs").iterdir()) == ["labs.lock", "ledger.jsonl"]
    tmp, home, quota = homes()
    labs.lab_use(["x"], home=home)
    assert list(home.iterdir()) == []
    tmp, home, quota = homes()  # a reserved row counts as a used one of the same age: its stage may have run
    write_rows(home, (7800, "reserved"), (7800, "used"), (18000, "reserved"))
    assert labs.counts("codex", home=home, now=NOW) == {"5h": 2, "7d": 3}
    assert "max_stages_5h" in reserve(home, quota, c=central(max_stages_5h=2))[1]
    assert reserve(home, quota, c=central(max_stages_5h=3))[1] is None


def test_a_ledger_that_cannot_be_settled_is_said_and_never_raises():
    """run is told to release a slot when nothing started: that call must not be the one that ends it."""
    def torn(folder):
        with (folder / "ledger.jsonl").open("ab") as f:
            f.write(b"\xff\xfe torn\n")

    def not_locked(folder):
        (folder / "labs.lock").unlink()
        (folder / "labs.lock").mkdir()

    def not_replaced(folder):
        (folder / "ledger.part").mkdir()
    for damage in (torn, not_locked, not_replaced):
        for settle in (labs.lab_use, labs.lab_release):
            tmp, home, quota = homes()
            ids, _ = reserve(home, quota)
            sound = ledger(home)
            damage(home / "labs")
            damaged = ledger(home)
            why = settle(ids, home=home)
            assert "ledger" in why and "stay reserved" in why, (damage, why)
            assert ledger(home) == damaged, damage  # and nothing was rewritten
            assert damage is not_replaced or labs.counts("codex", home=home, now=NOW) is None, damage
            for path in (home / "labs").iterdir():
                if path.is_dir():
                    path.rmdir()
            (home / "labs" / "ledger.jsonl").write_bytes(sound)  # mended: the slot is still held, and can be settled
            assert labs.counts("codex", home=home, now=NOW) == {"5h": 1, "7d": 1}, damage
            assert settle(ids, home=home) is None and json.loads(ledger(home))["state"] != "reserved", damage


def test_a_slot_reserved_after_a_torn_last_line_can_be_settled():
    """A writer that died left no newline: a row glued to its line would be read as damage and held for good."""
    for settle, state in ((labs.lab_use, "used"), (labs.lab_release, "released")):
        tmp, home, quota = homes()
        write_rows(home, (60, "used"))
        with (home / "labs" / "ledger.jsonl").open("ab") as f:
            f.write(b'{"id": "torn", "lab')
        ids, why = reserve(home, quota)
        assert why is None and len(ledger(home).splitlines()) == 3, ledger(home)
        settle(ids, home=home)
        lines = ledger(home).decode().splitlines()
        assert lines[1] == '{"id": "torn", "lab', lines
        assert (json.loads(lines[2])["id"], json.loads(lines[2])["state"]) == (ids[0], state), lines


def test_down_marker():
    tmp, home, quota = homes()
    assert labs.down("codex", home=home) is None and labs.reset("codex", home=home) is False
    assert not (home / "labs").exists()
    labs.mark_down("codex", "first", home=home)
    labs.mark_down("codex", "second", home=home)
    mark = labs.down("codex", home=home)
    assert mark["reason"] == "first" and mark["at"].endswith("Z")
    assert "first" in reserve(home, quota)[1]
    assert labs.reset("codex", home=home) is True and labs.reset("codex", home=home) is False
    assert labs.down("codex", home=home) is None and reserve(home, quota)[1] is None
    (home / "labs" / "codex.down").write_text("{broken", encoding="utf-8")  # a damaged marker keeps it down
    assert labs.down("codex", home=home)["reason"] and "codex.down" in reserve(home, quota)[1]
    (home / "labs" / "codex.down").write_text("[" * 100000, encoding="utf-8")
    assert labs.down("codex", home=home)["reason"]
    labs.reset("codex", home=home)
    try:
        os.symlink(home / "labs" / "nowhere", home / "labs" / "codex.down")
    except OSError:
        return print("    (no symlinks for this user: the dangling marker is not tested here)")
    labs.mark_down("codex", "refused", home=home)  # the link takes the name, so nothing is written
    assert labs.down("codex", home=home)["reason"] and "codex.down" in reserve(home, quota)[1]
    assert labs.reset("codex", home=home) is True and labs.down("codex", home=home) is None


def test_counts():
    tmp, home, quota = homes()
    assert labs.counts("codex", home=home) == {"5h": 0, "7d": 0} and not (home / "labs").exists()
    write_rows(home, (60, "used"), (60, "reserved"), (6 * 3600, "used"), (8 * 86400, "used"), (60, "released"),
               (9000, "reserved"), (60, "used", "other-lab", "project-alpha", "001"))
    assert labs.counts("codex", home=home, now=NOW) == {"5h": 3, "7d": 4}


def test_quota_status_never_raises():
    tmp, home, quota = homes()
    (quota / "codex.json").write_text("[" * 100000, encoding="utf-8")
    write_rows(home, '{"at": 1' + "0" * 400 + ', "state": "used"}', "[" * 100000)
    (home / "labs" / "codex.down").write_text("[" * 100000, encoding="utf-8")
    codex = json.loads(labs.quota_status({}, False, CENTRAL, {}, "project-alpha", home, quota))["labs"]["codex"]
    assert codex["reading"] is None and codex["counts"] == {"5h": 2, "7d": 2} and codex["down"]["reason"], codex


def test_quota_status_is_json_that_every_reader_takes():
    """json.loads takes NaN and Infinity and makes one of 1e999, and json.dumps writes them: JSON.parse then refuses the
    whole status, Claude's part too. What holds one is not usable, so it is null; a marker keeps its lab down."""
    def status(claude, reading=None, mark=None):
        tmp, home, quota = homes()
        (home / "labs").mkdir()
        for path, text in ((quota / "codex.json", reading), (home / "labs" / "codex.down", mark)):
            if text is not None:
                path.write_text(text, encoding="utf-8")
        text = labs.quota_status(claude, True, CENTRAL, {}, "project-alpha", home, quota)

        def refuse(name):
            raise AssertionError(f"not JSON: {name}")
        got = json.loads(text, parse_constant=refuse)
        return text, got, got["labs"]["codex"]
    claude = {"5h": {"utilization": 0.4, "reset_at": "2099-01-01T00:00:00Z"}, "observed_at": "2026-12-13T00:00:00Z"}
    sound = '{"5h": {"utilization": 0.5}}'
    text, got, codex = status(claude, sound, '{"at": null, "reason": "x"}')
    assert text.startswith(json.dumps({**claude, "blind": True})[:-1]), text  # as it was written before
    assert codex["reading"] == json.loads(sound) and codex["down"] == {"at": None, "reason": "x"}, codex
    for bad in ("NaN", "Infinity", "-Infinity", "1e999"):
        text, got, codex = status(claude, f'{{"5h": {{"utilization": {bad}}}, "7d": {{"utilization": 0.5}}}}',
                                  f'{{"at": {bad}, "reason": "x"}}')
        assert codex["reading"] is None and codex["down"]["reason"] and codex["down"]["at"] is None, (bad, codex)
        assert codex["counts"] == {"5h": 0, "7d": 0} and got["5h"] == claude["5h"], (bad, got)
        text, got, codex = status({"5h": {"utilization": float(bad)}}, sound)
        assert "5h" not in got and got["blind"] is True and codex["reading"] == json.loads(sound), (bad, got)
    low, high = 1, 100000  # nested just as deep as can be read: the status holds it deeper still
    while high - low > 1:
        mid = (low + high) // 2
        try:
            labs.parse('{"a": ' * mid + "1" + "}" * mid)
            low = mid
        except ValueError:
            high = mid
    for depth in range(low - 6, low + 2):
        nested = '{"a": ' * depth + "1" + "}" * depth
        assert status(claude, nested, nested)[2]["down"], depth


def test_garbage_line_fails_closed():
    for bad in ("{not json", "[1, 2]", '{"at": "x", "state": "used"}', '{"at": 1, "state": "gone"}',
                '{"at": NaN, "state": "used"}', '{"at": Infinity, "state": "used"}',
                '{"at": 1' + "0" * 400 + ', "state": "used"}', "[" * 100000,
                '{"at": 1, "state": "used"}', '{"at": 1, "state": "used", "lab": "codex"}',
                '{"at": 1, "state": "used", "lab": ["codex"], "project": "p", "job": "1"}'):
        tmp, home, quota = homes()
        write_rows(home, bad)
        ids, why = reserve(home, quota, c=central(max_stages_5h=1))
        assert ids == [] and "max_stages_5h" in why and "ledger.jsonl" in why and "cannot be read" in why, why
        assert labs.counts("codex", home=home, now=NOW) == {"5h": 1, "7d": 1}
        assert labs.counts("other-lab", home=home, now=NOW) == {"5h": 1, "7d": 1}
        ids, why = reserve(home, quota, c=central(max_stages_5h=9, max_stages_per_job=1), job="777")
        assert ids == [] and "max_stages_per_job" in why and "cannot be read" in why, why
        assert not getattr(why, "final", False), why  # nothing shows that job 777 ran: it waits
        ids, why = reserve(home, quota)
        labs.lab_use(ids, home=home)
        lines = ledger(home).decode().splitlines()
        assert lines[0] == bad and json.loads(lines[1])["state"] == "used"
    tmp, home, quota = homes()
    (home / "labs" / "ledger.jsonl").mkdir(parents=True)  # a ledger that cannot be read refuses
    ids, why = reserve(home, quota)
    assert ids == [] and why and list((home / "labs" / "ledger.jsonl").iterdir()) == []


def test_thread_race_for_last_slot():
    tmp, home, quota = homes()
    write_rows(home, (60, "used"), (60, "used"))
    go, got = threading.Barrier(2), {}

    def worker(project):
        go.wait()
        got[project] = reserve(home, quota, project=project)

    threads = [threading.Thread(target=worker, args=(p,)) for p in ("project-alpha", "project-beta")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(bool(ids) for ids, why in got.values()) == [False, True], got
    assert len(ledger(home).splitlines()) == 3


WORKER = """
import json, os, sys, time
sys.path.insert(0, sys.argv[1])
import labs
central, home, quota, project, go = json.loads(sys.argv[2]), sys.argv[3], sys.argv[4], sys.argv[5], sys.argv[6]
real = labs.lab_headroom


def headroom(*args, **kwargs):
    # Between the check and the append, wait for the other process to get here too. Under the lock it cannot, until
    # this one is done; without the lock both get here, and both have already found room.
    why = real(*args, **kwargs)
    open(f"{go}.{project}", "w").close()
    other, end = {"project-alpha": "project-beta", "project-beta": "project-alpha"}[project], time.monotonic() + 3
    while not os.path.exists(f"{go}.{other}") and time.monotonic() < end:
        time.sleep(0.005)
    return why


labs.lab_headroom = headroom
print("ready", flush=True)
while not os.path.exists(go):
    time.sleep(0.005)
print(json.dumps(labs.lab_reserve(central, {}, project, "codex", "001", "reviewer", home=home, quota_dir=quota)))
"""


def test_process_race_for_last_slot():
    tmp, home, quota = homes()
    write_rows(home, (60, "used"), (60, "used"))
    path = home / "labs" / "ledger.jsonl"  # the children read their own clock: the two rows are held now
    path.write_text("".join(json.dumps({**json.loads(line), "at": time.time()}) + "\n"
                            for line in path.read_text(encoding="utf-8").splitlines()), encoding="utf-8", newline="\n")
    go = tmp / "go"
    procs = [subprocess.Popen([sys.executable, "-c", WORKER, str(BIN), json.dumps(CENTRAL), str(home), str(quota),
                               project, str(go)], stdout=subprocess.PIPE, text=True)
             for project in ("project-alpha", "project-beta")]
    try:
        assert [p.stdout.readline().strip() for p in procs] == ["ready", "ready"]
        go.touch()
        results = [json.loads(p.communicate(timeout=60)[0]) for p in procs]
    finally:
        for p in procs:
            p.kill()  # nothing to do for one that has ended
    assert all(p.returncode == 0 for p in procs)
    assert sorted(bool(ids) for ids, why in results) == [False, True], results
    assert "max_stages_5h" in [why for ids, why in results if why][0]
    assert len(ledger(home).splitlines()) == 3


if __name__ == "__main__":
    try:
        for name, test in list(globals().items()):
            if name.startswith("test_"):
                test()
                print(f"ok  {name}", flush=True)
    finally:
        shutil.rmtree(ROOT, ignore_errors=True)
    print("all passed")
