"""The scans step (RM-011, slices 6b and 6c of reference/design/rm090-assurance.md): the container each scanner runs in,
the engine's scanner configuration, and the step that builds the trees, runs the scanners and writes scans.md.
No scanner, Docker, model or network is needed: the containers are only planned.

Run from anywhere: python factory/test_scan_step.py
"""

import re
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "bin"))
import scan  # noqa: E402
import scan_step  # noqa: E402

IMAGE = "registry.example.test/scanner@sha256:" + "1" * 64
LIMITS = {"cpus": 2, "memory_mb": 4096, "pids": 512}
DB = "2026-12-20"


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
    assert named == {p.name for p in scan_step.ENGINE.iterdir()} == {"gitleaks.toml", "osv-scanner.toml", "empty"}, named
    assert (scan_step.ENGINE / "empty").read_bytes() == b""
    assert tomllib.loads((scan_step.ENGINE / "gitleaks.toml").read_text(encoding="utf-8")) == {"extend": {"useDefault": True}}
    assert tomllib.loads((scan_step.ENGINE / "osv-scanner.toml").read_text(encoding="utf-8")) == {}


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_") and callable(test):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
