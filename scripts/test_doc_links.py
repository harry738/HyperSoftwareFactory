"""RM-111: relative links in README.md, CONTRIBUTING.md, reference/ and docs/ resolve to a file that
exists, and a #anchor names a heading in its target. Links in fenced code blocks and inline code are skipped."""

import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
FENCE = re.compile(r"^(```|~~~).*?^\1", re.M | re.S)
CODE = re.compile(r"`[^`\n]*`")
SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
# Frozen pages: kept as written, so their links are not checked. One reason each (a trailing / skips a folder).
SKIP = {
    "docs/archive/": "frozen snapshots; old READMEs link as if they sat at the repo root",
}


def slugs(text):
    """GitHub-style heading anchors, plus explicit id=/name= anchors."""
    out, seen = set(), {}
    for h in re.findall(r"^#{1,6}\s+(.+?)\s*#*\s*$", FENCE.sub("", text), re.M):
        s = re.sub(r"[^\w\- ]", "", CODE.sub(lambda m: m.group(0)[1:-1], h).lower()).replace(" ", "-")
        out.add(s if s not in seen else f"{s}-{seen[s]}")
        seen[s] = seen.get(s, 0) + 1
    out.update(re.findall(r"""(?:id|name)=["']([^"']+)["']""", text))
    return out


def broken(path):
    text = path.read_text(encoding="utf-8")
    bad = []
    for target in LINK.findall(CODE.sub("", FENCE.sub("", text))):
        target = target.strip("<>")
        if SCHEME.match(target) or target.startswith("/"):
            continue
        file, _, anchor = target.partition("#")
        dest = (path.parent / file).resolve() if file else path
        if not dest.exists():
            bad.append(f"{target}: no such file")
        elif anchor and dest.suffix == ".md" and anchor.lower() not in slugs(dest.read_text(encoding="utf-8")):
            bad.append(f"{target}: no heading #{anchor}")
    return bad


def doc_files():
    files = [ROOT / "README.md", ROOT / "CONTRIBUTING.md"]
    files += sorted((ROOT / "reference").rglob("*.md")) + sorted((ROOT / "docs").rglob("*.md"))
    return [f for f in files if f.exists() and not any(f.relative_to(ROOT).as_posix().startswith(s) for s in SKIP)]


def test_checker_reports_broken_links_and_skips_code():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        (d / "other.md").write_text("# Real Heading\n", encoding="utf-8")
        (d / "page.md").write_text(
            "# Top\n[ok](other.md) [ok](other.md#real-heading) [ok](#top) [web](https://x.test/a)\n"
            "[gone](missing.md) [bad](other.md#nope)\n"
            "```\n[fenced](fenced-missing.md)\n```\n`[inline](inline-missing.md)`\n",
            encoding="utf-8")
        assert broken(d / "page.md") == ["missing.md: no such file", "other.md#nope: no heading #nope"]


def test_doc_links_resolve():
    assert all((ROOT / s).exists() for s in SKIP), "a SKIP entry names a path that is gone"
    bad = [f"{f.relative_to(ROOT).as_posix()}: {b}" for f in doc_files() for b in broken(f)]
    assert not bad, "broken links:\n" + "\n".join(bad)


def test_a_docs_only_pull_request_runs_this_file():
    """Such a pull request skips every test job, so the workflow's changes job runs this file itself."""
    wf = (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
    changes = wf[wf.index("\n  changes:\n"):wf.index("\n  ordered-ubuntu:\n")]
    assert "run: python3 scripts/test_doc_links.py\n" in changes


if __name__ == "__main__":
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            try:
                fn()
                print("ok", name)
            except AssertionError as e:
                failed += 1
                print("FAIL", name, e)
    sys.exit(1 if failed else 0)
