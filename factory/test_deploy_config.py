"""The checks of a project's `watch` (RM-062) and `deploy` (RM-071) blocks in factory/bin/deploy_config.py: one case per
refusal, each naming its setting, and the edges of every range. Pure functions, so nothing is run, read or written.

Run from anywhere: python factory/test_deploy_config.py
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "factory" / "bin"), str(ROOT / "deploy")]
import deploy_config  # noqa: E402
import proc  # noqa: E402
import proxy  # noqa: E402

# The example of reference/design/rm016-release.md, 4.2.
NAME = "project-alpha"
WATCH = {"required_checks": ["test (ubuntu-latest)", "test (windows-latest)"], "ci_minutes": 60}
DEPLOY = {
    "enabled": False,
    "adapter": "github-actions",
    "workflow": "deploy.yml",
    "protected_scripts": ["scripts/deploy.sh"],
    "environments": [
        {"name": "staging", "kind": "staging", "health": ["home", "api"], "deadline_minutes": 15},
        {"name": "canary", "kind": "canary", "health": ["home", "api"], "deadline_minutes": 30},
    ],
    "health": {
        "home": {"url": "https://staging.project-alpha.example/", "status": 200, "contains": "build-ok",
                 "max_ms": 2000, "passes": 3, "every_seconds": 30},
        "api": {"url": "https://staging.project-alpha.example/healthz", "status": 200, "max_ms": 1000,
                "passes": 3, "every_seconds": 30},
    },
    "rehearsal_max_age_days": 30,
}
PROJECT = {"protected_paths": [".github/workflows/*", ".github/actions/*", "scripts/deploy.sh"], "watch": WATCH, "deploy": DEPLOY}
CENTRAL = {"deploy_environments": {NAME: ["staging", "canary"]}}
HOSTS = "staging.project-alpha.example\n"  # deploy/allow/health/project-alpha.txt
# Every central limit at its loosest, so that a test of one limit meets no other.
LOOSE = {"min_passes": 1, "min_observation_seconds": 10, "max_every_seconds": 300, "max_max_ms": 30000,
         "max_deadline_minutes": 120, "max_rehearsal_age_days": 90, "max_ci_minutes": 240}
OUT = object()  # a setting left out of a block, which JSON null is not
# Text that no Python prints (half a surrogate pair), that forges a line, that a terminal obeys, that cp1252 lacks, or that
# is far too long to print.
ODD = ("\ud800", "x: fine\nwatch.ok", "\x1b[2J", "\u65e5\u672c", "\U0001f469" * 3000)
# Names that only some Pythons call printable (U+1FAE9 and U+1C89 are from Unicode 16), or none does.
RARE = ("\U0001fae9 lint", "\u1c89", "\U0001f469\u200d\U0001f4bb lint", "build\u00a0linux")


def one_line(why):
    """A refusal is printed and logged, by a Windows console too, so it is one short line of plain ASCII whatever it quotes."""
    assert why.isascii() and why.isprintable(), ascii(why)
    assert len(why) <= 1500, (len(why), why[:200])


def refused(why, *parts):
    assert why is not None, f"accepted; wanted a refusal with {parts}"
    one_line(why)
    for part in parts:
        assert part in why, f"{part!r} not in {why!r}"


def watch(central=None, **change):
    """What watch_problem says of the example block with these settings changed."""
    return deploy_config.watch_problem({"watch": {**WATCH, **change}}, central or {})


def block(**change):
    """The example deploy block with these settings changed; OUT leaves a setting out."""
    return {k: v for k, v in {**DEPLOY, **change}.items() if v is not OUT}


def deploy(central=None, hosts=HOSTS, **change):
    """What deploy_problem says of the example project with these deploy settings changed."""
    project = {**PROJECT, "deploy": block(**change)}
    return deploy_config.deploy_problem(project, CENTRAL if central is None else central, NAME, hosts)


def health(central=None, hosts=HOSTS, **change):
    """What deploy_problem says with these settings of the `home` health check changed; OUT leaves a setting out."""
    home = {k: v for k, v in {**DEPLOY["health"]["home"], **change}.items() if v is not OUT}
    return deploy(central, hosts, health={**DEPLOY["health"], "home": home})


def test_no_watch_block_is_valid_and_so_is_the_example():
    assert deploy_config.watch_problem({}, {}) is None
    assert watch() is None


def places(value, path=()):
    """The path of every value inside a JSON value."""
    for key, child in value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ():
        yield (*path, key)
        yield from places(child, (*path, key))


def test_no_json_value_anywhere_crashes_a_check():
    """Each value of the example in turn becomes something else: the answer is None or names a setting, never a crash."""
    central = {**CENTRAL, "deploy_limits": LOOSE}
    config = {"project": {**PROJECT, "deploy": block(health_url="https://app.example/")}, "central": central}
    assert deploy_config.deploy_problem(config["project"], central, NAME, HOSTS) is None
    text = json.dumps(config)
    setting = re.compile(r"(central )?(config\.json|watch|deploy|protected_paths|deploy_limits|deploy_environments)\b")
    tried = 0

    def ask(changed, *what):
        nonlocal tried
        why = deploy_config.deploy_problem(changed["project"], changed["central"], NAME, HOSTS)
        assert why is None or setting.match(why), (*what, why)
        one_line(why or "")
        tried += 1

    for path in places(config):
        for junk in (None, True, 0, -1, 1.5, 10 ** 400, "", *ODD, "[", [], [None], [[]], [{}], {}, {"x": None}, {"": []}):
            changed = json.loads(text)
            inner = changed
            for key in path[:-1]:
                inner = inner[key]
            inner[path[-1]] = junk
            ask(changed, path, junk)
        for odd in ODD:  # as one more key of an object
            changed = json.loads(text)
            inner = changed
            for key in path:
                inner = inner[key]
            if isinstance(inner, dict):
                inner[odd] = 1
                ask(changed, path, odd)
    assert tried > 500, tried


def test_a_file_that_is_not_an_object_is_refused():
    """proc.json_object refuses one first, but a caller that reads the file some other way must not pass it as valid."""
    for bad in (None, [], "deploy", 7, True):
        for problem in (deploy_config.watch_problem, lambda p, c: deploy_config.deploy_problem(p, c, NAME, HOSTS)):
            refused(problem(bad, {}), "config.json: ", "object")
            refused(problem({}, bad), "central config.json: ", "object")
    for bad in (HOSTS.encode(), [HOSTS.strip()], 7):
        refused(deploy(hosts=bad), "deploy.health.home.url", "is not on")


def test_an_unknown_setting_is_named_on_one_line():
    refused(watch(**{ODD[0]: 1}), "watch.\\ud800: unknown setting")
    refused(watch(**{ODD[1]: 1}), "watch.x: fine\\nwatch.ok: unknown setting")
    refused(deploy(**{ODD[2]: 1}), "deploy.\\u001b[2J: unknown setting")
    refused(health(**{ODD[3]: 1}), "deploy.health.home.\\u65e5\\u672c: unknown setting")
    refused(watch({"deploy_limits": {ODD[0]: 1}}), "central deploy_limits.\\ud800: unknown setting")


def test_a_refusal_quotes_only_the_start_of_a_long_name():
    staging, long = DEPLOY["environments"][0], "ab" * 500_000
    cut = "ab" * 50 + "..."
    refused(watch(**{long: 1}), f"watch.{cut}: unknown setting")
    refused(deploy(health={long: 1}), f'deploy.health: "{cut}": name a check')
    refused(deploy(environments=[{**staging, "health": [long]}]), f'deploy.environments[0].health: "{cut}" is not in')
    refused(deploy(protected_scripts=["ab/" * 100]), "deploy.protected_scripts")
    refused(deploy(protected_scripts=["ab/" * 100 + "c"]), f'deploy.protected_scripts: "{("ab/" * 100)[:100]}..." is not in')
    refused(watch(**{"b" * 100: 1}), f"watch.{'b' * 100}: unknown setting")  # the longest that is shown whole


def test_the_project_name_is_a_plain_folder_name():
    """It is in the path of the allow list and is quoted in reasons, and the prober refuses any other name (design 4.5)."""
    assert deploy_config.PROJECT_NAME.pattern == proc.PROJECT_NAME, "proc.py's rule for the name and this one have drifted"
    for name in ("a", "Project_2.alpha-b", "p" * 255):
        assert deploy_config.deploy_problem(PROJECT, {"deploy_environments": {name: ["staging", "canary"]}}, name, HOSTS) is None
        refused(deploy_config.deploy_problem(PROJECT, CENTRAL, name, ""), f"deploy/allow/health/{name}.txt")
        refused(deploy_config.deploy_problem(PROJECT, {"deploy_environments": {name: 1}}, name, HOSTS), f"deploy_environments.{name}: ")
    for bad in ("", ".", "..", ".hidden", "a.", "a/b", "a\\b", "../a", "a\n", "a b", "p" * 256, *ODD, None, 7, True, [], {}, [NAME]):
        for project in (PROJECT, {}, {"deploy": {"health_url": "https://app.example/"}}):
            refused(deploy_config.deploy_problem(project, CENTRAL, bad, HOSTS), "project name: ", "folder name")
        if isinstance(bad, str):  # listed centrally or not
            refused(deploy_config.deploy_problem(PROJECT, {"deploy_environments": {bad: "staging"}}, bad, HOSTS), "project name: ")


def test_a_watch_block_that_is_not_the_two_settings_is_refused():
    for block in (None, [], "tests", True):
        refused(deploy_config.watch_problem({"watch": block}, {}), "watch: ", "object")
    refused(watch(minutes=5), "watch.minutes", "unknown setting", "required_checks", "ci_minutes")
    for key in WATCH:
        rest = {k: v for k, v in WATCH.items() if k != key}
        refused(deploy_config.watch_problem({"watch": rest}, {}), f"watch.{key}", "not set")


def test_required_checks_name_at_least_one_check_that_can_appear():
    assert watch(required_checks=["x" * 100] + [f"check {n}" for n in range(19)]) is None
    for name in ("x", *RARE):  # one check is enough, and one character
        assert watch(required_checks=[name]) is None, ascii(name)
    for bad in ([], None, "tests", {"tests": 1}, [""], [7], [None], [["tests"]], ["x" * 101], ["tests", ""],
                [f"check {n}" for n in range(21)]):
        refused(watch(required_checks=bad), "watch.required_checks")
    # GitHub never reports a check under such a name, so every commit would time out, count as red and be reverted
    for never in (" tests", "tests ", "tests\u00a0", "tests\n", "a\tb", "a\x00b", "a\x1fb", "a\x7fb", "a\x9fb", "\ud800", "a\udfff"):
        refused(watch(required_checks=[never]), "watch.required_checks")


def test_ci_minutes_is_in_range():
    central = {"deploy_limits": {"max_ci_minutes": 240}}
    assert watch(central, ci_minutes=10) is None and watch(central, ci_minutes=240) is None
    for bad in (9, 241, 0, -60, 60.0, "60", True, None, [60], float("nan"), 10 ** 12):
        refused(watch(central, ci_minutes=bad), "watch.ci_minutes", "from 10 to 240")


def test_ci_minutes_may_only_tighten_the_central_limit():
    assert watch(ci_minutes=120) is None
    refused(watch(ci_minutes=121), "watch.ci_minutes", "121", "max_ci_minutes", "120")  # the default when none is set
    central = {"deploy_limits": {"max_ci_minutes": 30}}
    assert watch(central, ci_minutes=30) is None
    refused(watch(central, ci_minutes=31), "watch.ci_minutes", "31", "max_ci_minutes", "30")


def test_a_central_limit_that_is_no_limit_is_refused():
    """With or without a watch block: a typo in a control stops the run, it does not fall back to the default."""
    for project in ({}, {"watch": WATCH}):
        for limits in (None, [], 30, "30"):
            refused(deploy_config.watch_problem(project, {"deploy_limits": limits}), "central deploy_limits: ", "object")
        refused(deploy_config.watch_problem(project, {"deploy_limits": {"max_ci_minute": 30}}),
                "central deploy_limits.max_ci_minute", "unknown setting")
        for bad in (None, "30", True, 30.5, 9, 241, float("inf")):
            refused(deploy_config.watch_problem(project, {"deploy_limits": {"max_ci_minutes": bad}}),
                    "central deploy_limits.max_ci_minutes", "from 10 to 240")


def test_no_deploy_block_is_valid_and_so_is_the_example():
    assert deploy_config.deploy_problem({}, {}, NAME, HOSTS) is None
    assert deploy_config.deploy_problem({"watch": WATCH}, {}, NAME, HOSTS) is None
    assert deploy() is None
    assert deploy(enabled=OUT) is None, "a block without `enabled` is off"


def test_todays_deploy_block_stays_valid():
    """deploy.health_url alone is what `job watch` probes today (RM-062). It deploys nothing, so it needs no watch block."""
    for url in ("https://app.example/", "http://app.example:8080/healthz?full=1"):
        assert deploy_config.deploy_problem({"deploy": {"health_url": url}}, {}, NAME, HOSTS) is None
        assert deploy(health_url=url) is None, "beside the rest of the block too"
    assert deploy_config.deploy_problem({"deploy": {}}, {}, NAME, HOSTS) is None
    for bad in (None, 7, "", "app.example", "ftp://app.example/", "https://user@app.example/", "https://", "https://[::1"):
        refused(deploy_config.deploy_problem({"deploy": {"health_url": bad}}, {}, NAME, HOSTS), "deploy.health_url")
        refused(deploy(health_url=bad), "deploy.health_url")
        try:
            why = proc._health_url(bad)
        except ValueError as e:
            why = str(e)
        assert why, f"{bad!r}: proc.py accepts it, so the two rules have drifted"


def test_a_deploy_block_needs_a_valid_watch_block():
    project = {k: v for k, v in PROJECT.items() if k != "watch"}
    refused(deploy_config.deploy_problem(project, CENTRAL, NAME, HOSTS), "deploy: ", "watch block")
    project = {**PROJECT, "watch": {**WATCH, "ci_minutes": 5}}
    refused(deploy_config.deploy_problem(project, CENTRAL, NAME, HOSTS), "watch.ci_minutes")
    refused(deploy_config.deploy_problem({"watch": {}}, CENTRAL, NAME, HOSTS), "watch.required_checks")


def test_a_deploy_block_with_an_unknown_or_a_missing_key_is_refused():
    for block in (None, [], "staging", True):
        refused(deploy_config.deploy_problem({**PROJECT, "deploy": block}, CENTRAL, NAME, HOSTS), "deploy: ", "object")
    refused(deploy(auto=True), "deploy.auto", "unknown setting")
    for key in ("adapter", "workflow", "environments", "health", "rehearsal_max_age_days"):
        refused(deploy(**{key: OUT}), f"deploy.{key}", "not set")
    assert deploy(protected_scripts=OUT) is None


def test_enabled_true_is_refused_everywhere():
    for bad in (None, 1, 0, "true", "false", []):
        refused(deploy(enabled=bad), "deploy.enabled", "true or false")
    for central in ({}, {"runner": "local"}):
        refused(deploy({**CENTRAL, **central}, enabled=True), "deploy.enabled", "docker")
    refused(deploy({**CENTRAL, "runner": "docker"}, enabled=True), "deploy.enabled", "not built")


def test_the_adapter_is_github_actions_and_its_workflow_a_file_name():
    refused(deploy(adapter="script"), "deploy.adapter", "not built")
    for bad in ("GitHub-Actions", "", 1, ["github-actions"], False):
        refused(deploy(adapter=bad), "deploy.adapter", "github-actions")
    assert deploy(workflow="Deploy_2.staging.yaml") is None
    for bad in ("deploy", "deploy.yml\n", "../deploy.yml", "sub/deploy.yml", "sub\\deploy.yml", ".yml", "deploy.yml.sh",
                "d\u00e9ploy.yml", "", 7, ["deploy.yml"]):
        refused(deploy(workflow=bad), "deploy.workflow")
    for end in (".yml", ".yaml"):  # no file name is longer than 255 bytes, so the first dispatch would fail
        assert deploy(workflow="a" * (255 - len(end)) + end) is None
        for length in (256 - len(end), 10 ** 6):
            refused(deploy(workflow="a" * length + end), "deploy.workflow", "255 characters")


def test_what_the_deploy_runs_is_protected():
    """A branch that changes a protected path fails the gate, so no job can change what a deploy runs."""
    def with_paths(paths):
        return deploy_config.deploy_problem({**PROJECT, "protected_paths": paths}, CENTRAL, NAME, HOSTS)
    flows, actions, script = PROJECT["protected_paths"]
    for paths in ([".github/*", script], ["*"], [flows, ".github/actions/**", "scripts/*"], [flows, actions, "Scripts/*.SH"],
                  [".GitHub/Workflows*", actions, script]):
        assert with_paths(paths) is None, paths
    refused(with_paths([actions, script]), "deploy.workflow: ", ".github/workflows/*", "protected_paths")
    refused(with_paths([flows, script]), "deploy: ", ".github/actions/*", "protected_paths")
    refused(with_paths([flows, actions]), "deploy.protected_scripts", "scripts/deploy.sh", "protected_paths")
    # Each of these leaves some file of the folder open. One open workflow is enough: deploy.yml may call it, or it may
    # name the deploy's GitHub environment itself.
    for part in ("", "/", "/?", "/x*", "/deploy.yml", "/deploy*", "/*.yml", "/*/*"):
        refused(with_paths([actions, script, f".github/workflows{part}"]), "deploy.workflow: ", ".github/workflows/*")
        refused(with_paths([flows, script, f".github/actions{part}"]), "deploy: ", ".github/actions/*")
    for part in ("*.yml", "*/action.yml", "*/deploy.yml"):
        refused(with_paths([actions, script, part]), "deploy.workflow: ", ".github/workflows/*")
        refused(with_paths([flows, script, part]), "deploy: ", ".github/actions/*")
    for bad in (None, "*", {"*": 1}, [7], ["*", None]):
        refused(with_paths(bad), "protected_paths: ", "list")
    refused(deploy_config.deploy_problem({k: v for k, v in PROJECT.items() if k != "protected_paths"}, CENTRAL, NAME, HOSTS),
            "protected_paths: ", "list")


def test_protected_scripts_are_plain_paths_in_the_repo():
    def with_scripts(scripts):
        project = {**PROJECT, "protected_paths": ["*"], "deploy": block(protected_scripts=scripts)}
        return deploy_config.deploy_problem(project, CENTRAL, NAME, HOSTS)
    for scripts, ok in (([], True), (["a.sh", ".ci/b.sh", "a..b/c.sh"], True), ([f"s{n}" for n in range(20)], True),
                        ([f"s{n}" for n in range(21)], False), ("a.sh", False), ({"a.sh": 1}, False), (None, False)):
        assert (with_scripts(scripts) is None) == ok, (scripts, with_scripts(scripts))
    assert deploy(protected_scripts=["Scripts/Deploy.sh"]) is None, "the gate matches paths without their case"
    folder = "a" * 244 + "/"
    assert with_scripts(["x", folder * 2 + "b" * 10, "a/" + "b" * 255, "\u00e9" * 127, *RARE]) is None
    # 501 characters in all, and then a file or a folder whose name is over 255 bytes, which protects nothing
    for bad in (folder * 2 + "b" * 11, "b" * 256, "a/" + "b" * 256 + "/c", "\u00e9" * 128,
                "", ".", "..", "/a.sh", "//a.sh", "../a.sh", "a/../b.sh", "a/..", "./a.sh", "a//b.sh", "a/", "a\\b.sh",
                "C:/a.sh", "scripts/*.sh", "a?.sh", "a[1].sh", "a\n.sh", "a\x1b.sh", "\ud800", "a" * 501, 7, None):
        refused(with_scripts(["ok.sh", bad]), "deploy.protected_scripts", "path")
    refused(deploy(protected_scripts=["\u65e5\u672c.sh"]), 'deploy.protected_scripts: "\\u65e5\\u672c.sh" is not in protected_paths')


def test_environments_are_staging_and_then_at_most_a_canary():
    staging, canary = DEPLOY["environments"]
    assert deploy(environments=[staging]) is None
    for bad in ([], [staging, canary, canary], None, staging, "staging"):
        refused(deploy(environments=bad), "deploy.environments", "one or two")
    refused(deploy(environments=[canary]), "deploy.environments[0].kind", "staging")
    refused(deploy(environments=[canary, staging]), "deploy.environments[0].kind", "staging")
    refused(deploy(environments=[staging, {**staging, "name": "canary"}]), "deploy.environments[1].kind", "canary")
    for kind in ("production", "Staging", "", None, 1, ["staging"]):
        refused(deploy(environments=[{**staging, "kind": kind}]), "deploy.environments[0].kind")
    refused(deploy(environments=[staging, {**canary, "name": "staging"}]), "deploy.environments[1].name", "different")
    for bad in (None, "staging", []):
        refused(deploy(environments=[bad]), "deploy.environments[0]: ", "object")
    refused(deploy(environments=[{**staging, "url": "x"}]), "deploy.environments[0].url", "unknown setting")
    for key in staging:
        refused(deploy(environments=[{k: v for k, v in staging.items() if k != key}]), f"deploy.environments[0].{key}", "not set")


def test_a_name_that_looks_like_production_is_refused_even_when_it_is_listed():
    staging, _ = DEPLOY["environments"]
    for name in ("prod", "production", "prod-eu", "production-eu", "live", "eu-live", "eu-prod", "prod2", "live2", "a-prod2-b"):
        central = {"deploy_environments": {NAME: [name]}}
        for kind in ("staging", "canary"):
            refused(deploy(central, environments=[{**staging, "name": name, "kind": kind}]), "deploy_environments", "production")
        refused(deploy(environments=[{**staging, "name": name}]), "deploy.environments[0].name", "production")
    for name in ("preview", "deliver", "olive"):  # the word must start with it
        central = {"deploy_environments": {NAME: [name]}}
        assert deploy(central, environments=[{**staging, "name": name}]) is None, name


def test_an_environment_must_be_on_the_central_list_of_this_project():
    staging, canary = DEPLOY["environments"]
    for central in ({}, {"deploy_environments": {}}, {"deploy_environments": {"project-beta": ["staging", "canary"]}},
                    {"deploy_environments": {NAME: []}}, {"deploy_environments": {NAME: ["canary"]}}):
        refused(deploy(central), "deploy.environments[0].name", "staging", "deploy_environments")
    refused(deploy({"deploy_environments": {NAME: ["staging"]}}), "deploy.environments[1].name", "canary")
    for bad in (None, [], "staging"):
        refused(deploy({"deploy_environments": bad}), "central deploy_environments: ", "object")
    for bad in (None, "staging", {"staging": 1}):
        refused(deploy({"deploy_environments": {NAME: bad}}), f"central deploy_environments.{NAME}: ", "list")
    for bad in ("Staging", "", "a" * 41, "staging\n", "a_b", 7, None):
        refused(deploy({"deploy_environments": {NAME: ["staging", bad]}}), f"central deploy_environments.{NAME}: ", "name")
        refused(deploy(environments=[{**staging, "name": bad}]), "deploy.environments[0].name", "name")
    long = "a" * 40
    assert deploy({"deploy_environments": {NAME: [long]}}, environments=[{**staging, "name": long}]) is None


def test_an_environment_uses_named_health_checks():
    staging, _ = DEPLOY["environments"]
    many = {f"check-{n}": DEPLOY["health"]["home"] for n in range(6)}
    assert deploy(health=many, environments=[{**staging, "health": list(many)[:5]}]) is None
    for bad in ([], list(many), None, "check-0", [7], [["check-0"]], ["check-0", "check-0"]):
        refused(deploy(health=many, environments=[{**staging, "health": bad}]), "deploy.environments[0].health")
    refused(deploy(environments=[{**staging, "health": ["home", "gone"]}]), "deploy.environments[0].health", "gone")


def test_a_health_check_is_complete_and_can_fail():
    for bad in (None, {}, [], "home"):
        refused(deploy(health=bad), "deploy.health: ", "object")
    for key in ("", "a b", "a.b", "a" * 41, "a\n"):
        refused(deploy(health={**DEPLOY["health"], key: DEPLOY["health"]["home"]}), "deploy.health: ", "name")
    refused(deploy(health={**DEPLOY["health"], "home": None}), "deploy.health.home: ", "object")
    refused(health(method="POST"), "deploy.health.home.method", "unknown setting")
    for key in ("url", "status", "max_ms", "passes", "every_seconds"):
        refused(health(**{key: OUT}), f"deploy.health.home.{key}", "not set")
    for status in (200, 204, 399):
        assert health(status=status) is None
    for bad in (199, 400, "200", True, 200.0, [200]):
        refused(health(status=bad), "deploy.health.home.status", "from 200 to 399")
    assert health(contains=OUT) is None
    # any text that a body can hold: the prober takes it too
    for marker in ("x", "x" * 64, "r\u00e9 ussi", "Pr\u00eat\u00a0!", "line1\nline2", "a\tb", "\U0001f469" * 64, *RARE):
        assert health(contains=marker) is None, ascii(marker)
    # an empty marker is in every body, and one of spaces in nearly every one; half a surrogate pair is in none
    for bad in (None, "", " ", "\n\t\u00a0", "x" * 65, 7, ["x"], "\ud800", "a\udfffb"):
        refused(health(contains=bad), "deploy.health.home.contains")


def test_each_number_is_in_its_range_and_only_tightens_its_central_limit():
    staging = {**DEPLOY["environments"][0], "health": ["home"]}
    home = lambda c, **change: deploy(c, environments=[staging], health={"home": {**DEPLOY["health"]["home"], **change}})
    cases = [  # limit, how to set the project's value, its name, lowest, highest, default, and whether it is a minimum
        ("min_passes", lambda c, v: home(c, passes=v), "deploy.health.home.passes", 1, 20, 3, True),
        ("max_every_seconds", lambda c, v: home(c, every_seconds=v), "deploy.health.home.every_seconds", 10, 300, 60, False),
        ("max_max_ms", lambda c, v: home(c, max_ms=v), "deploy.health.home.max_ms", 100, 30000, 5000, False),
        ("max_deadline_minutes", lambda c, v: deploy(c, environments=[{**staging, "deadline_minutes": v}]),
         "deploy.environments[0].deadline_minutes", 5, 120, 60, False),
        ("max_rehearsal_age_days", lambda c, v: deploy(c, rehearsal_max_age_days=v),
         "deploy.rehearsal_max_age_days", 1, 90, 30, False),
    ]
    for limit, put, where, low, high, default, least in cases:
        loosest = {**CENTRAL, "deploy_limits": {**LOOSE, limit: low if least else high}}
        assert put(loosest, low) is None and put(loosest, high) is None, limit
        for bad in (low - 1, high + 1, float(high), str(high), True, [high], 10 ** 12, -high):
            refused(put(loosest, bad), where, f"from {low} to {high}")
        step = -1 if least else 1  # towards the loose side
        for central, bound in (({**CENTRAL, "deploy_limits": {k: v for k, v in LOOSE.items() if k != limit}}, default),
                               ({**CENTRAL, "deploy_limits": {**LOOSE, limit: default - step}}, default - step)):
            assert put(central, bound) is None, (limit, bound)
            assert put(central, bound - step) is None, f"{limit}: a stricter project value is fine"
            refused(put(central, bound + step), where, str(bound + step), limit, str(bound))
        for bad in (low - 1, high + 1, None, str(low), True):
            refused(put({**CENTRAL, "deploy_limits": {limit: bad}}, default),
                    f"central deploy_limits.{limit}", f"from {low} to {high}")


def test_a_check_is_watched_for_long_enough():
    """passes x every_seconds, which neither limit alone holds up: 3 passes, 10 seconds apart, are over in half a minute."""
    refused(health(passes=3, every_seconds=10), "deploy.health.home: ", "30 seconds", "min_observation_seconds", "60")
    assert health(passes=6, every_seconds=10) is None and health(passes=3, every_seconds=20) is None
    central = {**CENTRAL, "deploy_limits": {"min_observation_seconds": 90}}
    assert health(central, passes=3, every_seconds=30) is None
    refused(health(central, passes=4, every_seconds=22), "deploy.health.home: ", "88 seconds", "90")
    for bad in (9, 6001, "60", None, True):
        refused(health({**CENTRAL, "deploy_limits": {"min_observation_seconds": bad}}),
                "central deploy_limits.min_observation_seconds", "from 10 to 6000")


def test_one_slow_probe_is_refused_twice():
    """The design's example, every_seconds 300 with passes 1: each default refuses it without the other."""
    slow = {"every_seconds": 300, "passes": 1}
    refused(health(**slow), "deploy.health.home.")
    for limit, setting in (("min_passes", "passes"), ("max_every_seconds", "every_seconds")):
        central = {**CENTRAL, "deploy_limits": {k: v for k, v in LOOSE.items() if k != limit}}
        refused(health(central, **slow), f"deploy.health.home.{setting}", limit)


def test_a_health_url_is_plain_https_on_443():
    host = "staging.project-alpha.example"
    for url in (f"https://{host}", f"https://{host}/", f"https://{host}:443", f"https://{host}:443/healthz",
                "https://Staging.Project-Alpha.Example/a%20b/c;d=1"):
        assert health(url=url) is None, url
    for bad in (f"http://{host}/", f"HTTPS://{host}/", f"//{host}/", host, f"https://{host}:8443/", f"https://{host}:80",
                f"https://{host}:0443/", f"https://{host}:/", f"https://user@{host}/", f"https://user:pw@{host}/",
                f"https://{host}/?full=1", f"https://{host}/?", f"https://{host}/#top", f"https://{host}#",
                f"https://{host}./", f"https://{host}/a b", f" https://{host}/", f"https://{host}/\n", f"https://{host}\t/",
                f"https://{host}\\@a.example/", f"https://{host}/r\u00e9ussi", "https://st\u00e4ging.example/",
                "https://localhost/", "https://[::1]/", "https://", "", None, 7, [f"https://{host}/"]):
        refused(health(url=bad), "deploy.health.home.url", "https://")
    longest = f"https://{host}/".ljust(2000, "a")
    assert health(url=longest) is None
    for url in (longest + "a", longest + "a" * 70000):
        refused(health(url=url), "deploy.health.home.url", "2000 characters")
    request = {"project": "p" * 255, "url": longest, "status": 399, "contains": "\U0001f469" * 64, "max_ms": 30000}
    assert len(json.dumps(request)) < 64 * 1024, "the prober refuses a longer request line"
    # Nor a host that no lookup can find, which would make every probe fail: a part over 63 characters, or over 253 in all.
    part, listed = "a" * 63, "project-alpha.example"
    for found in (f"{part}.{listed}", ".".join([part, part, part, "a" * 39, listed])):
        assert health(url=f"https://{found}/", hosts=f"{HOSTS}.{listed}") is None, found
    for lost in (f"{part}a.{listed}", ".".join([part, part, part, "a" * 40, listed]), "a." * 900 + listed):
        refused(health(url=f"https://{lost}/", hosts=f"{HOSTS}.{listed}\n{lost}"), "deploy.health.home.url", "253", "63")
    # The prober refuses a URL of any other shape, and the deploy would then be rolled back for its config.
    prober = ROOT / "deploy" / "prober.py"  # RM-071, slice 12: on a branch of its own until it merges
    if prober.exists():
        theirs = re.search(r'^URL = re\.compile\(r"(.*)"\)$', prober.read_text(encoding="utf-8"), re.M)
        assert theirs and theirs[1] == deploy_config.URL.pattern, "the prober's URL rule and the config's have drifted"


def test_a_health_host_must_be_on_the_projects_allow_list():
    for hosts in (None, "", "\n# staging.project-alpha.example\n", "project-alpha.example\n", "staging.project-alpha.example.org",
                  ".staging.project-alpha.example"):
        refused(deploy(hosts=hosts), "deploy.health.home.url", "staging.project-alpha.example is not on",
                "deploy/allow/health/project-alpha.txt")
    for hosts in ("other.example\r\nSTAGING.project-alpha.example  # the web app\r\n", ".other.example\n.project-alpha.example"):
        assert deploy(hosts=hosts) is None, hosts
    refused(health(url="https://evilproject-alpha.example/", hosts=".project-alpha.example"),
            "deploy.health.home.url", "evilproject-alpha.example is not on")
    api = {**DEPLOY["health"]["api"], "url": "https://api.example/"}
    refused(deploy(health={**DEPLOY["health"], "api": api}), "deploy.health.api.url", "api.example is not on")


def test_the_allow_list_is_read_once_however_many_checks_there_are():
    """This runs before every run, and a list read again for each check took over a minute for a large config."""
    class Hosts(str):
        reads = 0

        def splitlines(self, *args):
            self.reads += 1
            return super().splitlines(*args)

    hosts = Hosts(HOSTS)
    assert deploy(hosts=hosts, health={**DEPLOY["health"], **{f"check-{n}": DEPLOY["health"]["api"] for n in range(50)}}) is None
    assert hosts.reads == 1, hosts.reads


def test_a_rule_the_proxy_would_skip_allows_nothing():
    """The list has proxy.py's format, and the prober reads it with proxy.py's rule_ok, so the two must agree."""
    host = "staging.project-alpha.example"
    staging = {**DEPLOY["environments"][0], "health": ["home"]}
    for rule, probed in ((host, host), (".project-alpha.example", host), (".example", host), ("*", host),
                         ("*.project-alpha.example", host), (f"https://{host}", host), (f"{host}:443", host), (f"{host}.", host),
                         ("192.0.2.7", "192.0.2.7"), (".2.7", "192.0.2.7"), (".0.2.7", "192.0.2.7"), ("a.7b", "a.7b")):
        home = {**DEPLOY["health"]["home"], "url": f"https://{probed}/"}
        why = deploy(hosts=rule, health={"home": home}, environments=[staging])
        assert (why is None) == (proxy.rule_ok(rule) is None), (rule, why, proxy.rule_ok(rule))


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
