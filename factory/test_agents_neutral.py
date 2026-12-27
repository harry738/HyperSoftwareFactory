"""Tests that the stage agents stay project-neutral (RM-081). Run: python factory/test_agents_neutral.py

A database product or row-level-security term in .claude/agents/, or in the drafts of factory/drafts/agents/, belongs in
the project's own AGENTS.md, from reference/sql-rls-checklist.md. The generic word SQL stays allowed."""

import re
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
AGENTS = REPO / ".claude" / "agents"
DRAFTS = REPO / "factory" / "drafts" / "agents"
FORBIDDEN = re.compile(
    r"supabase|postgres|mysql|sqlite|mongodb|firestore|firebase|service[_ ]role|create\s+policy"
    r"|row[- ]level security|\bRLS\b|auth\.uid", re.IGNORECASE)


def project_terms(folder):
    hits = []
    for path in sorted(Path(folder).glob("*.md")):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            for m in FORBIDDEN.finditer(line):
                hits.append(f"{path.name}:{n}: {m.group(0)}")
    return hits


def test_agents_name_no_database_product_or_rls_term():
    assert list(AGENTS.glob("*.md")), AGENTS
    assert project_terms(AGENTS) == [], project_terms(AGENTS)
    assert list(DRAFTS.glob("*.md")), DRAFTS
    assert project_terms(DRAFTS) == [], project_terms(DRAFTS)


def test_scan_catches_a_planted_term_and_allows_sql():
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "a.md").write_text("Input never reaches SQL unescaped.\nURLs are fine.\n", encoding="utf-8")
        assert project_terms(tmp) == []
        (Path(tmp) / "b.md").write_text("Check the service_role key.\nCREATE POLICY p ON t;\nRLS on\n",
                                        encoding="utf-8")
        assert project_terms(tmp) == ["b.md:1: service_role", "b.md:2: CREATE POLICY", "b.md:3: RLS"]


def test_checklist_is_project_owned_and_linked():
    checklist = (REPO / "reference" / "sql-rls-checklist.md").read_text(encoding="utf-8")
    assert "AGENTS.md" in checklist and ".claude/agents/" in checklist
    assert len(re.findall(r"^\d+\. ", checklist, re.MULTILINE)) >= 7
    assert "sql-rls-checklist.md" in (REPO / "reference" / "running-the-central-factory.md").read_text(
        encoding="utf-8")


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
