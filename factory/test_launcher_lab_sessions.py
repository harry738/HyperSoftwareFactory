"""Per-lab session folders in job containers (RM-088, design slice 4b): each lab's CLI state in its own folder on the
work volume, mounted at the config folder its route names, with the holdout's apart, and Claude's unchanged.

Run from anywhere: python factory/test_launcher_lab_sessions.py
Needs no Docker, no network and no model: plan() only builds arguments, with a stand-in for the docker command.
"""

import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

BIN = Path(__file__).resolve().parent / "bin"
TMP = Path(tempfile.mkdtemp(prefix="factory-launcher-lab-sessions-test-"))
HOME = TMP / "factory-home"
os.environ.update(FACTORY_DOCKER=f"{Path(sys.executable).as_posix()} -c pass", FACTORY_HOME=str(HOME),
                  FACTORY_JOB_IMAGE="factory-image:test", FACTORY_WORK_VOLUME="factory-work-test",
                  FACTORY_JOB_NETWORK="factory-jobs-test", FACTORY_MODEL_NETWORK="factory-model-test")
sys.path.insert(0, str(BIN))
loader = importlib.machinery.SourceFileLoader("launcher", str(BIN / "launcher"))
launcher = importlib.util.module_from_spec(importlib.util.spec_from_loader("launcher", loader))
loader.exec_module(launcher)
import proc  # noqa: E402  (the launcher put BIN on the path first)

JOB = "007-add-a-page"
CODEX = {"family": "openai", "models": {"gpt-test": "openai"}, "roles": ["reviewer-code", "holdout"],
         "projects": ["project-alpha"], "credential": "static",
         "max_stages_5h": 10, "max_stages_7d": 50, "max_stages_per_job": 5}
CENTRAL = {"runner": "docker", "containers": {"service_images": ["postgres:16"]},
           "labs": {"claude": {"family": "anthropic", "models": {"opus": "anthropic"}, "roles": "*"}, "codex": CODEX}}
STAND_IN = {"host": "egress-model-codex",
            "env": {"CODEX_TEST_BASE_URL": "http://egress-model-codex:3130", "CODEX_TEST_TOKEN": "placeholder"},
            "home": "/home/factory/.codex"}


def configure():
    """Write the central config and the project's config.json into the factory home the launcher reads."""
    folder = HOME / "projects" / "project-alpha"
    folder.mkdir(parents=True, exist_ok=True)
    (HOME / "config.json").write_text(json.dumps(CENTRAL))
    (folder / "config.json").write_text("{}")


def request(**changes):
    return {"project": "project-alpha", "job": JOB, "role": "reviewer-code",
            "command": ["claude", "-p", "review it"], "env": {"BASH_MAX_TIMEOUT_MS": "1000"}, **changes}


def plan(req, route=STAND_IN):
    """launcher.plan(req) with `route` as the stand-in codex route, removed again after."""
    proc.LAB_ROUTES["codex"] = route
    try:
        return launcher.plan(req)
    finally:
        del proc.LAB_ROUTES["codex"]


def refused(req, route=STAND_IN):
    try:
        plan(req, route)
    except launcher.Refused as e:
        return str(e)
    return None


def unnamed(args):
    """The arguments with the container's random name suffix removed."""
    return [a.rsplit("-", 1)[0] if a.startswith("factory-project-") else a for a in args]


def mounts(args):
    """{target: (subpath, readonly)} of every --mount."""
    found = {}
    for i, a in enumerate(args[:-1]):
        if a == "--mount":
            opts = args[i + 1].split(",")
            fields = dict(o.split("=", 1) for o in opts if "=" in o)
            found[fields["dst"]] = (fields["volume-subpath"], "readonly" in opts)
    return found


def test_the_claude_route_has_its_home_and_a_codex_route_at_it_is_refused():
    configure()
    assert proc.LAB_ROUTES["claude"]["home"] == "/home/factory/.claude"
    assert all("home" in route for route in proc.LAB_ROUTES.values())
    why = refused(request(lab="codex"), {**STAND_IN, "home": "/home/factory/.claude"})
    assert why and "codex" in why and "home" in why, why
    assert refused(request(lab="codex"), {**STAND_IN, "home": "/etc/codex"})


def test_a_codex_reviewer_mounts_its_own_session_folder_at_its_home():
    configure()
    found = mounts(plan(request(lab="codex"))[0])
    assert found["/home/factory/.codex"] == (f"project-alpha/sessions/codex/{JOB}", False), found
    assert "/home/factory/.claude" not in found
    subpaths = {s for s, _ in found.values()}
    assert not {f"project-alpha/sessions/{JOB}", f"project-alpha/holdout-sessions/{JOB}"} & subpaths, subpaths


def test_a_codex_holdout_mounts_a_separate_session_folder():
    configure()
    found = mounts(plan(request(lab="codex", role="holdout"))[0])
    assert found["/home/factory/.codex"] == (f"project-alpha/holdout-codex-sessions/{JOB}", False), found
    assert "/home/factory/.claude" not in found
    subpaths = {s for s, _ in found.values()}
    assert not {f"project-alpha/sessions/codex/{JOB}", f"project-alpha/sessions/{JOB}",
                f"project-alpha/holdout-sessions/{JOB}"} & subpaths, subpaths


def test_claude_stages_keep_todays_mounts():
    configure()
    run = f"project-alpha/runs/{JOB}"
    builder = launcher.plan(request(role="builder", lab="claude"))
    assert mounts(builder[0]) == {
        "/work": (f"project-alpha/worktrees/{JOB}", False), "/out": (f"{run}/builder/out", False),
        "/job": (f"{run}/builder/in", True), "/home/factory/.claude": (f"project-alpha/sessions/{JOB}", False),
        "/checks": (f"{run}/builder/checks", True), "/cache": (f"project-alpha/caches/jobs/{JOB}", False)}
    holdout = launcher.plan(request(role="holdout", lab="claude"))
    assert mounts(holdout[0]) == {
        "/work": (f"project-alpha/worktrees/{JOB}", True), "/out": (f"{run}/holdout/out", False),
        "/job": (f"{run}/holdout/in", True), "/home/factory/.claude": (f"project-alpha/holdout-sessions/{JOB}", False)}
    for role, v2 in (("builder", builder), ("holdout", holdout)):
        v1 = launcher.plan(request(role=role))
        assert unnamed(v1[0]) == unnamed(v2[0]) and v1[1:] == v2[1:], role


def test_a_malformed_home_is_refused():
    configure()
    route = {k: v for k, v in STAND_IN.items() if k != "home"}
    assert refused(request(lab="codex"), route), "a route without a home"
    for home in ("/home/factory/.claude/x", "/home/factory", "/home/factory/", "/etc/codex", "home/factory/.codex",
                 "/home/factory/../x", "/home/factory/a,readonly", 7, None, ["/home/factory/.codex"]):
        why = refused(request(lab="codex"), {**STAND_IN, "home": home})
        assert why and "home" in why, (home, why)
        assert refused(request(lab="codex", role="holdout"), {**STAND_IN, "home": home}), home
    assert refused(request(lab="codex")) is None, "the same route at /home/factory/.codex is accepted"


def test_script_and_git_roles_get_no_session_mount():
    configure()
    for role in launcher.SCRIPTS:
        command = (proc.git_command(role, JOB, *(("main", "") if role == "sync" else ()))
                   if role in launcher.GIT else ["bash", "/job/x.sh"])
        found = mounts(launcher.plan(request(role=role, command=command, env={}, lab="claude"))[0])
        assert not any(t.startswith("/home/factory/") for t in found), (role, found)
        assert not any("sessions" in s for s, _ in found.values()), (role, found)
        assert refused(request(role=role, command=command, env={}, lab="codex")), role


def folders(work):
    """Every folder under `work` but jobs/, as posix paths relative to it."""
    return {p.relative_to(work).as_posix() for p in work.rglob("*") if p.is_dir() and p.relative_to(work).parts[0] != "jobs"}


def job_folder(name):
    d = TMP / name / "project-alpha" / "jobs" / JOB
    d.mkdir(parents=True)
    (d / "spec.md").write_text("# The spec\n")
    return d


def test_stage_folders_makes_a_labs_session_folders():
    d = job_folder("codex-work")
    proc.stage_folders(d, "reviewer-code", lab="codex")
    expected = {f"runs/{JOB}/reviewer-code/in", f"runs/{JOB}/reviewer-code/out", f"sessions/{JOB}",
                f"holdout-sessions/{JOB}", f"worktrees/{JOB}", f"sessions/codex/{JOB}", f"holdout-codex-sessions/{JOB}"}
    parents = {"/".join(p.split("/")[:i]) for p in expected for i in range(1, p.count("/") + 1)}
    assert folders(d.parents[1]) == expected | parents, sorted(folders(d.parents[1]) ^ (expected | parents))


def test_stage_folders_without_a_lab_makes_no_other_labs_folders():
    d = job_folder("claude-work")
    proc.stage_folders(d, "reviewer-code")
    made = folders(d.parents[1])
    assert f"sessions/{JOB}" in made and f"holdout-sessions/{JOB}" in made
    assert not any(p.startswith(("sessions/codex", "holdout-codex-sessions")) for p in made), sorted(made)


def test_stage_folders_refuses_a_bad_lab_and_changes_nothing():
    d = job_folder("bad-lab-work")
    work = d.parents[1]
    marker = work / "runs" / JOB / "reviewer-code" / "marker"
    marker.parent.mkdir(parents=True)
    marker.write_text("before")
    before = folders(work)
    for lab in ("Codex", "1codex", "../codex", "", None):
        try:
            proc.stage_folders(d, "reviewer-code", lab=lab)
        except ValueError:
            pass
        else:
            raise AssertionError(f"lab {lab!r} was taken")
        assert marker.read_text() == "before" and folders(work) == before, lab


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
