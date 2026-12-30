"""The onboarding wizard: the readiness rows that can be fixed, and their fixes.

`factory setup <project>` asks before each fix; `factory setup <project> --fix <id>` applies one (the
dashboard's Fix button runs that after the operator confirms). Reading is done by `rows()`, whose one write
changes nothing; only `fix()` changes anything. Settings fixes use whichever login gh has. A setting this
login cannot read is not changed: the row says to run the wizard under an admin login, because a change
built on a setting nobody read could loosen it. No token is asked for or printed.
"""

import difflib
import hashlib
import json
import os
import re
import shlex
import subprocess
import tempfile
from fnmatch import fnmatchcase
from pathlib import Path
from urllib.parse import quote

import proc  # factory/bin/proc.py: the risk_tiers check the gate also asks

GH = shlex.split(os.environ.get("FACTORY_GH", "gh"))
BRANCH = "factory/onboarding"  # the onboarding PR's branch
METHODS = {"merge": "allow_merge_commit", "squash": "allow_squash_merge", "rebase": "allow_rebase_merge"}
WIDE = ("delete_repo", "site_admin")  # with every admin:* scope: more than a project token needs
NEED = "Contents, Issues, Pull requests and Actions: read and write, and Checks: read, on this repo only"
MARK = "# The command below was written by `factory setup`; CI runs the same one.\n"  # read back by command_in()
ADMIN = "run `factory setup {name}` under a gh login with Administration: read and write (without the project's GH_TOKEN)"


def gh(repo, *args, data=None):
    """(ok, stdout, stderr) of one gh call in the clone, so {owner}/{repo} is the clone's origin."""
    try:
        proc.guard_gh(args, data, cwd=repo)  # RM-011: the onboarding PR and settings writes
        done = subprocess.run([*GH, *args], cwd=repo, input=data, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=60)
    except (OSError, subprocess.SubprocessError, proc.PublishRefused) as e:
        return False, "", str(e)
    return done.returncode == 0, done.stdout, done.stderr


def gh_json(repo, *args):
    ok, out, _ = gh(repo, *args)
    try:
        return json.loads(out) if ok else None
    except ValueError:
        return None


def git(repo, *args):
    env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
    env["GIT_TERMINAL_PROMPT"] = "0"  # a push that needs a password fails instead of waiting for one
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env)


def python_tests(repo):
    """Whether git tracks a test_*.py or *_test.py at any depth. Untracked and ignored files do not count."""
    try:
        listed = git(repo, "ls-files", "-z")
    except OSError:
        return False
    if listed.returncode != 0:
        return False  # the files cannot be listed: the other markers decide
    names = (f.rsplit("/", 1)[-1] for f in listed.stdout.split("\0"))
    return any(fnmatchcase(n, "test_*.py") or fnmatchcase(n, "*_test.py") for n in names)


def detect(repo):
    """The project's install step and checks, from its markers, first match wins: {"kind", "setup", "checks"},
    or None. setup is None when nothing needs installing. The wizard offers these for checks.sh, setup.sh and
    the CI workflow, so all three run the same."""
    try:
        package = json.loads((repo / "package.json").read_text(encoding="utf-8")) if (repo / "package.json").exists() else {}
    except ValueError:
        package = {}
    scripts = package.get("scripts") if isinstance(package, dict) else None
    test = scripts.get("test") if isinstance(scripts, dict) else None
    if isinstance(test, str) and "no test specified" not in test:  # npm init's placeholder only fails
        if (repo / "pnpm-lock.yaml").exists():
            return {"kind": "corepack", "setup": "pnpm install --frozen-lockfile", "checks": "pnpm test"}
        if (repo / "yarn.lock").exists():
            return {"kind": "corepack", "setup": "yarn install --frozen-lockfile", "checks": "yarn test"}
        locked = any((repo / f).exists() for f in ("package-lock.json", "npm-shrinkwrap.json"))
        return {"kind": "node", "setup": "npm ci" if locked else "npm install", "checks": "npm test"}
    if (repo / "go.mod").exists():
        return {"kind": "go", "setup": None, "checks": "go test ./..."}
    if (repo / "Cargo.toml").exists():
        return {"kind": "rust", "setup": None, "checks": "cargo test"}
    if (repo / "pytest.ini").exists() or python_tests(repo):
        need = "python -m pip install pytest -r requirements.txt" if (repo / "requirements.txt").exists() else "python -m pip install pytest"
        return {"kind": "python", "setup": need, "checks": "python -m pytest"}
    return None


def command_in(path):
    """The command a file written by the wizard runs, or None when someone else wrote it."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError):  # missing, or not UTF-8: written by hand
        return None
    return text.split(MARK, 1)[1].strip() or None if MARK in text else None


# ---- files ----------------------------------------------------------------------------------------------

def checks_sh(template, command):
    """The template checks.sh with its failing placeholder replaced by the command."""
    keep = template.split("# ponytail: fails until set up")[0].rstrip()
    return f"{keep}\n\n{MARK}{command}\n"


def setup_sh(command):
    return f"#!/usr/bin/env bash\n# Runs once per worktree before the first stage.\nset -euo pipefail\n\n{MARK}{command}\n"


LANG_STEP = {
    "node": "      - uses: actions/setup-node@v5\n        with:\n          node-version: lts/*\n",
    "corepack": "      - uses: actions/setup-node@v5\n        with:\n          node-version: lts/*\n      - run: corepack enable\n",
    "go": "      - uses: actions/setup-go@v6\n        with:\n          go-version-file: go.mod\n",
    "python": "      - uses: actions/setup-python@v6\n        with:\n          python-version: \"3.x\"\n",
    "rust": "",  # ponytail: ubuntu-latest has cargo; add dtolnay/rust-toolchain when a project pins one
}


def run_step(command):
    """A workflow step running the command, as a literal block, so no character in it is read as YAML."""
    return "      - run: |\n" + "".join(f"          {line}\n" for line in command.splitlines() if line.strip())


def workflow(base, kind, install, checks):
    step = run_step(install) if install else ""
    return (f"# The project's checks, written by `factory setup`. The factory's gate runs the same command.\n"
            f"name: checks\non:\n  push:\n    branches: [{base}]\n  pull_request:\npermissions:\n  contents: read\n"
            f"jobs:\n  checks:\n    runs-on: ubuntu-latest\n    timeout-minutes: 30\n    steps:\n"
            f"      - uses: actions/checkout@v5\n{LANG_STEP[kind]}{step}{run_step(checks)}")


def agents_md(name, checks):
    run = f"The project's checks. CI and the factory's gate run the same:\n\n```bash\n{checks}\n```\n\n" if checks else ""
    return (f"# {name}: rules for agents\n\n## Build and test\n\n{run}"
            "- Fill in: how to build, and anything the checks need.\n\n## Rules\n\n"
            "- Fill in: what an agent must never change, the code style, and how commits are written.\n")


def context_md(name):
    return (f"# {name}\n\n## What it is\n\nFill in: what the product does, and for whom.\n\n## Hard rules\n\n"
            "Fill in: what must never break (data, money, security). The Dev council reads this file.\n")


ADR, ADR_DIRS = "docs/adr/0000-template.md", ("docs/adr", "docs/decisions")


def adr_md():
    return ("# NNNN: Title\n\nWrite one when a choice is hard to undo or a newcomer would ask why it was made.\n\n"
            "## Status\n\nProposed, accepted, or superseded by NNNN.\n\n## Context\n\nFill in: the problem and what "
            "constrains it.\n\n## Decision\n\nFill in: what was chosen.\n\n## Consequences\n\nFill in: what gets easier, "
            "what gets harder, and what it rules out.\n")


def has_adr(repo, base):
    """Whether the repo has a Markdown file under docs/adr/ or docs/decisions/, in the clone or on GitHub's base."""
    for d in ADR_DIRS:
        if (repo / d).is_dir() and any((repo / d).glob("*.md")):
            return True
        listed = on_github(repo, d, base)
        if isinstance(listed, list) and any(isinstance(f, dict) and fnmatchcase(f.get("name", ""), "*.md") for f in listed):
            return True
    return False


# ---- branch protection ------------------------------------------------------------------------------------

def read_protection(repo, base):
    """("set", the GET body), ("none", None) when GitHub says the branch is not protected, or ("unknown", why).
    Only "none" may be built on from nothing: a 403, any other 404 or a timeout says nothing about what is set."""
    ok, out, err = gh(repo, "api", f"repos/{{owner}}/{{repo}}/branches/{quote(base, safe='')}/protection")
    if ok:
        try:
            body = json.loads(out)
            return ("set", body) if isinstance(body, dict) else ("unknown", "an unreadable answer")
        except ValueError:
            return "unknown", "an unreadable answer"
    if "Branch not protected" in err:
        return "none", None
    return "unknown", (err.strip().splitlines() or ["gh failed"])[-1]


def logins(block):
    """A GET protection user/team/app list as the PUT body wants it."""
    block = block or {}
    return {"users": [u["login"] for u in block.get("users", [])], "teams": [t["slug"] for t in block.get("teams", [])],
            "apps": [a["slug"] for a in block.get("apps", [])]}


def protection_gaps(current):
    """What the base branch's protection lacks, as words; [] when it has all of it. current is the GET body or None."""
    if current is None:
        return ["no protection"]
    status = current.get("required_status_checks") or {}
    gaps = []
    if not current.get("required_pull_request_reviews"):
        gaps.append("no PR required")
    if not (status.get("checks") or status.get("contexts")):
        gaps.append("no required check")
    if (current.get("allow_force_pushes") or {}).get("enabled"):
        gaps.append("force-pushes allowed")
    if (current.get("allow_deletions") or {}).get("enabled"):
        gaps.append("deletion allowed")
    return gaps


def protection_body(current, runs):
    """The PUT body: the current protection, tightened. Nothing is removed or relaxed: a PR is required
    (0 approvals when there was no review rule), the CI checks that run on PRs are added to the required
    ones, and force-pushes and deletion are forbidden. current is a GET body that was read, or None when
    GitHub said there is none. runs: [(name, app id)]."""
    current = current or {}
    on = lambda key: bool((current.get(key) or {}).get("enabled"))
    status = current.get("required_status_checks") or {}
    checks = [{k: c[k] for k in ("context", "app_id") if c.get(k) is not None} for c in status.get("checks") or []]
    checks += [{"context": c} for c in status.get("contexts") or [] if c not in {x["context"] for x in checks}]
    for name, app in runs:
        if name not in {c["context"] for c in checks}:
            checks.append({"context": name, "app_id": app} if app else {"context": name})
    reviews = current.get("required_pull_request_reviews")
    if reviews:
        kept = {k: reviews[k] for k in ("dismiss_stale_reviews", "require_code_owner_reviews",
                                         "required_approving_review_count", "require_last_push_approval") if k in reviews}
        for k in ("dismissal_restrictions", "bypass_pull_request_allowances"):
            if k in reviews:
                kept[k] = logins(reviews[k])
        reviews = kept
    else:
        reviews = {"required_approving_review_count": 0, "dismiss_stale_reviews": False, "require_code_owner_reviews": False}
    restrictions = current.get("restrictions")
    return {
        "required_status_checks": {"strict": status.get("strict", True), "checks": checks} if checks else None,
        "enforce_admins": on("enforce_admins"),
        "required_pull_request_reviews": reviews,
        "restrictions": logins(restrictions) if restrictions else None,
        "required_linear_history": on("required_linear_history"),
        "allow_force_pushes": False,
        "allow_deletions": False,
        "block_creations": on("block_creations"),
        "required_conversation_resolution": on("required_conversation_resolution"),
        "lock_branch": on("lock_branch"),
        "allow_fork_syncing": on("allow_fork_syncing"),
    }


def pr_workflow_runs(repo, sha):
    """(run_ids, suite_ids) of GitHub Actions workflow runs on sha triggered by pull_request, or None if unreadable."""
    got = gh_json(repo, "api", f"repos/{{owner}}/{{repo}}/actions/runs?head_sha={quote(sha, safe='')}&event=pull_request&per_page=100")
    if not isinstance(got, dict) or not isinstance(got.get("workflow_runs"), list):
        return None
    runs = [w for w in got["workflow_runs"] if isinstance(w, dict) and w.get("event") == "pull_request"]
    run_ids = {w["id"] for w in runs if w.get("id") is not None}
    suite_ids = {w["check_suite_id"] for w in runs if w.get("check_suite_id") is not None}
    return run_ids, suite_ids


def _from_pr_run(run, run_ids, suite_ids):
    """Whether a GitHub Actions check-run belongs to one of the pull_request workflow runs."""
    for key in ("details_url", "html_url"):
        m = re.search(r"/actions/runs/(\d+)(?:/|$)", run.get(key) or "")
        if m:
            return int(m.group(1)) in run_ids
    suite = (run.get("check_suite") or {}).get("id")
    if suite is not None:
        return suite in suite_ids
    return False


def actions_runs(repo, sha):
    """{name: app id} of the GitHub Actions pull_request check runs on a commit, or None when unreadable."""
    pr_runs = pr_workflow_runs(repo, sha)
    if pr_runs is None:
        return None
    run_ids, suite_ids = pr_runs
    if not run_ids and not suite_ids:
        return {}
    got = gh_json(repo, "api", f"repos/{{owner}}/{{repo}}/commits/{quote(sha, safe='')}/check-runs?per_page=100")
    if not isinstance(got, dict):
        return None
    return {r["name"]: (r.get("app") or {}).get("id") for r in got.get("check_runs", [])
            if (r.get("app") or {}).get("slug") == "github-actions" and r.get("conclusion") != "skipped"
            and _from_pr_run(r, run_ids, suite_ids)}


def ci_runs(repo, base, last=5):
    """[(name, app id)] of the CI checks every PR gets: the GitHub Actions runs triggered by pull_request,
    not skipped, on the head commit of each of the newest merged PRs (up to `last`). Push-only workflows
    (even when they also fire on same-repo PR branches), path-filtered jobs and since-removed jobs are
    excluded so nothing that fails to report on a PR becomes required. None when unreadable."""
    merged = gh_json(repo, "pr", "list", "--state", "merged", "--base", base, "--limit", str(last), "--json", "headRefOid")
    if not isinstance(merged, list):
        return None
    common = None
    for pr in merged[:last]:
        sha = pr.get("headRefOid") if isinstance(pr, dict) else None
        if not isinstance(sha, str) or not sha:
            return None
        ran = actions_runs(repo, sha)
        if ran is None:
            return None
        common = ran if common is None else {n: a for n, a in common.items() if n in ran}
    return list((common or {}).items())


# ---- GitHub's copy of the files -----------------------------------------------------------------------------

def on_github(repo, path, ref):
    """The contents API's answer for a path on a ref (a dict for a file, a list for a folder), False when it is
    not there, None when gh cannot tell. GitHub, not the clone: a PR merged on GitHub counts at once."""
    ok, out, err = gh(repo, "api", f"repos/{{owner}}/{{repo}}/contents/{quote(path)}?ref={quote(ref, safe='')}")
    if ok:
        try:
            return json.loads(out)
        except ValueError:
            return None
    return False if "404" in err else None


def open_pr(repo):
    """The open onboarding PR as {"number", "url"}, None when there is none, False when gh cannot tell."""
    listed = gh_json(repo, "pr", "list", "--head", BRANCH, "--state", "open", "--json", "number,url")
    if not isinstance(listed, list):
        return False
    if not listed:
        return None
    return listed[0] if isinstance(listed[0], dict) else False


# ---- rows -------------------------------------------------------------------------------------------------

def token_row(repo):
    """Which kind of token gh uses now, from the X-OAuth-Scopes header a classic token gets."""
    ok, out, _ = gh(repo, "api", "user", "-i")
    head = out.replace("\r\n", "\n").split("\n\n", 1)[0].splitlines() if ok else []
    scopes = next((line.split(":", 1)[1] for line in head if line.lower().startswith("x-oauth-scopes:")), None)
    if not ok:
        return {"id": "token", "ok": False, "what": "token scopes", "fix": "gh cannot read the signed-in user"}
    if scopes is None:
        return {"id": "token", "ok": True, "what": f"token scopes: fine-grained (it needs {NEED})", "fix": ""}
    scopes = [s.strip() for s in scopes.split(",") if s.strip()]
    wide = [s for s in scopes if s.startswith("admin:") or s in WIDE]
    return {"id": "token", "ok": False, "what": f"token scopes: classic ({', '.join(scopes) or 'none'})",
            "fix": (f"{', '.join(wide)} reach further than a project needs; " if wide else "")
            + f"a classic token reaches every repo the account can: give the factory a fine-grained token with {NEED}"}


def write_row(repo, queue):
    """Whether the token has write access on this repo, by sending an empty-body no-op PATCH to the queue
    label (sending {} mutates nothing and replays no color or description). A token limited to public
    repositories reads everything and writes nothing. GitHub accepts either Issues: write or Pull requests:
    write for label updates, so this checks label-write access without claiming Issues: write alone."""
    row = {"id": "token-write", "ok": False, "what": "token can write labels (Issues or Pull requests)"}
    if not queue:
        return {**row, "fix": "cannot check until the factory's labels exist"}
    path = f"repos/{{owner}}/{{repo}}/labels/{quote(queue, safe='')}"
    ok, _, err = gh(repo, "api", path, "-X", "PATCH", "--input", "-", data="{}")
    if ok:
        return {**row, "ok": True, "fix": ""}
    if "HTTP 404" in err:
        return {**row, "fix": "cannot check until the factory's labels exist"}
    refused = any(s in err for s in ("HTTP 403", "Resource not accessible"))
    return {**row, "fix": 'give the token Issues and Pull requests: Read and write on this repo, and set Repository access '
            'to "Only select repositories" (Public repositories is read-only)' if refused
            else (err.strip().splitlines() or ["gh failed"])[-1]}


def rows(repo, conf, config, labels_missing):
    """The wizard's own rows, as {"id", "ok", "what", "fix", "change"}. change is the exact change a fix
    makes, or "" when there is none; a row with a change also has "payload", a digest of what the fix will
    send or write, so an approval of the row covers that too (RM-103). Reads only, but for one no-op write:
    write_row sends an empty-body PATCH to the queue label. labels_missing: the missing label names, or None if unknown."""
    base, name = config["base_branch"], conf.name
    info = gh_json(repo, "api", "repos/{owner}/{repo}") or {}
    found = detect(repo)
    admin = ADMIN.format(name=name)
    out = []

    def row(id, ok, what, fix, change="", payload=""):
        out.append({"id": id, "ok": bool(ok), "what": what, "fix": fix, "change": "" if ok else change})
        if out[-1]["change"]:
            out[-1]["payload"] = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:16]

    known = "delete_branch_on_merge" in info
    row("auto-delete", info.get("delete_branch_on_merge") is True, "head branches deleted on merge",
        "turn on Automatically delete head branches" if known else f"this login cannot read the repo's settings: {admin}",
        "PATCH repos/{owner}/{repo} delete_branch_on_merge=true" if known else "")
    method = config.get("merge_method", "merge")
    allow = METHODS.get(method)
    row("merge-method", allow and info.get(allow) is True, f"the repo allows the {method} method",
        (f"merge_method in config.json is {method!r}; use merge, squash or rebase" if not allow else
         f"allow {method} merges, or set merge_method in config.json to one the repo allows" if allow in info
         else f"this login cannot read the repo's settings: {admin}"),
        f"PATCH repos/{{owner}}/{{repo}} {allow}=true" if allow and allow in info else "")
    state, current = read_protection(repo, base)
    gaps = protection_gaps(current) if state != "unknown" else []
    runs = ci_runs(repo, base) if gaps else []
    adds = [n for n, _ in runs or []]
    row("protection", state != "unknown" and not gaps, f"branch protection on {base}",
        (f"this login cannot read it ({current}): {admin}" if state == "unknown" else ", ".join(gaps)),
        "" if state == "unknown" else
        f"PUT repos/{{owner}}/{{repo}}/branches/{base}/protection: require a PR"
        + (f" and the checks {', '.join(adds)}" if adds else
           " (this login cannot read check runs, so no check is added)" if runs is None else
           " (no CI check has run on a merged PR yet: run setup again after one has)")
        + ", forbid force-pushes and deletion, keep every stricter setting",
        protection_body(current, runs or []) if gaps else "")  # only built for a row with a change
    row("labels", labels_missing == [], "the factory's labels exist",
        (f"missing {', '.join(labels_missing)}" if labels_missing else "gh cannot list them")
        + "; give the token Issues: read and write", "create the missing labels" if labels_missing else "",
        sorted(set(config.get("labels", {}).values())))
    out.append({**write_row(repo, (config.get("labels") or {}).get("queue")), "change": ""})
    template = (Path(__file__).resolve().parent.parent / "checks.sh").read_text(encoding="utf-8")
    checks = command_in(conf / "checks.sh") or (found and found["checks"])
    row("checks-sh", (conf / "checks.sh").read_text(encoding="utf-8", errors="replace") != template, "checks.sh written",
        f"put the project's fast checks in {conf / 'checks.sh'}; the gate fails until you do",
        f"write `{found['checks']}` into {conf / 'checks.sh'}" if found else "", checks_sh(template, found["checks"]) if found else "")
    row("setup-sh", (conf / "setup.sh").exists(), "setup.sh (optional)", "add one to install packages once per worktree",
        f"write `{found['setup']}` into {conf / 'setup.sh'}" if found and found["setup"] else "",
        setup_sh(found["setup"]) if found and found["setup"] else "")
    pr, seen = open_pr(repo), {}

    def pending(path):  # on the open onboarding PR's branch; asked once per path
        if path not in seen:
            seen[path] = bool(pr) and bool(on_github(repo, path, BRANCH))
        return seen[path]

    waiting = lambda path: f" ({path} is on {pr['url']}, waiting for you to merge it)" if pending(path) else ""
    flows = on_github(repo, ".github/workflows", base)
    has_ci = (any((repo / ".github" / "workflows").glob("*.y*ml"))
              or isinstance(flows, list) and any(fnmatchcase(f.get("name", ""), "*.y*ml") for f in flows))
    has = lambda path: (repo / path).exists() or bool(on_github(repo, path, base))
    row("ci", has_ci, "CI workflow", "add one that runs the same checks, as a required check" + waiting(".github/workflows/checks.yml"),
        f"add .github/workflows/checks.yml running `{checks}` to the onboarding PR"
        if found and not pending(".github/workflows/checks.yml") else "",
        workflow(base, found["kind"], command_in(conf / "setup.sh") or found["setup"], checks) if found else "")
    row("agents", any(has(f) for f in ("AGENTS.md", "CLAUDE.md")), "AGENTS.md or CLAUDE.md",
        "the agents read the project's rules from it" + waiting("AGENTS.md"),
        "add a starter AGENTS.md to the onboarding PR" if not pending("AGENTS.md") else "",
        agents_md(name, command_in(conf / "checks.sh") or (found or {}).get("checks")))
    row("context", has("CONTEXT.md"), "CONTEXT.md",
        "what the product is and its hard rules; the Dev council reads it" + waiting("CONTEXT.md"),
        "add a starter CONTEXT.md to the onboarding PR" if not pending("CONTEXT.md") else "", context_md(name))
    row("adr", has_adr(repo, base), "ADR folder (optional; nothing waits on it)",
        "docs/adr/ records why the hard-to-undo choices were made" + waiting(ADR),
        f"add a starter {ADR} to the onboarding PR" if not pending(ADR) else "", adr_md())
    out.append({**tiers_row(config), "change": ""})
    out.append({**deps_row(repo, config), "change": ""})
    out.append({**keys_row(conf, config), "change": ""})
    out.append({**token_row(repo), "change": ""})
    return out


def tiers_row(config):
    """Whether config.json maps paths to risk tiers 1-3 (RM-013). No fix: which paths are critical is the
    project's call. Tier 1 paths fail the gate as protected paths do; tier 2 paths are an always-stop."""
    tiers = config.get("risk_tiers")
    problem = proc.risk_tiers_problem(tiers)
    if problem:  # before counting: an invalid block need not be a dict of lists
        return {"id": "risk-tiers", "ok": False, "what": "risk tiers", "fix": problem}
    counts = ", ".join(f"{t}: {len((tiers or {}).get(t, []))}" for t in ("1", "2", "3"))
    mapped = any((tiers or {}).values())
    return {"id": "risk-tiers", "ok": mapped, "what": f"risk tiers (patterns per tier {counts})",
            "fix": "" if mapped else 'map paths to tiers in config.json risk_tiers, as {"1": [...], '
            '"2": [...], "3": [...]}; a branch that changes a tier 1 path fails the gate, as a protected path does'}


MANIFESTS = ("requirements*.txt", "pyproject.toml", "Pipfile", "Pipfile.lock", "poetry.lock", "uv.lock",
             "package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "go.mod", "go.sum",
             "Cargo.toml", "Cargo.lock", "Gemfile", "Gemfile.lock", "composer.json", "composer.lock")
PRUNE = {".git", "node_modules", ".venv", "venv", "vendor"}


def deps_row(repo, config):
    """Dependency manifests and lockfiles that config.json sensitive_paths does not cover (RM-013). No fix:
    the operator decides. Matching is job.matches' with fnmatchcase, so `*` crosses `/`."""
    patterns, found = config.get("sensitive_paths") or [], []
    for top, dirs, files in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in PRUNE]
        found += [Path(top, f).relative_to(repo).as_posix() for f in files
                  if any(fnmatchcase(f, m) for m in MANIFESTS)]
    missing = sorted(f for f in found if not any(fnmatchcase(f, p) for p in patterns))
    suggest = sorted({"*" + next(m for m in MANIFESTS if fnmatchcase(f.rsplit("/", 1)[-1], m)) for f in missing})
    return {"id": "deps", "ok": not missing,
            "what": f"dependency manifests in sensitive_paths ({len(found)} found)" if found
            else "dependency manifests in sensitive_paths (none found)",
            "fix": "" if not missing else f"not in config.json sensitive_paths: {', '.join(missing)}; add "
            f"{', '.join(suggest)}, so a job that changes one is high risk, an always-stop, and brings in the "
            "security reviewer"}


# The top-level keys the engine reads from each config.json; a key valid in both is in both sets. A new key goes here
# and in reference/config.md: factory/test_config_keys_row.py compares them.
BOTH_KEYS = {"schema_version", "containers", "labs", "grades", "separation", "council", "overflow", *proc.RUN_LIMITS}
CENTRAL_KEYS = BOTH_KEYS | {"runner", *proc.LAB_DEFAULTS}
PROJECT_KEYS = BOTH_KEYS | set(proc.PROFILE) | {
    "repo", "concurrency", "max_rounds", "base_branch", "merge_method", "unattended_merge", "flaky_policy",
    "ci_override_wait_minutes", "ci_settle_seconds", "gate_env", "holdouts", "property_ledger", "evidence_gate",
    "retry_waits_seconds", "model_ladder", "mcp", "pr", "trusted_logins", "labels", "routing", "surface_reviewers",
    "protected_paths", "sensitive_paths", "sensitive_reviewers", "risk_paths", "risk_tiers", "mutation", "ports",
    "dev_server", "prices_usd_per_mtok", "bench", "plan_gate"}


def keys_row(conf, config):
    """Top-level keys in the project's or the central config.json that the engine does not read from that file
    (RM-013): it ignores them, so a misspelled or misplaced switch is off with no message. Reports only."""
    found = []
    try:
        central = proc.central_config(conf.parent.parent)  # <home>/projects/<name>
    except (OSError, ValueError) as e:
        central = {}
        found.append(f"central config.json: not checked, {e}")
    for where, keys, known, other, theirs in (("project", config, PROJECT_KEYS, "central", CENTRAL_KEYS),
                                              ("central", central, CENTRAL_KEYS, "project", PROJECT_KEYS)):
        for key in sorted(set(keys) - known):
            near = difflib.get_close_matches(key, sorted(known), 1)
            found.append(f"{where} config.json: {json.dumps(key)} " + (
                f"is read from the {other} config.json only" if key in theirs else
                "is not a key the engine reads" + (f"; did you mean {near[0]}?" if near else "")))
    return {"id": "config-keys", "ok": not found, "what": "config.json keys are ones the engine reads",
            "fix": "; ".join(found)}


# ---- fixes ------------------------------------------------------------------------------------------------

def call(repo, conf, say, args, data=None, page=""):
    """Run one settings change. On a refusal, say what to run under an admin login; True when it worked."""
    ok, _, err = gh(repo, *args, data=data)
    if ok:
        return True
    why = (err.strip().splitlines() or ["gh failed"])[-1]
    say(f"  could not: {why}")
    if any(s in err for s in ("HTTP 403", "HTTP 404", "Resource not accessible", "Must have admin")):
        info = gh_json(repo, "api", "repos/{owner}/{repo}") or {}
        where = f" or change it at {info['html_url']}/settings{page}" if info.get("html_url") else ""
        say(f"  This needs Administration: write: {ADMIN.format(name=conf.name)},{where}")
    return False


def add_to_pr(repo, conf, config, say, path, text):
    """Commit one new file onto the onboarding branch from a detached scratch worktree, push it, and make sure
    its PR is open. A file the base branch already has is never overwritten. The clone gets no branch, so an
    interrupted run leaves nothing that blocks the next one."""
    base = config["base_branch"]
    fetched = git(repo, "fetch", "-q", "--prune", "origin")  # a merged and deleted onboarding branch is started afresh
    if fetched.returncode != 0:
        say(f"  could not fetch origin: {fetched.stderr.strip()}")
        return False
    if git(repo, "cat-file", "-e", f"refs/remotes/origin/{base}:{path}").returncode == 0:
        say(f"  {path} is already on {base}: left as it is")
        return False
    old = git(repo, "rev-parse", "--verify", "-q", f"refs/remotes/origin/{BRANCH}").stdout.strip()
    pr = open_pr(repo) if old else None
    if pr is False:  # unknown is not "no PR": restarting from base would force-push over an open PR's branch
        say(f"  could not tell whether {BRANCH} has an open PR (gh pr list failed): nothing pushed; run it again")
        return False
    on_branch = bool(old) and bool(pr)  # a branch whose PR merged or closed is started again from base
    lease = [f"--force-with-lease=refs/heads/{BRANCH}:{old}"] if old and not on_branch else []
    git(repo, "worktree", "prune")
    with tempfile.TemporaryDirectory(prefix="factory-onboarding-") as tmp:
        tree = Path(tmp) / "tree"
        made = git(repo, "worktree", "add", "-q", "--detach", str(tree), f"refs/remotes/origin/{BRANCH if on_branch else base}")
        if made.returncode != 0:
            say(f"  could not make a worktree: {made.stderr.strip()}")
            return False
        try:
            cur, dest = tree, tree / path
            for part in Path(path).parts:
                cur = cur / part
                if cur.is_symlink():
                    say(f"  refusing to write {path}: {cur.relative_to(tree)} is a symlink")
                    return False
            if dest.exists():
                say(f"  {path} is already on {BRANCH}")
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                if not dest.parent.resolve().is_relative_to(tree.resolve()):
                    say(f"  refusing to write {path}: path escapes worktree")
                    return False
                dest.write_text(text, encoding="utf-8", newline="\n")
                who = [] if git(tree, "config", "user.email").stdout.strip() else \
                    ["-c", "user.name=HyperSoftwareFactory", "-c", "user.email=factory@localhost"]
                git(tree, "add", path)
                done = git(tree, *who, "commit", "-q", "-m", f"Add {path} (factory setup)")
                pushed = git(tree, "push", "-q", *lease, "origin", f"HEAD:refs/heads/{BRANCH}") if done.returncode == 0 else done
                if pushed.returncode != 0:
                    say(f"  could not commit and push {path}: {pushed.stderr.strip()}")
                    if path.startswith(".github/workflows/") and "workflow" in pushed.stderr:
                        say(f"  Pushing a workflow needs a git login with the workflow scope (Workflows: write), which a project "
                            f"token should not have: run `factory setup {conf.name} --fix ci` under your own login")
                    return False
                git(repo, "fetch", "-q", "origin")
        finally:
            git(repo, "worktree", "remove", "--force", str(tree))
    pr = open_pr(repo)
    if pr:
        say(f"  {path} added to {pr['url']}")
        return True
    if pr is False:  # do not open a second PR on a lookup that failed
        say(f"  {path} pushed to {BRANCH}, but gh could not tell whether its PR is open: run it again to open one")
        return False
    try:  # RM-108: the same footer the engine stamps; conf is <home>/projects/<name>, so the policy matches a job's
        policy = proc.record_policy(conf.parent.parent, conf.name, config=config)
    except ValueError as e:
        say(f"  {path} pushed to {BRANCH}, but the PR was not opened: {e}")
        return False
    ok, out, err = gh(repo, "pr", "create", "--head", BRANCH, "--base", base, "--title", "Onboarding: files the factory reads",
                      "--body", proc.footer("Added by `factory setup`: the files the factory and its agents read. Fill in "
                                            "the starter text, then merge. Nothing here is merged by the factory.", policy))
    say(f"  {path} added; PR {out.strip()}" if ok else f"  {path} pushed to {BRANCH}, but the PR was not opened: {err.strip()}")
    return ok


def fix(id, repo, conf, config, say=print, edit=None):
    """Apply one fix. edit(command) lets the interactive wizard change a command before it is written; the
    dashboard passes none and gets the default. True when the fix was made."""
    base = config["base_branch"]
    found = detect(repo)
    edit = edit or (lambda command: command)
    if id == "auto-delete":
        return call(repo, conf, say, ["api", "repos/{owner}/{repo}", "-X", "PATCH", "-F", "delete_branch_on_merge=true"])
    if id == "merge-method":
        allow = METHODS.get(config.get("merge_method", "merge"))
        return bool(allow) and call(repo, conf, say, ["api", "repos/{owner}/{repo}", "-X", "PATCH", "-F", f"{allow}=true"])
    if id == "protection":
        state, current = read_protection(repo, base)
        if state == "unknown":  # never build a PUT on protection nobody could read: it could drop what is set
            say(f"  could not read the protection ({current}): {ADMIN.format(name=conf.name)}")
            return False
        body = json.dumps(protection_body(current, ci_runs(repo, base) or []))
        path = f"repos/{{owner}}/{{repo}}/branches/{quote(base, safe='')}/protection"
        if not call(repo, conf, say, ["api", path, "-X", "PUT", "--input", "-"], data=body, page="/branches"):
            return False
        if ((current or {}).get("required_signatures") or {}).get("enabled"):  # its own endpoint: keep it on
            return call(repo, conf, say, ["api", f"{path}/required_signatures", "-X", "POST"])
        return True
    if id == "labels":
        made = True
        for label in sorted(set(config.get("labels", {}).values())):
            ok, _, err = gh(repo, "label", "create", label, "--color", "ededed", "--description", "Used by the software factory")
            if not ok and "already exists" not in err:
                say(f"  could not create {label}: {err.strip()}")
                made = False
        return made
    if id in ("checks-sh", "setup-sh", "ci") and not found:
        say("  no marker (package.json test script, go.mod, Cargo.toml, Python tests) to take a command from")
        return False
    if id == "checks-sh":
        template = (Path(__file__).resolve().parent.parent / "checks.sh").read_text(encoding="utf-8")
        (conf / "checks.sh").write_text(checks_sh(template, edit(found["checks"])), encoding="utf-8", newline="\n")
        return True
    if id == "setup-sh":
        if not found["setup"]:
            return False
        (conf / "setup.sh").write_text(setup_sh(edit(found["setup"])), encoding="utf-8", newline="\n")
        return True
    if id == "ci":  # the commands checks.sh and setup.sh run, when the wizard wrote them, so the gate and CI agree
        checks = edit(command_in(conf / "checks.sh") or found["checks"])
        install = command_in(conf / "setup.sh") or found["setup"]
        return add_to_pr(repo, conf, config, say, ".github/workflows/checks.yml", workflow(base, found["kind"], install, checks))
    if id == "agents":
        return add_to_pr(repo, conf, config, say, "AGENTS.md", agents_md(conf.name, command_in(conf / "checks.sh") or (found or {}).get("checks")))
    if id == "context":
        return add_to_pr(repo, conf, config, say, "CONTEXT.md", context_md(conf.name))
    if id == "adr":
        return add_to_pr(repo, conf, config, say, ADR, adr_md())
    say(f"  {id!r} has no fix")
    return False
