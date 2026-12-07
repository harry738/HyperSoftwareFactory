"""Check that AGENTS.md keeps the rule that a factory job does not run the
engine suite (factory/test_run.py) during a stage, and that removing the rule
is caught. The check reads the rule's own subsection only, because AGENTS.md
names the engine suite elsewhere too.

Run from anywhere: python factory/test_agents_engine_rule.py
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HEADING = "### Factory jobs: leave the engine suite out"
REQUIRED = ["`scripts/test.sh engine`", "`factory/test_run.py`", "`scripts/test.sh others`"]


def rule_body(text):
    """The body of the rule's subsection, up to the next heading, or "" when it is absent."""
    lines = text.splitlines()
    if HEADING not in lines:
        return ""
    body = []
    for line in lines[lines.index(HEADING) + 1:]:
        if re.match(r"#{1,6} ", line):
            break
        body.append(line)
    return "\n".join(body)


def missing_from(body):
    missing = [s for s in REQUIRED if s not in body]
    if "do not run" not in body.lower():
        missing.append("a 'do not run' statement")
    return missing


def test_agents_md_has_the_rule():
    missing = missing_from(rule_body((ROOT / "AGENTS.md").read_text(encoding="utf-8")))
    assert not missing, f"AGENTS.md '{HEADING}' is missing: {', '.join(missing)}"


def test_removing_the_rule_is_caught():
    text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    stripped = text.replace(HEADING + "\n" + rule_body(text), "")
    assert HEADING not in stripped
    assert "scripts/test.sh engine" in stripped and "factory/test_run.py" in stripped
    assert missing_from(rule_body(stripped)) == [*REQUIRED, "a 'do not run' statement"]


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
