"""The checks of a project's `watch` (RM-062) and `deploy` (RM-071) blocks, for proc.py to call. Nothing calls them yet.

  watch_problem(project, central)                 why the watch block of a project's config.json, or the central
                                                  deploy_limits, is invalid, naming the setting, or None
  deploy_problem(project, central, name, hosts)   the same for the deploy block, with watch_problem first

A missing block is valid: no watch, no deploy. `project` and `central` are the two config.json files as objects, `name`
is the project's name, and `hosts` is the text of deploy/allow/health/<name>.txt, read as utf-8-sig as proxy.py reads its
lists, or None when there is no such file. Nothing here reads a file, runs a command or uses the network. It must not
import proc.py, which will import it.

Central `deploy_limits` only tighten: each has a direction, and a project value on its loose side is refused. A limit the
centre leaves out has a default, so a missing one is never "no limit". Design: reference/design/rm016-release.md, 4.2.
"""

import json
import posixpath
import re
import urllib.parse
from fnmatch import fnmatchcase

# Each central limit: its default, and the lowest and highest value that it, and the project's setting, may have. A
# project's value must be at or above a min_ limit, and at or below a max_ one. min_observation_seconds is for a check's
# passes x every_seconds, so its range is what those two can make.
LIMITS = {
    "min_passes": (3, 1, 20),
    "min_observation_seconds": (60, 10, 6000),
    "max_every_seconds": (60, 10, 300),
    "max_max_ms": (5000, 100, 30000),
    "max_deadline_minutes": (60, 5, 120),
    "max_rehearsal_age_days": (30, 1, 90),
    "max_ci_minutes": (120, 10, 240),
}
WORKFLOW = re.compile(r"[A-Za-z0-9._-]+\.ya?ml")
CHECK_NAME = re.compile(r"[A-Za-z0-9_-]{1,40}")
ENVIRONMENT = re.compile(r"[a-z0-9-]{1,40}")
PRODUCTION = re.compile(r"(^|-)(prod|live)")  # a word of the name that starts so: prod2 and production-eu too
# deploy/prober.py's own pattern: a URL that it would refuse must fail here, not after a deploy.
URL = re.compile(r"https://((?:[A-Za-z0-9-]+\.)+[A-Za-z0-9-]+)(?::([0-9]+))?(/[A-Za-z0-9._~!$&'()*+,;=:@%/-]*)?")
# An allow list rule that deploy/proxy.py's rule_ok accepts: a host, or ".name.tld" for its subdomains, never an IP address.
RULE = re.compile(r"\.?(?:[a-z0-9-]+\.)+(?![0-9]+\Z)[a-z0-9-]+")


def _whole(value, low, high):
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def _text(value, longest):
    """Whether value is 1 to `longest` printable characters. A control character or half a surrogate pair is not."""
    return isinstance(value, str) and 1 <= len(value) <= longest and value.isprintable()


def _keys(where, block, required, optional=()):
    """Why block is not an object with every required key and no unknown one, or None."""
    if not isinstance(block, dict):
        return f"{where}: give it as an object"
    if unknown := sorted(set(block) - {*required, *optional}):
        return f"{where}.{unknown[0]}: unknown setting; {where} may set {', '.join((*required, *optional))}"
    if missing := [key for key in required if key not in block]:
        return f"{where}.{missing[0]}: not set"
    return None


def _limits(central):
    """(the limits in force, None), or (None, why the central deploy_limits are invalid)."""
    given = central.get("deploy_limits", {})
    if why := _keys("central deploy_limits", given, (), LIMITS):
        return None, why
    for key, value in given.items():
        _, low, high = LIMITS[key]
        if not _whole(value, low, high):
            return None, f"central deploy_limits.{key}: give it as a whole number from {low} to {high}"
    return {key: given.get(key, default) for key, (default, _, _) in LIMITS.items()}, None


def _number(where, value, limit, limits):
    """Why a project's number is out of its range, or on the loose side of its central limit, or None."""
    _, low, high = LIMITS[limit]
    if not _whole(value, low, high):
        return f"{where}: give it as a whole number from {low} to {high}"
    bound = limits[limit]
    if limit.startswith("min_"):
        return f"{where}: {value} is below the central minimum of {bound} (deploy_limits.{limit})" if value < bound else None
    return f"{where}: {value} is above the central limit of {bound} (deploy_limits.{limit})" if value > bound else None


def watch_problem(project, central):
    limits, why = _limits(central)
    if why or "watch" not in project:
        return why
    watch = project["watch"]
    if why := _keys("watch", watch, ("required_checks", "ci_minutes")):
        return why
    names = watch["required_checks"]
    if not (isinstance(names, list) and 1 <= len(names) <= 20 and all(_text(n, 100) and n == n.strip() for n in names)):
        return ("watch.required_checks: give it as a list of 1 to 20 check names, each 1 to 100 printable characters "
                "with no space at either end")
    return _number("watch.ci_minutes", watch["ci_minutes"], "max_ci_minutes", limits)


# Every function from here on gives why something is refused, or None.


def _health_url(url):
    """Why today's deploy.health_url, which `job watch` probes, is invalid: proc.py's own rule for it."""
    try:
        parts = urllib.parse.urlsplit(url) if isinstance(url, str) else None
    except ValueError:  # an unclosed [ in the host
        parts = None
    if parts and parts.scheme in ("http", "https") and "@" not in parts.netloc and parts.hostname:
        return None
    return "deploy.health_url: give it as an http or https URL with a host and no credentials"


def _environment_name(name):
    if not (isinstance(name, str) and ENVIRONMENT.fullmatch(name)):
        return "give the name of a GitHub environment as 1 to 40 of a-z, 0-9 and -"
    if PRODUCTION.search(name):
        return f"{json.dumps(name)} looks like production, and nothing deploys there (RM-021)"
    return None


def _protected(project, deploy):
    """Why a branch could change what the deploy runs, or None. The gate fails a branch that touches a path matching
    protected_paths, by these same patterns, where `*` also crosses `/`."""
    patterns = project.get("protected_paths")
    if not (isinstance(patterns, list) and all(isinstance(p, str) for p in patterns)):
        return "protected_paths: give it as a list of path patterns"
    patterns = [p.lower() for p in patterns]
    covered = lambda path: any(fnmatchcase(path.lower(), p) for p in patterns)
    if not covered(flow := f".github/workflows/{deploy['workflow']}"):
        return f"deploy.workflow: {flow} is not in protected_paths"
    # The whole folder, so only a pattern that is its start and then `*` will do.
    if not any(p.endswith("*") and ".github/actions/".startswith(p.rstrip("*")) for p in patterns):
        return "deploy: the workflow may use .github/actions/*, which is not in protected_paths"
    scripts = deploy.get("protected_scripts", [])
    if not (isinstance(scripts, list) and len(scripts) <= 20):
        return "deploy.protected_scripts: give it as a list of up to 20 paths"
    for path in scripts:
        if not (_text(path, 500) and posixpath.normpath(path) == path and path.split("/")[0] not in ("", ".", "..")
                and not re.search(r"[\\:*?\[]", path)):
            return "deploy.protected_scripts: give each as a plain path from the top of the repo, like scripts/deploy.sh"
        if not covered(path):
            return f"deploy.protected_scripts: {path} is not in protected_paths"
    return None


def _probe_url(where, url, name, hosts):
    parts = URL.fullmatch(url) if isinstance(url, str) else None
    if not parts or parts[2] not in (None, "443"):
        return f"{where}: give it as https://host/path on port 443, with no user, query or fragment"
    host = parts[1].lower()
    rules = [line.split("#", 1)[0].strip().lower() for line in (hosts or "").splitlines()]
    if any(RULE.fullmatch(r) and (host == r or (r.startswith(".") and host.endswith(r))) for r in rules):
        return None
    return f"{where}: {host} is not on deploy/allow/health/{name}.txt"


def _health(where, check, limits, name, hosts):
    if why := _keys(where, check, ("url", "status", "max_ms", "passes", "every_seconds"), ("contains",)):
        return why
    if why := _probe_url(f"{where}.url", check["url"], name, hosts):
        return why
    if not _whole(check["status"], 200, 399):
        return f"{where}.status: give it as a whole number from 200 to 399"
    if "contains" in check and not (_text(check["contains"], 64) and check["contains"].strip()):
        return f"{where}.contains: give it as 1 to 64 printable characters that the body must hold, or leave it out"
    if why := (_number(f"{where}.max_ms", check["max_ms"], "max_max_ms", limits)
               or _number(f"{where}.passes", check["passes"], "min_passes", limits)
               or _number(f"{where}.every_seconds", check["every_seconds"], "max_every_seconds", limits)):
        return why
    seconds, least = check["passes"] * check["every_seconds"], limits["min_observation_seconds"]
    if seconds < least:
        return (f"{where}: passes x every_seconds is {seconds} seconds, below the central minimum of {least} "
                "(deploy_limits.min_observation_seconds)")
    return None


def _environments(environments, health, listed, limits):
    if not (isinstance(environments, list) and 1 <= len(environments) <= 2):
        return "deploy.environments: give it as a list of one or two environments"
    for k, (env, kind) in enumerate(zip(environments, ("staging", "canary"))):
        where = f"deploy.environments[{k}]"
        if why := _keys(where, env, ("name", "kind", "health", "deadline_minutes")):
            return why
        name, checks = env["name"], env["health"]
        if env["kind"] != kind:
            return f'{where}.kind: use "{kind}": a staging environment, then at most one canary, and never production'
        if why := _environment_name(name):
            return f"{where}.name: {why}"
        if name not in listed:
            return f"{where}.name: {json.dumps(name)} is not in this project's central deploy_environments"
        if k and name == environments[0]["name"]:
            return f"{where}.name: give the canary a different environment from staging"
        if not (isinstance(checks, list) and 1 <= len(checks) <= 5 and all(isinstance(c, str) for c in checks)
                and len(set(checks)) == len(checks)):
            return f"{where}.health: give it as a list of 1 to 5 different names from deploy.health"
        if unknown := [c for c in checks if c not in health]:
            return f"{where}.health: {json.dumps(unknown[0])} is not in deploy.health"
        if why := _number(f"{where}.deadline_minutes", env["deadline_minutes"], "max_deadline_minutes", limits):
            return why
    return None


def deploy_problem(project, central, name, hosts):
    if (why := watch_problem(project, central)) or "deploy" not in project:
        return why
    deploy, limits = project["deploy"], _limits(central)[0]
    if isinstance(deploy, dict) and set(deploy) <= {"health_url"}:  # today's block: a probe after a merge, no deploy
        return _health_url(deploy["health_url"]) if deploy else None
    if why := _keys("deploy", deploy, ("adapter", "workflow", "environments", "health", "rehearsal_max_age_days"),
                    ("enabled", "protected_scripts", "health_url")):
        return why
    if "watch" not in project:
        return "deploy: it needs a watch block, so that only a commit whose checks passed is deployed"
    if "health_url" in deploy and (why := _health_url(deploy["health_url"])):
        return why
    if not isinstance(enabled := deploy.get("enabled", False), bool):
        return "deploy.enabled: use true or false"
    if enabled and central.get("runner") != "docker":  # else a stage is a host process that can rewrite these files
        return 'deploy.enabled: true needs runner "docker" in the central config.json'
    if enabled:
        return "deploy.enabled: true is not built yet: a deploy first needs the rehearsed rollback (RM-071, slice 19)"
    if deploy["adapter"] != "github-actions":
        return 'deploy.adapter: use "github-actions"; "script" is not built'
    if not (isinstance(deploy["workflow"], str) and WORKFLOW.fullmatch(deploy["workflow"])):
        return "deploy.workflow: give it as the name of a .yml or .yaml file in .github/workflows, without its folder"
    if why := _protected(project, deploy):
        return why
    if why := _number("deploy.rehearsal_max_age_days", deploy["rehearsal_max_age_days"], "max_rehearsal_age_days", limits):
        return why
    health = deploy["health"]
    if not (isinstance(health, dict) and health):
        return "deploy.health: give it as an object with at least one named check"
    for key, check in health.items():
        if not CHECK_NAME.fullmatch(key):
            return f"deploy.health: {json.dumps(key)}: name a check with 1 to 40 of A-Z, a-z, 0-9, _ and -"
        if why := _health(f"deploy.health.{key}", check, limits, name, hosts):
            return why
    listed = central.get("deploy_environments", {})
    if not isinstance(listed, dict):
        return "central deploy_environments: give it as an object, from project name to a list of environment names"
    listed = listed.get(name, [])
    if not isinstance(listed, list):
        return f"central deploy_environments.{name}: give it as a list of environment names"
    for env in listed:
        if why := _environment_name(env):
            return f"central deploy_environments.{name}: {why}"
    return _environments(deploy["environments"], health, listed, limits)
