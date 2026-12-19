"""RM-100: the OpenSSF Baseline Level 1 community files exist and say what they must: CONTRIBUTING.md
(tests, DCO sign-off, private security reports, operator merges), CODE_OF_CONDUCT.md (Contributor
Covenant 2.1 with attribution, CC BY 4.0, a contact that is not an email) and GitHub issue forms that parse."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
FORMS = ROOT / ".github" / "ISSUE_TEMPLATE"
SECURITY_URL = "https://github.com/harry738/HyperSoftwareFactory/security/advisories/new"
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def test_contributing():
    text = read("CONTRIBUTING.md")
    for needle in ("scripts/test.sh", "git commit -s", "Signed-off-by:", "Developer Certificate of Origin",
                   "(d) I understand and agree", "`factory`", "the operator merges", SECURITY_URL,
                   "CODE_OF_CONDUCT.md"):
        assert needle in text, needle
    assert not EMAIL.search(text), EMAIL.search(text).group(0)


def test_code_of_conduct():
    text = read("CODE_OF_CONDUCT.md")
    for needle in ("Contributor Covenant", "version 2.1", "## Attribution", "CC BY 4.0", SECURITY_URL):
        assert needle in text, needle
    assert "[INSERT" not in text
    assert not EMAIL.search(text), EMAIL.search(text).group(0)


def test_issue_forms_parse_with_required_keys():
    for name in ("bug_report.yml", "feature_request.yml"):
        form = yaml.safe_load((FORMS / name).read_text(encoding="utf-8"))
        assert form["name"] and form["description"], name
        assert isinstance(form["body"], list) and form["body"], name
        ids = [item["id"] for item in form["body"] if "id" in item]
        assert len(ids) == len(set(ids)), name
        for item in form["body"]:
            assert item["type"] in ("markdown", "textarea", "input", "dropdown", "checkboxes"), item
            key = "value" if item["type"] == "markdown" else "label"
            assert item["attributes"][key], (name, item)
        assert any(item.get("validations", {}).get("required") for item in form["body"]), name


def test_issue_config_blocks_blank_issues_and_points_to_security():
    config = yaml.safe_load((FORMS / "config.yml").read_text(encoding="utf-8"))
    assert config["blank_issues_enabled"] is False
    links = config["contact_links"]
    assert all(link["name"] and link["about"] for link in links)
    assert SECURITY_URL in [link["url"] for link in links]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
