"""The scans step (RM-011, slices 6b and 6c of reference/design/rm090-assurance.md): the container each scanner runs in,
the engine's scanner configuration, and the step that builds the trees, runs the scanners and writes scans.md.
The scanners are stand-ins and the containers are only planned: no scanner, Docker, model or network is needed.

Run from anywhere: python factory/test_scan_step.py
"""

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "bin"))
import proc  # noqa: E402
import round_record  # noqa: E402
import scan  # noqa: E402
import scan_step  # noqa: E402
from test_scan import BLOCK_ALL, history, leaks, osv, semgrep  # noqa: E402

IMAGE = "registry.example.test/scanner@sha256:" + "1" * 64
LIMITS = {"cpus": 2, "memory_mb": 4096, "pids": 512}
DB = "2026-12-20"

# the step's git reads the machine's settings, which on a developer's machine are not the engine's
for name in [name for name in os.environ if name.startswith("GIT_")]:
    del os.environ[name]
os.environ.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, LC_ALL="C")


# slice 6b: the container, as a plan

def container(command, db=None, image=IMAGE, project="demo", job="001-x"):
    return scan_step.container(project, job, command, db, image, LIMITS, "work-volume")


def every():
    """(tree, report, command, the database version it takes) of each fixed command."""
    return [(tree, name, command, DB if name == "deps" else None)
            for tree, commands in scan_step.COMMANDS.items() for name, command in commands.items()]


def options(args, name):
    return [args[i + 1] for i, a in enumerate(args) if a == name]


def refused(*args, **more):
    try:
        container(*args, **more)
    except ValueError as e:  # what the launcher reports as a refusal
        return str(e)
    raise AssertionError(f"{args} {more} was planned")


def test_a_scan_has_no_network_and_nothing_to_write_but_its_output():
    for tree, name, command, db in every():
        args = container(command, db)
        assert options(args, "--network") == ["none"], args
        mounts = {re.search(r"dst=([^,]+)", m)[1]: m for m in options(args, "--mount")}
        assert len(mounts) == len(options(args, "--mount")), args
        assert [target for target, m in mounts.items() if not m.endswith(",readonly")] == ["/out"], args
        assert all(m.startswith("type=volume,src=work-volume,") and ",volume-subpath=demo/" in m for m in mounts.values()), args
        assert "volume-subpath=demo/runs/001-x/gate/scan," in mounts["/work"], "never the tree a container wrote"
        assert "volume-subpath=demo/runs/001-x/scan/out," in mounts["/out"], args
        for flag in ("--rm", "--read-only", "--init"):
            assert flag in args, flag
        assert options(args, "--user") == ["10001:10001"] and options(args, "--cap-drop") == ["ALL"], args
        assert options(args, "--security-opt") == ["no-new-privileges:true"], args
        assert options(args, "--memory") == options(args, "--memory-swap") == ["4096m"], args
        assert options(args, "--cpus") == ["2"] and options(args, "--pids-limit") == ["512"], args
        for word in ("--privileged", "-v", "--volume", "-p", "--publish", "--device", "--env-file"):
            assert word not in args, word
        assert not any("docker.sock" in a or "PROXY" in a.upper() or "TOKEN" in a.upper() for a in args), args


def test_a_run_gets_only_the_engine_files_it_reads():
    want = {"secrets": {"/work", "/out", "/engine"}, "secrets-range": {"/work", "/out", "/engine"},
            "deps": {"/work", "/out", "/engine", "/osv"}, "sast": {"/work", "/out", "/rules"}}
    for tree, name, command, db in every():
        assert set(re.findall(r"dst=([^,]+)", " ".join(options(container(command, db), "--mount")))) == want[name], name
    deps = container(scan_step.COMMANDS["base"]["deps"], DB)
    assert any("dst=/osv,volume-subpath=demo/caches/osv/2026-12-20," in m for m in options(deps, "--mount")), deps
    assert "OSV_SCANNER_LOCAL_DB_CACHE_DIRECTORY=/osv" in options(deps, "-e"), deps


def test_the_container_runs_the_fixed_command_whatever_the_image_starts():
    for tree, name, command, db in every():
        args = container(command, db)
        at = args.index(IMAGE)
        assert options(args[:at], "--entrypoint") == [command[0]] and args[at + 1:] == command[1:], args


def test_a_command_that_is_not_one_of_the_fixed_ones_is_refused():
    secrets, deps = scan_step.COMMANDS["candidate"]["secrets"], scan_step.COMMANDS["candidate"]["deps"]
    for command in (None, [], "", " ".join(secrets), secrets[:-1], [*secrets, "--verbose"], ["sh", "-c", "true"],
                    [a.replace("candidate", "base") if a.startswith("/work") else a for a in secrets] + ["x"],
                    [a.replace("/engine/gitleaks.toml", "/work/candidate/.gitleaks.toml") for a in secrets],
                    [a.replace("/work/candidate", "/work") for a in secrets],
                    [*deps[:2], deps[2] + "; true"], [a for a in secrets if a != "--ignore-gitleaks-allow"]):
        assert "command" in refused(command, DB if command and "osv" in str(command) else None), command
    assert "command" in refused(["setup.sh"])


def test_a_dependency_scan_takes_one_database_version_and_no_other_run_takes_any():
    for tree, name, command, db in every():
        if name != "deps":
            assert "database" in refused(command, DB), name
            continue
        for bad in (None, "", ".", "..", "../2026", "a/b", "a,b", "a,readonly", "a b", "x\n", 7, "current/"):
            assert "database" in refused(command, bad), bad


def test_names_and_images_that_could_say_something_else_are_refused():
    command = scan_step.COMMANDS["base"]["secrets"]
    for bad in (None, "", ".", "..", "a/b", "../x", "a,b", "-x", "a b", "x\n"):
        assert "project" in refused(command, project=bad), bad
        assert "job" in refused(command, job=bad), bad
    digest = "sha256:" + "a" * 64
    assert container(command, image=digest) and container(command, image="localhost:5000/scan/ner:1.2@" + digest)
    for bad in (None, "", "scanner", "scanner:latest", "scanner@sha256:" + "a" * 63, "--privileged@" + digest, "@" + digest,
                "a b@" + digest, digest + "\n", digest.upper(), 7):  # a tag can name another image tomorrow
        assert "digest" in refused(command, image=bad), bad


def test_each_command_writes_its_own_report_about_its_own_tree():
    assert set(scan_step.COMMANDS) == {"candidate", "base"}
    assert set(scan_step.COMMANDS["base"]) == set(scan.KINDS)
    assert set(scan_step.COMMANDS["candidate"]) == {*scan.KINDS, scan.RANGE}
    for tree, name, command, _ in every():
        text = " ".join(command)
        assert re.findall(r"/out/\S+", text) == [f"/out/{name}.json"], text
        assert re.findall(r"/work\S*", text) == [f"/work/{'range.patch' if name == scan.RANGE else tree}"], text
        if name in ("secrets", scan.RANGE):
            code = int(command[command.index("--exit-code") + 1])
            assert scan.CODES["secrets"][code] is True, "the code scan.py reads as findings"


def test_no_command_lets_the_branch_choose_what_is_left_out():
    """Each scanner reads files of the tree that tell it what to skip, unless these say otherwise."""
    for tree, name, command, _ in every():
        words = " ".join(command).split()
        for flag in {"secrets": ("--redact", "--ignore-gitleaks-allow", "--config", "--gitleaks-ignore-path"),
                     scan.RANGE: ("--redact", "--ignore-gitleaks-allow", "--config", "--gitleaks-ignore-path"),
                     "deps": ("--offline", "--no-ignore", "--config"),
                     "sast": ("--disable-nosem", "--no-git-ignore", "--max-target-bytes=0", "--timeout=0", "--config",
                              "--metrics=off")}[name]:
            assert flag in words, (name, flag)


def test_the_engine_configuration_is_there_and_ignores_nothing():
    named = {path for _, _, command, _ in every() for path in re.findall(r"/engine/(\S+)", " ".join(command))}
    assert named == {p.name for p in scan_step.ENGINE.iterdir()} == {"gitleaks.toml", "osv.toml", "empty"}, named
    assert (scan_step.ENGINE / "empty").read_bytes() == b""
    assert tomllib.loads((scan_step.ENGINE / "gitleaks.toml").read_text(encoding="utf-8")) == {"extend": {"useDefault": True}}
    assert tomllib.loads((scan_step.ENGINE / "osv.toml").read_text(encoding="utf-8")) == {}
    assert not any(scan_step.suppression(p.name) for p in scan_step.ENGINE.iterdir()), "a change here is no suppression"


# slice 6c: the step

JOB = "001-x"
KEY = b"token = hunter2\n"  # what the stand-in for gitleaks finds


class Stopped(Exception):
    """What the gate raises when its stop file appears."""


class Scanners:
    """Stand-ins for the three tools, on the folders that container() mounts from the volume. Each leaves out what a
    branch can make the real one leave out. `instead` maps "<tree>-<report>" to a function of the report's path, run in
    its place."""
    def __init__(self, volume):
        self.volume, self.ran, self.instead, self.seen = volume, [], {}, None

    def __call__(self, command, db):
        mounts = " ".join(options(container(command, db), "--mount"))
        self.at = {target: self.volume / path for target, path in re.findall(r"dst=([^,]+),volume-subpath=([^,]+),", mounts)}
        assert all(folder.is_dir() for folder in self.at.values()), "docker refuses a subpath that is not there"
        self.trees = self.at["/work"]
        tree, name = next((t, n) for t, fixed in scan_step.COMMANDS.items() for n, c in fixed.items() if c == command)
        self.ran.append(f"{tree}-{name}")
        if self.seen:
            self.seen(tree, name)
        assert list(self.at["/out"].iterdir()) == [], "a run sees nothing of the one before"
        report = self.at["/out"] / f"{name}.json"
        if self.ran[-1] in self.instead:
            return self.instead[self.ran[-1]](report)
        return getattr(self, name.replace("-", "_"))(tree, report)

    def files(self, tree):
        top = self.trees / tree
        return [(p.relative_to(top).as_posix(), p.read_bytes()) for p in sorted(top.rglob("*")) if p.is_file()]

    def secrets(self, tree, report):
        assert (self.at["/engine"] / "gitleaks.toml").is_file()
        found = [("key", path, n) for path, data in self.files(tree)
                 for n, row in enumerate(data.split(b"\n"), 1) if b"token = " in row]
        found = [] if (self.trees / tree / ".gitleaksignore").exists() else found
        report.write_bytes(leaks(*found, tree=tree))
        return 3 if found else 0

    def secrets_range(self, tree, report):
        rows = (self.trees / "range.patch").read_bytes().split(b"\n")
        found = [("key", "range.patch", n) for n, row in enumerate(rows, 1) if b"token = " in row]
        report.write_bytes(leaks(*found, tree=None))
        return 3 if found else 0

    def deps(self, tree, report):
        found = [(path, "npm", *row.split()) for path, data in self.files(tree) if path.endswith("lock")
                 for row in data.decode().splitlines()]
        if not found:
            return 128  # and no report
        report.write_bytes(osv(*found, tree=tree))
        return 1

    def sast(self, tree, report):
        assert (self.at["/rules"] / "r.yml").is_file()
        # semgrep looks in the folder it starts in and in the one it scans, and leaves the tests out when it finds none
        ignore = [(folder / ".semgrepignore").is_file() for folder in (self.trees, self.trees / tree)]
        found = [("r", path, n, "ERROR") for path, data in self.files(tree)
                 for n, row in enumerate(data.split(b"\n"), 1) if b"eval(" in row and (all(ignore) or "tests/" not in path)]
        report.write_bytes(semgrep(*found, tree=tree))
        return 0


class Project:
    """A project's part of the work volume, with an engine clone that is somewhere else."""
    def __init__(self, repo, git, tmp):
        self.repo, self.git, self.work, self.rules = repo, git, tmp / "demo", tmp / "semgrep"
        self.round, self.raw = self.work / "jobs" / JOB / "round-1", self.work / "jobs" / JOB / "assurance" / "round-1"
        self.round.mkdir(parents=True)
        (self.work / "caches" / "osv" / DB).mkdir(parents=True)
        self.rules.mkdir()
        (self.rules / "r.yml").write_text("rules: []\n", encoding="utf-8")
        self.scanners, self.shas = Scanners(tmp), {}

    def sha(self, name):
        if name not in self.shas:
            self.shas[name] = self.git("rev-parse", name).decode().strip()
        return self.shas[name]

    def step(self, base="base", commit="tip", **more):
        """The verdict, with the runs it took in self.ran."""
        self.scanners.ran = []
        given = {"policies": BLOCK_ALL, "image": IMAGE, "db": DB, "rules": self.rules, **more}
        try:
            return scan_step.step(self.scanners, repo=self.repo, work=self.work, job=JOB, number=1, base=self.sha(base),
                                  commit=self.sha(commit), **given)
        finally:
            self.ran = self.scanners.ran
            assert not (self.work / "runs" / JOB / "gate" / "scan").exists(), "the trees are deleted whatever happens"
            assert not (self.work / "runs" / JOB / "scan").exists(), "and so are the run's folders"

    def record(self, name="scans.md"):
        return (self.round / name).read_bytes().decode()

    def findings(self, name="scans"):
        return json.loads((self.raw / name / "scans.json").read_bytes())["findings"]


@contextlib.contextmanager
def project(*commits):
    with history(b"subject", *commits) as (repo, git, _), tempfile.TemporaryDirectory(prefix="scan-step-") as tmp:
        yield Project(repo, git, Path(tmp))


def two(base, tip):
    """The commits of a branch with one commit, given the files of the base and what the branch changes."""
    return (b"base", [], base), (b"tip", [b"base"], tip)


def test_a_clean_branch_passes_and_the_record_says_what_was_compared():
    with project(*two({"a.py": b"x = 1\n"}, {"b.py": b"y = 2\n"})) as p:
        assert p.step() == "PASS", p.record()
        assert round_record.read_gate(p.round / "scans.md") == {
            "SCANS": "PASS", "COMMIT": p.sha("tip"), "BASE": p.sha("base"), "DB_VERSION": DB}
        assert p.ran == ["base-secrets", "base-deps", "base-sast", "candidate-secrets", "candidate-secrets-range",
                         "candidate-deps", "candidate-sast"], p.ran


def test_a_new_secret_with_a_file_to_hide_it_fails():
    """The design's own case: the ignore file changes nothing of the scan, and is a failure by itself."""
    with project(*two({"a.py": b"x = 1\n"}, {"a.py": b"x = 1\n" + KEY, ".gitleaksignore": b"a.py:key:2\n"})) as p:
        assert p.step() == "FAIL"
        text = p.record()
        assert "suppression added: `.gitleaksignore`" in text and "| secrets | `key` | `a.py` | 2 |" in text, text
        assert [f["path"] for f in p.findings()["secrets"]["blocking"]] == ["a.py"], p.findings()
    with project(*two({"a.py": b"x = 1\n"}, {".gitleaksignore": b"a.py:key:2\n"})) as p:
        assert p.step() == "FAIL", "with nothing to hide, too"


def test_each_way_to_add_a_suppression_fails_and_taking_one_out_does_not():
    old = {"a.py": b"x = 1\n", "sub/.semgrepignore": b"one\ntwo\n", "rules": b"[allowlist]\npaths = ['.*']\n"}
    marker = b"x = 1  # gitleaks" + b":allow\n"  # in two parts, or this file would be a failure too
    adds = [{"sub/deep/.gitleaks.toml": b"x\n"}, {"osv-scanner.toml": b""}, {"sub/.semgrepignore": b"one\n"},
            {"rules": None, ".gitleaks.toml": old["rules"]}, {".gitleaksignore": (b"120000", b"rules")},
            {"sub/.semgrepignore": (b"755", old["sub/.semgrepignore"])}, {".Gitleaksignore": b"x\n"},
            {".semgrepignore/a.py": b"x = 1\n"}, {"a.py": marker}]
    not_one = [{"sub/.semgrepignore": None}, {"b.gitleaksignore": b"x\n"}, {"gitleaks.toml": b"x\n"}]
    with project((b"base", [], old), *((b"tip%d" % n, [b"base"], change) for n, change in enumerate(adds + not_one))) as p:
        for n, change in enumerate(adds + not_one):
            verdict = p.step(commit=f"tip{n}")
            assert verdict == ("FAIL" if change in adds else "PASS"), (change, p.record())
            assert ("suppression added" in p.record()) == (change in adds), (change, p.record())
    # one that the base has taken out since is not added by a branch that still has it
    with project((b"old", [], old), (b"base", [b"old"], {"sub/.semgrepignore": None}), (b"tip", [b"old"], {"b.py": b"y\n"})) as p:
        assert p.step() == "PASS", p.record()
    # the marker is in the history when a later commit takes it out; the one of the base is not the branch's
    with project((b"base", [], {"b.py": marker}), (b"one", [b"base"], {"a.py": marker}), (b"tip", [b"one"], {"a.py": None})) as p:
        assert p.step() == "FAIL" and "`a.py:1`" in p.record(), p.record()
        assert p.step(base="one") == "PASS", p.record()


def test_a_suppression_of_the_base_hides_nothing_new():
    """The files the base already has are not in the trees, and semgrep's own list of folders to skip is off."""
    base = {".gitleaksignore": b"x\n", ".semgrepignore": b"*\n", "tests/a.py": b"x = 1\n"}
    with project(*two(base, {"tests/a.py": b"eval(x)\n" + KEY})) as p:
        assert p.step() == "FAIL"
        assert "suppression" not in p.record(), p.record()
        assert {kind: len(found["blocking"]) for kind, found in p.findings().items()} == {"secrets": 1, "deps": 0, "sast": 1}


def test_only_what_is_new_blocks_and_what_was_there_is_for_the_engine_only():
    base = {"old.py": KEY + b"eval(x)\n", "npm.lock": b"left-pad 1.0.0 V-1 9.8\n"}
    with project(*two(base, {"new.py": b"x = 1\n"})) as p:
        assert p.step() == "PASS", p.record()
        assert "old.py" not in p.record() and "V-1" not in p.record(), p.record()
        assert {kind: len(found["known"]) for kind, found in p.findings().items()} == {"secrets": 1, "deps": 1, "sast": 1}
        assert "| deps | block | critical | 0 | 0 | 1 |" in p.record(), p.record()
        assert {f.name for f in (p.raw / "scans").iterdir()} == {"scans.json", *(f"{ran}.json" for ran in p.ran)}
    with project(*two(base, {"npm.lock": b"left-pad 1.0.0 V-1 9.8\nleft-pad 1.0.0 V-2 7.5\nleft-pad 1.0.0 V-3 2.0\n"})) as p:
        assert p.step(policies={**BLOCK_ALL, "deps": {"block_at": "high"}}) == "FAIL"
        text = p.record()
        assert "| deps | `V-2` | `npm.lock` |  | `high` | `npm left-pad 1.0.0` |" in text, text
        assert "V-3" not in text and "| deps | block_at high | low | 1 | 0 | 0 |" in text, "new, and not blocking"
        assert {f["rule"] for f in p.findings()["deps"]["new"]} == {"V-2", "V-3"}, p.findings()


def test_no_record_holds_the_secret():
    with project(*two({"a.py": KEY}, {"b.py": KEY})) as p:
        assert p.step() == "FAIL"
        for file in (p.round / "scans.md", *(p.raw / "scans").iterdir()):
            assert b"hunter2" not in file.read_bytes(), file


def test_a_secret_added_and_removed_again_fails():
    with project((b"base", [], {"a.py": b"x = 1\n"}), (b"one", [b"base"], {"k.py": KEY}), (b"tip", [b"one"], {"k.py": None})) as p:
        assert p.step() == "FAIL" and "| secrets | `key` | `k.py` | 1 |" in p.record(), p.record()


def test_a_tree_holds_every_file_as_git_stores_it():
    """git archive leaves out what the branch marks export-ignore, and rewrites what it marks in other ways."""
    files = {".gitattributes": b"hidden.py export-ignore\nsub export-ignore\nstamp export-subst\n"
                               b"wide working-tree-encoding=UTF-16\n*.txt text eol=crlf\n* ident\n",
             "hidden.py": KEY, "sub/k.py": KEY, "stamp": b"$Format:%H$ $Id$\n", "wide": KEY, "a.txt": b"one\ntwo\n",
             "bin": b"\0\r\n\xff", "empty": b"", "d\u00e9j\u00e0 vu.py": b"x\n", "run.sh": (b"755", b"true\n")}
    with project(*two({"a.py": b"x\n"}, files)) as p, tempfile.TemporaryDirectory() as tmp:
        with tarfile.open(fileobj=io.BytesIO(p.git("archive", "tip"))) as tar:
            names = {m.name: tar.extractfile(m).read() for m in tar if m.isfile()}
        assert "hidden.py" not in names and "sub/k.py" not in names and names["wide"] != KEY, "what this is about"
        scan_step.write_tree(p.repo, p.sha("tip"), Path(tmp) / "tree")
        got = {f.relative_to(Path(tmp) / "tree").as_posix(): f.read_bytes() for f in (Path(tmp) / "tree").rglob("*") if f.is_file()}
        assert got == {".semgrepignore": b"", "a.py": b"x\n",
                       **{path: data[1] if isinstance(data, tuple) else data for path, data in files.items()}}, got
        assert p.step() == "FAIL"
        assert {f["path"] for f in p.findings()["secrets"]["blocking"]} >= {"hidden.py", "sub/k.py", "wide"}, p.findings()


def test_links_and_submodules_are_left_out_and_counted():
    other = b"1" * 40
    with project(*two({"a.py": b"x\n"}, {"link": (b"120000", b"../../outside"), "folder": (b"120000", b"/")})) as p, \
            tempfile.TemporaryDirectory() as tmp:
        tree = p.git("mktree", input=b"160000 commit %s\tmodule\n120000 blob %s\tlink\n" % (
            other, p.git("rev-parse", "tip:link").strip())).decode().strip()
        assert scan_step.write_tree(p.repo, tree, Path(tmp) / "t") == {"links": 1, "submodules": 1}
        assert [f.name for f in (Path(tmp) / "t").iterdir()] == [".semgrepignore"]
        assert p.step() == "PASS", p.record()
        assert "2 links and 0 submodules" in p.record(), p.record()


def test_a_path_that_leaves_the_tree_or_hides_in_it_fails():
    with project(*two({"a.py": b"x\n"}, {"b.py": b"y\n"})) as p:
        inner = p.git("rev-parse", "tip^{tree}").strip()
        for name in (b"..", b".", b".git", b".GIT"):  # gitleaks skips a folder called .git
            tree = p.git("mktree", input=b"040000 tree %s\t%s\n" % (inner, name)).strip().decode()
            p.shas["odd"] = p.git("-c", "user.name=t", "-c", "user.email=t@example.test", "commit-tree", "-m", "odd", "-p",
                                  "base", tree).strip().decode()
            assert p.step(commit="odd") == "FAIL" and "cannot be scanned" in p.record(), (name, p.record())
            assert not list(p.work.rglob("a.py")), name


def test_two_files_with_one_name_fail():
    """git lists both, and the second would take the place of the first."""
    with project(*two({"a.py": KEY}, {"a.py": b"x\n"})) as p, tempfile.TemporaryDirectory() as tmp:
        tree = p.git("mktree", input=b"".join(b"100644 blob %s\ta.py\n" % p.git("rev-parse", f"{name}:a.py").strip()
                                              for name in ("base", "tip"))).decode().strip()
        try:
            scan_step.write_tree(p.repo, tree, Path(tmp) / "t")
        except FileExistsError:
            return
        raise AssertionError([f.read_bytes() for f in (Path(tmp) / "t").iterdir()])


def test_what_moves_in_the_clone_does_not_change_the_result():
    """The engine names two commits. A ref with another commit in it, or one that replaces a commit, is not read."""
    with project((b"base", [], {"a.py": b"x\n"}), (b"tip", [b"base"], {"a.py": b"x\n" + KEY}), (b"clean", [b"base"], {})) as p:
        assert p.step() == "FAIL"
        before = {f.name: f.read_bytes() for f in (p.raw / "scans").iterdir()}
        shutil.rmtree(p.work / "caches" / "scan")
        tip = p.sha("tip")  # p.step goes on naming the two commits it named above
        p.git("replace", tip, "clean")
        p.git("replace", p.git("--no-replace-objects", "rev-parse", f"{tip}^{{tree}}").decode().strip(),
              p.git("rev-parse", "base^{tree}").decode().strip())
        for name in ("tip", "base"):
            p.git("update-ref", f"refs/heads/{name}", "clean")
        assert p.step() == "FAIL" and {f.name: f.read_bytes() for f in (p.raw / "scans").iterdir()} == before, p.record()


def test_a_commit_is_a_full_hash():
    with project(*two({}, {"a.py": KEY})) as p:
        for bad in ("tip", "HEAD", "", None, p.git("rev-parse", "--short", "tip").decode().strip(), "--output=x",
                    p.git("rev-parse", "tip").decode()):
            p.shas["tip"] = bad
            try:
                p.step()
            except ValueError as e:
                assert "hash" in str(e), e
            else:
                raise AssertionError(bad)
            assert not (p.round / "scans.md").exists()


def delete_object(p, name):
    oid = p.sha(name)
    file = p.repo / ".git" / "objects" / oid[:2] / oid[2:]
    file.chmod(0o600)  # Windows: a read-only file cannot be deleted
    file.unlink()


def test_a_git_that_fails_is_never_a_clean_scan():
    with project(*two({"a.py": b"x\n"}, {"b.py": b"y\n"})) as p:
        p.shas["tip"] = "1" * 40
        assert p.step() == "FAIL" and "git ls-tree failed" in p.record(), p.record()
    with project(*two({"a.py": b"x\n", "old": b"old\n"}, {"b.py": b"y\n"})) as p:
        delete_object(p, "base:old")  # git cat-file says so and exits 0
        assert p.step() == "FAIL" and "git cat-file" in p.record() and p.ran == [], p.record()
    # git log writes the last commit whole and dies on the one before it: what it wrote reads as a whole patch
    with project((b"base", [], {"a.py": b"x\n"}), (b"one", [b"base"], {"k.py": KEY}), (b"two", [b"one"], {"k.py": None}),
                 (b"tip", [b"two"], {"z.py": b"z\n"})) as p:
        delete_object(p, "one:k.py")
        cut = subprocess.run(["git", "-C", str(p.repo), *scan.LOG, "base..tip"], capture_output=True)
        assert cut.returncode and [text for _, _, text in scan.added_lines(cut.stdout).values()] == [b"z"], cut
        assert p.step() == "FAIL" and "git log failed" in p.record(), p.record()


def test_what_is_too_large_to_read_fails():
    limit, scan_step.SIZE_LIMIT = scan_step.SIZE_LIMIT, 500
    try:
        with project((b"base", [], {"a.py": b"x\n"}), (b"one", [b"base"], {"big": b"x\n" * 251}), (b"tip", [b"one"], {"big": None})) as p:
            assert p.step(commit="one") == "FAIL" and "too large to scan: 'big'" in p.record(), p.record()
            assert p.step() == "FAIL" and "range.patch is too large" in p.record(), "it is in the history"
    finally:
        scan_step.SIZE_LIMIT = limit


def test_a_run_that_fails_or_leaves_no_report_fails():
    def writes(code, data=None):
        def run(report):
            if data is not None:
                report.write_bytes(data)
            return code
        return run

    def folder(report):
        report.mkdir()
        return 0
    with project(*two({"a.py": b"x\n"}, {"b.py": b"y\n"})) as p:
        assert p.step() == "PASS"  # and the base is in the cache
        for ran, run in [("candidate-secrets", writes(124)), ("candidate-secrets", writes(1, b"[]")), ("candidate-sast", writes(0)),
                         ("candidate-secrets-range", writes(0)), ("candidate-deps", writes(1)), ("candidate-deps", writes(127, b"{}")),
                         ("candidate-deps", writes(2)), ("candidate-sast", writes(None, semgrep())), ("candidate-secrets", folder),
                         ("candidate-sast", writes(0, b'{"results": [], "errors"'))]:
            p.scanners.instead = {ran: run}
            assert p.step() == "FAIL" and "could not be read" in p.record(), (ran, p.record())
            assert p.ran[-1] == "candidate-sast", "the builder is told what the others found, too"
        if not proc.WINDOWS:
            (p.work / "clean.json").write_bytes(b"[]")
            p.scanners.instead = {"candidate-secrets": lambda report: report.symlink_to(p.work / "clean.json") or 0}
            assert p.step() == "FAIL", "a link is not a report"
        limit, scan_step.REPORT_LIMIT = scan_step.REPORT_LIMIT, 100
        try:
            p.scanners.instead = {"candidate-secrets": writes(0, b"[" + b" " * 100 + b"]")}
            assert p.step() == "FAIL" and "there is no report" in p.record(), p.record()
        finally:
            scan_step.REPORT_LIMIT = limit

        def cannot(report):
            raise OSError("no launcher")
        p.scanners.instead = {"candidate-deps": cannot}
        assert p.step() == "FAIL" and "no launcher" in p.record(), p.record()


def test_a_stop_leaves_no_verdict_and_no_tree():
    with project(*two({"a.py": b"x\n"}, {"b.py": b"y\n"})) as p:
        assert p.step() == "PASS" and p.step(merge=True) == "PASS"

        def stop(report):
            raise Stopped("the stop file appeared")
        p.scanners.instead = {"candidate-deps": stop}
        try:
            p.step()
        except Stopped:
            pass
        else:
            raise AssertionError("the gate decides what a stop means")
        assert not (p.round / "scans.md").exists(), "the PASS of an earlier run would read as this one's"
        assert (p.round / "merge-scans.md").exists() and list((p.work / "caches" / "scan").rglob("*.json"))


def test_what_a_killed_gate_left_is_not_scanned():
    with project(*two({"a.py": b"x\n"}, {"b.py": b"y\n"})) as p:
        for left in ("gate/scan/candidate", "gate/scan/base", "scan/out", "scan/in/rules"):
            (p.work / "runs" / JOB / left).mkdir(parents=True)
            (p.work / "runs" / JOB / left / "old.py").write_bytes(KEY)
        assert p.step() == "PASS", p.record()


def test_the_merge_gate_has_a_record_of_its_own():
    with project(*two({"a.py": b"x\n"}, {"b.py": KEY})) as p:
        assert p.step(commit="base") == "PASS" and p.step(merge=True) == "FAIL"
        assert round_record.read_gate(p.round / "scans.md")["SCANS"] == "PASS"
        assert round_record.read_gate(p.round / "merge-scans.md")["SCANS"] == "FAIL"
        assert p.findings()["secrets"]["new"] == [] and p.findings("merge-scans")["secrets"]["new"], p.findings()


def test_the_base_is_scanned_once_for_what_it_was_scanned_with():
    first = ["base-secrets", "base-deps", "base-sast"]
    with project((b"base", [], {"a.py": KEY}), (b"tip", [b"base"], {"b.py": b"y\n"}), (b"next", [b"base"], {"c.py": b"z\n"})) as p:
        assert p.step() == "PASS" and p.ran[:3] == first
        assert p.step() == "PASS" and p.step(merge=True) == "PASS", p.record()
        assert not [ran for ran in p.ran if ran.startswith("base")], p.ran
        other = IMAGE.replace("1", "2")
        (p.work / "caches" / "osv" / "2026-12-21").mkdir()
        for what in ({"image": other}, {"db": "2026-12-21"}, {"base": "next", "commit": "next"}):
            assert p.step(**what) == "PASS" and p.ran[:3] == first, (what, p.ran)
            assert p.step(**what) == "PASS" and p.ran[0] == "candidate-secrets", (what, p.ran)
        (p.rules / "more.yml").write_text("rules: []\n", encoding="utf-8")
        assert p.step() == "PASS" and p.ran[:3] == first, "the project's rules are others"
        engine, scan_step.ENGINE = scan_step.ENGINE, p.work / "engine"
        try:
            shutil.copytree(engine, scan_step.ENGINE)
            assert p.step() == "PASS" and p.ran[0] == "candidate-secrets", "the same files in another place"
            (scan_step.ENGINE / "gitleaks.toml").write_text("# other\n", encoding="utf-8")
            assert p.step() == "PASS" and p.ran[:3] == first, "the engine's configuration is another"
        finally:
            scan_step.ENGINE = engine
        for module in (scan, scan_step):  # an update of the engine: other commands, or other fingerprints
            file, module.__file__ = module.__file__, str(p.work / "other.py")
            try:
                (p.work / "other.py").write_text(f"# {module.__name__}\n", encoding="utf-8")
                assert p.step() == "PASS" and p.ran[:3] == first, module
            finally:
                module.__file__ = file


def test_a_cached_base_that_is_not_whole_is_scanned_again():
    with project(*two({"a.py": KEY}, {"b.py": b"y\n"})) as p:
        assert p.step() == "PASS"
        (cached,) = (p.work / "caches" / "scan").rglob("secrets.json")
        good = cached.read_bytes()
        for bad in (b"", good[:-1], b"[]", b"null", b'{"x": []}', b'{"x": [1]}', good.replace(b"{", b"{" + good[1:-1] + b", ")):
            cached.write_bytes(bad)
            assert p.step() == "PASS" and p.ran[:2] == ["base-secrets", "candidate-secrets"], (bad, p.ran)
            assert cached.read_bytes() == good, bad
        assert [f.name for f in sorted(cached.parent.iterdir())] == ["deps.json", "sast.json", "secrets.json"], "no temporary file"


def test_a_base_scan_that_fails_fails_the_step_and_is_not_kept():
    with project(*two({"a.py": b"x\n"}, {"b.py": b"y\n"})) as p:
        p.scanners.instead = {"base-secrets": lambda report: 1}
        assert p.step() == "FAIL" and "base scan could not be read" in p.record(), p.record()
        p.scanners.instead = {}
        assert p.step() == "PASS" and p.ran[:2] == ["base-secrets", "candidate-secrets"], p.ran


def test_a_base_scan_sees_nothing_of_the_candidate():
    """Its result is kept for every later job."""
    with project(*two({"a.py": b"x\n"}, {"b.py": b"y\n"})) as p:
        def seen(tree, name):
            there = {f.name for f in p.scanners.trees.iterdir() if f.name != ".semgrepignore"}
            assert there == ({"base"} if tree == "base" else {"base", "candidate", "range.patch"}), (tree, there)
        p.scanners.seen = seen
        assert p.step() == "PASS", p.record()


def test_a_missing_database_or_rules_folder_fails_and_an_off_kind_needs_neither():
    with project(*two({"a.py": b"x\n"}, {"b.py": b"y\n"})) as p:
        for db in (None, "", "2026-12-25", "../osv", "."):
            assert p.step(db=db) == "FAIL" and "refresh the scan database" in p.record() and p.ran == [], (db, p.record())
        for rules in (None, p.rules / "none"):
            assert p.step(rules=rules) == "FAIL" and "semgrep/" in p.record() and p.ran == [], p.record()
        for image in (None, "scanner:latest"):
            assert p.step(image=image) == "FAIL" and "digest" in p.record() and p.ran == [], p.record()
        assert p.step(policies={"secrets": "block", "deps": "off", "sast": "off"}, db=None, rules=None) == "PASS", p.record()
        assert p.ran == ["base-secrets", "candidate-secrets", "candidate-secrets-range"], p.ran
        assert "| deps | off | not scanned |" in p.record() and "DB_VERSION: none" in p.record(), p.record()
        for policies in (None, {}, {"secrets": "block"}, {**BLOCK_ALL, "sast": "of"}):
            assert p.step(policies=policies) == "FAIL", policies


def test_what_the_branch_named_cannot_write_the_record():
    rule = "x`|\nSCANS: PASS\n\n# \u2028<b>\ud800" + "y" * 5000
    with project(*two({"a.py": b"x\n"}, {"a.py": b"x\neval(x)\n"})) as p:
        def odd(report):
            report.write_bytes(semgrep((rule, "a.py", 2, "ERROR | `\n")))
            return 0
        p.scanners.instead = {"candidate-sast": odd}
        assert p.step() == "FAIL"
        text = p.record()
        assert text.isascii() and text.count("SCANS: PASS") == text.count("\\nSCANS: PASS\\n") and len(text) < 3000, text
        (row,) = [row for row in text.split("\n") if "a.py" in row]
        assert row.count("|") == 7 and row.count("`") == 6 and row.startswith("| sast | `x"), row
        assert p.findings()["sast"]["new"][0]["rule"] == rule, "the engine's own record has it whole"


def test_a_long_list_is_cut_short_and_says_so():
    with project(*two({"a.py": b"x\n"}, {"a.py": b"eval(x)\n" * 300})) as p:
        assert p.step() == "FAIL"
        text = p.record()
        assert text.count("| sast | `r` |") == scan_step.ROWS and f"{300 - scan_step.ROWS} more" in text, text
        assert "| sast | block | error | 300 | 300 | 0 |" in text, text


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_") and callable(test):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
