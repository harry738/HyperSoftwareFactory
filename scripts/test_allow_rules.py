"""RM-054: an over-broad or malformed allowlist rule is skipped, never widened; the good rules beside it still apply."""

import contextlib
import io
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "deploy"))
import proxy  # noqa: E402

BAD = [".com", ".", "*.example.com", "10.0.0.1", "example.com:443", "https://example.com", "example.com/x", "*"]
HOSTS = ["a.example.org", "example.com", "www.example.com", "10.0.0.1", "evil.com", "a.b.c.com", "github.com"]


def with_rules(text):
    proxy.ALLOW = Path(tempfile.mkdtemp())
    (proxy.ALLOW / "base.txt").write_text(text, encoding="utf-8")
    (proxy.ALLOW / "control.txt").write_text("", encoding="utf-8")


def test_refused_rules_allow_nothing():
    for rule in BAD:
        with_rules(rule + "\n")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            for host in HOSTS:
                assert not proxy.allowed(host, "job"), (rule, host)
        assert proxy.rule_ok(rule), rule
        assert f"SKIPPED base.txt: {rule}: " in out.getvalue(), (rule, out.getvalue())


def test_suffix_rule_still_works_and_bad_lines_keep_good_ones():
    with_rules(".com\nregistry.example.net\n*.example.com\n.example.org\n10.0.0.1\n")
    with contextlib.redirect_stdout(io.StringIO()):
        assert proxy.allowed("a.example.org", "job") and proxy.allowed("registry.example.net", "job")
        for host in ["example.org", "example.org.evil.com", "evil.com", "www.example.com"]:
            assert not proxy.allowed(host, "job"), host


def test_a_bad_rule_is_printed_once():
    with_rules("..example.com\n")
    with contextlib.redirect_stdout(io.StringIO()) as out:
        proxy.allowed("a.example.com", "job")
        proxy.allowed("b.example.com", "job")
    assert out.getvalue().count("SKIPPED base.txt: ..example.com: not a host name") == 1, out.getvalue()


def test_repo_allowlists_have_no_refused_rules():
    for f in sorted((ROOT / "deploy" / "allow").glob("*.txt")):
        for line in f.read_text(encoding="utf-8-sig").splitlines():
            rule = line.split("#", 1)[0].strip().lower()
            assert not rule or proxy.rule_ok(rule) is None, (f.name, rule)


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}")
    print("all passed")
