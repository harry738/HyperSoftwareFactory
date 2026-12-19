"""The supply chain is pinned: every workflow action by full commit SHA (GitHub-owned only), every deploy/Dockerfile
base by digest, Claude Code by version, the Python requirements by hash, and Dependabot watches all three.
No network, Docker or model calls.

Run from anywhere: python scripts/test_supply_chain_pins.py
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCKERFILE = (ROOT / "deploy" / "Dockerfile").read_text(encoding="utf-8")
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.y*ml"))


def test_every_action_is_github_owned_and_pinned_to_a_commit_with_its_version():
    uses = [(p.name, l.strip()) for p in WORKFLOWS for l in p.read_text(encoding="utf-8").splitlines()
            if re.match(r"\s*(- )?uses:", l)]
    assert uses, "the workflows use actions"
    for name, line in uses:
        m = re.fullmatch(r"(?:- )?uses: (\S+?)/(\S+)@([0-9a-f]{40}) # v\d+(\.\d+)*", line)
        assert m, f"{name}: {line} is not pinned to a full commit SHA with its version in a comment"
        assert m[1] in ("actions", "github"), f"{name}: {line} is not a GitHub-owned action"


def test_every_dockerfile_base_is_pinned_by_digest():
    first = DOCKERFILE.index("\nFROM ")
    args = dict(re.findall(r"^ARG (\w+)=(\S*)$", DOCKERFILE[:first], re.M))
    froms = re.findall(r"^FROM (\S+)", DOCKERFILE, re.M)
    assert len(froms) == 3, froms
    for image in froms:
        expanded = re.sub(r"\$\{(\w+)\}", lambda m: args[m[1]], image)
        assert re.fullmatch(r"[\w./-]+:[\w.-]+@sha256:[0-9a-f]{64}", expanded), f"{image} -> {expanded} has no digest"


def test_a_build_at_another_version_fails_unless_its_digest_is_cleared():
    for tool in ("python", "node"):
        assert f"clear {tool.upper()}_DIGEST to build another version" in DOCKERFILE, tool


def test_claude_code_has_an_explicit_default_version_that_compose_does_not_blank():
    assert re.search(r"^ARG CLAUDE_VERSION=\d+\.\d+\.\d+-\d+$", DOCKERFILE, re.M), "CLAUDE_VERSION has no default"
    compose = (ROOT / "deploy" / "compose.yaml").read_text(encoding="utf-8")
    assert re.search(r"^\s+CLAUDE_VERSION:\s*$", compose, re.M), "compose passes CLAUDE_VERSION only when it is set"


def test_requirements_are_exact_and_hashed_and_installed_with_require_hashes():
    text = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    reqs = [r for r in re.split(r"(?<!\\)\n", text.replace("\\\n", " ")) if r.split("#")[0].strip()]
    assert reqs, "requirements.txt names packages"
    for req in reqs:
        assert re.match(r"[\w.-]+==[\w.]+ ", req), f"not an exact pin: {req[:60]}"
        assert re.search(r"--hash=sha256:[0-9a-f]{64}", req), f"no hash: {req[:60]}"
    assert "pip install --no-cache-dir --require-hashes -r /tmp/requirements.txt" in DOCKERFILE
    installs = [l for p in WORKFLOWS for l in p.read_text(encoding="utf-8").splitlines() if "pip install" in l]
    assert installs and all("--require-hashes" in l for l in installs), installs


def test_dependabot_watches_pip_docker_and_actions_weekly():
    text = (ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")
    for ecosystem in ("pip", "docker", "github-actions"):
        block = text.split(f"package-ecosystem: {ecosystem}\n", 1)
        assert len(block) == 2, ecosystem
        block = block[1].split("- package-ecosystem:", 1)[0]
        assert "interval: weekly" in block and "open-pull-requests-limit:" in block and "groups:" in block, ecosystem


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}")
    print("all passed")
