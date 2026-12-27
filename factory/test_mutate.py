"""The mutation helpers in factory/bin/mutate.py (RM-090, design reference/design/rm090-assurance.md section 5.1):
which files count, which mutants a touched line gives, the selection and the score. Fixed sources, exact lists; no
git, no process and no file is used. touched_lines() has its own tests in test_mutation_lines.py.

Run from anywhere: python factory/test_mutate.py
"""

import hashlib
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "bin"))
import mutate  # noqa: E402

COMMIT = "a" * 40


def swaps(path, text, lines=None, **kw):
    """[(line, operator, occurrence, after)] of the mutants; every line is touched when lines is None."""
    lines = range(1, text.count("\n") + 2) if lines is None else lines
    return [(m.line, m.operator, m.occurrence, m.after) for m in mutate.mutants(path, text, lines, COMMIT, **kw)]


def after(line, path="app.ts", operator=None):
    return [a for _, op, _, a in swaps(path, line) if operator in (None, op)]


def refused(call, *words):
    try:
        call()
    except ValueError as e:
        assert all(w in str(e) for w in words), e
        return
    raise AssertionError("not refused")


def test_eligible_matches_segments_and_file_names_not_substrings():
    ok = lambda path, *a, **kw: mutate.eligible(path, [".py", ".ts"], *a, **kw)
    for path in ("app.py", "attestation.py", "latest.ts", "contest/a.py", "src/tests.py", "testing/a.py", "A.PY"):
        assert ok(path), path
    for path in ("tests/x.py", "src/tests/deep/x.py", "test/a.ts", "ui/__tests__/a.ts", "test_a.py", "src/a_test.py",
                 "a.test.ts", "src/a.spec.ts"):
        assert not ok(path), path
        assert ok(path, default_excludes=False), path
    for path in ("README.md", "app.pyc", "py", "Makefile"):
        assert not ok(path), path


def test_the_projects_excludes_add_to_the_defaults():
    ok = lambda path, *exclude: mutate.eligible(path, [".py"], exclude)
    assert not ok("vendor/a.py", "vendor/") and not ok("src/vendor/x/a.py", "vendor/"), "a folder at any depth"
    assert ok("vendor.py", "vendor/") and ok("myvendor/a.py", "vendor/"), "whole segments only"
    assert not ok("tests/x.py", "vendor/") and not ok("a_test.py", "vendor/"), "the defaults still apply"
    assert not ok("src/gen/a.py", "src/gen/") and ok("src/a/gen/b.py", "src/gen/")
    assert not ok("api/a_pb2.py", "*_pb2.py") and ok("a_pb2/b.py", "*_pb2.py")
    assert not ok("x/api/gen.py", "api/gen.py") and ok("x/gen.py", "api/gen.py")
    for bad in ("", "/", "//", "a//b", "/abs/", "../x", "./x"):  # "/" must not turn into "every file is excluded"
        refused(lambda: ok("app.py", bad), "exclude")


def test_exact_mutants_of_a_fixed_source():
    text = "def f(a, b):\n    if a == b and a < 3:\n        return True\n    return a + b\n"
    found = mutate.mutants("app.py", text, [2, 4], COMMIT)
    assert [tuple(m)[1:] for m in found] == [
        ("app.py", 2, "cmp-eq", 0, "if a == b and a < 3:", "if a != b and a < 3:"),
        ("app.py", 2, "cmp-ord", 0, "if a == b and a < 3:", "if a == b and a >= 3:"),
        ("app.py", 2, "bool-op", 0, "if a == b and a < 3:", "if a == b or a < 3:"),
        ("app.py", 2, "neg-cond", 0, "if a == b and a < 3:", "if not (a == b and a < 3):"),
        ("app.py", 4, "arith", 0, "return a + b", "return a - b")], "line 3 (True) is not touched, so it gives none"
    want = hashlib.sha256("\0".join([COMMIT, "app.py", "2", "cmp-eq", "0"]).encode()).hexdigest()[:12]
    assert found[0].id == want
    assert mutate.mutants("app.py", text, [4, 2, 2], COMMIT) == found, "same input, same mutants, in any order"
    assert {m.id for m in mutate.mutants("app.py", text, [2, 4], "b" * 40)}.isdisjoint({m.id for m in found})


def test_one_mutant_per_occurrence():
    found = mutate.mutants("app.py", "x = 0 < a < 9\n", [1], COMMIT)
    assert [(m.operator, m.occurrence, m.after) for m in found] == [
        ("cmp-ord", 0, "x = 0 >= a < 9"), ("cmp-ord", 1, "x = 0 < a >= 9")]
    assert len({m.id for m in found}) == 2


def test_each_operator_swaps_both_ways():
    assert after("a == b") == ["a != b"] and after("a != b") == ["a == b"]
    assert after("a === b") == ["a !== b"] and after("a !== b") == ["a === b"]
    assert after("a < b") == ["a >= b"] and after("a >= b") == ["a < b"]
    assert after("a > b") == ["a <= b"] and after("a <= b") == ["a > b"]
    assert after("a && b") == ["a || b"] and after("a || b") == ["a && b"]
    assert after("a and b", "a.py") == ["a or b"] and after("a or b", "a.py") == ["a and b"]
    assert after("x = true") == ["x = false"] and after("x = false") == ["x = true"]
    assert after("x = True", "a.py") == ["x = False"] and after("x = False", "a.py") == ["x = True"]
    assert after("a + b") == ["a - b"] and after("a - b") == ["a + b"]
    assert after("    or b", "a.py") == ["and b"] and after("    a and\r", "a.py") == ["a or"], "continued conditions, CRLF"


def test_text_that_only_looks_like_an_operator_gives_none():
    for line in ("const f = (a) => a", "def f() -> int:", "x << 2", "x >> 2", "x >>= 1", "a <=> b", "ch <- v", "p->q",
                 "const m: Map<string, number>", "List<String> x", "Vec<T>x", "<div>", "</div>", "a+b", "-1", "x += 1", "i++",
                 "is_true", "truely", "band", "order", "x = y", "elif_ (x)", "a =~ b"):
        assert after(line) == [], line
    assert after("if(a<b)", operator="cmp-ord") == ["if(a>=b)"] and after("i>0") == ["i<=0"], "tight comparisons count"


def test_neg_cond():
    neg = lambda line, path: after(line, path, "neg-cond")
    assert neg("if (x) {", "a.ts") == ["if (!(x)) {"]
    assert neg("} else if (f(a) || g(')')) {", "a.ts") == ["} else if (!(f(a) || g(')'))) {"]
    assert neg("if (a) x(); if(b) y();", "a.ts") == ["if (!(a)) x(); if(b) y();", "if (a) x(); if(!(b)) y();"]
    assert neg("if (a &&", "a.ts") == [], "the condition goes on over more lines"
    assert neg("if x:", "a.py") == ["if not (x):"] and neg("elif x: return", "a.py") == ["elif not (x): return"]
    assert neg("if(a) and (b):", "a.py") == ["if not ((a) and (b)):"]
    assert neg("if d[a:b] == {1: ':'}:  # why: this", "a.py") == ["if not (d[a:b] == {1: ':'}):  # why: this"]
    assert neg("if n := f():", "a.py") == ["if not (n := f()):"]
    assert neg("x = [a for a in b if a]", "a.py") == [] and neg("if f(a,", "a.py") == []


def test_comments_give_no_mutants():
    py = ('#!/usr/bin/env python\n"""Reads a and b.\n\nTrue or false."""\nx = 1  # a == b\n# a and b\n'
          'def f():  # why\n    r"""a or b"""\n    return "#" == x\n')
    assert swaps("a.py", py) == [(9, "cmp-eq", 0, 'return "#" != x')]
    ts = ('// a == b\n/* a && b\n * a || b\n */ let y = a && b; // true\nlet u = "http://x" + y;\n'
          'let g = "src/**/*.ts"; let t = a || b;\n')
    assert swaps("a.ts", ts) == [(4, "bool-op", 0, "*/ let y = a || b; // true"),
                                 (5, "arith", 0, 'let u = "http://x" - y;'),
                                 (6, "bool-op", 0, 'let g = "src/**/*.ts"; let t = a && b;')]
    assert after("x = a // b == c", "a.py") == ["x = a // b != c"], "// divides in Python"


def test_strings_are_mutated_only_docstrings_are_comments():
    assert after('q = "a = 1 and b = 2"', "a.py") == ['q = "a = 1 or b = 2"']
    call = 'run(\n    """select a and b"""\n)\n'
    assert swaps("a.py", call) == [(2, "bool-op", 0, '"""select a or b"""')], "an argument, not a docstring"
    assert after('q = {"k": """a and b"""}', "a.py") == ['q = {"k": """a or b"""}'], "a : before it is not enough"
    assert len(swaps("a.py", 'x = 1\nq = lambda: """a and b"""\n')) == 1, "nor a line before it"


def test_an_unclosed_comment_hides_nothing_after_it():
    assert swaps("a.ts", "let r = /[/*]x/;\nlet y = a && b;\n") == [(2, "bool-op", 0, "let y = a || b;")]


def test_apply_changes_one_place():
    text = "a == b\r\nx = 0 < a < 9\r\nif a: b == b\n"
    for m in mutate.mutants("a.py", text, [1, 2, 3], COMMIT):
        new = mutate.apply(text, m)
        changed = [i for i, (o, n) in enumerate(zip(text.split("\n"), new.split("\n"), strict=True), 1) if o != n]
        assert changed == [m.line], (m, new)
        assert new.split("\n")[m.line - 1].strip() == m.after
    assert mutate.apply(text, mutate.mutants("a.py", text, [2], COMMIT)[1]) == "a == b\r\nx = 0 < a >= 9\r\nif a: b == b\n"
    m = mutate.mutants("a.py", text, [1], COMMIT)[0]
    refused(lambda: mutate.apply("a = b\n", m), "cmp-eq")


def test_a_long_line_is_clipped_in_the_record_and_whole_in_the_file():
    row = "x" * 5000 + " == " + "y" * 5000
    m, = mutate.mutants("a.js", row, [1], COMMIT)
    assert len(m.before) < 300 and " == " in m.before and " != " in m.after
    assert mutate.apply(row, m) == row.replace("==", "!=")


def test_hostile_text_does_not_hang():
    start = time.process_time()  # CPU time, so a busy host does not count
    for unit in ('\\"', "'", '"', "`", "/* ", '"""', "''' ", "a<", "a>", "if(", "(", "a==", "if (a) ", "\\", "# "):
        for path in ("a.py", "a.js"):
            mutate.mutants(path, unit * (60_000 // len(unit)), [1], COMMIT)
    took = time.process_time() - start
    assert took < 30, f"{took:.0f}s: a scan is no longer linear in the text"


def test_bad_input_is_refused():
    refused(lambda: mutate.mutants("a.py", "a == b\n", [7], COMMIT), "line 7")
    refused(lambda: mutate.mutants("a.py", "a == b\n", [0], COMMIT), "line 0")
    refused(lambda: mutate.mutants("a.py", "a == b\n", [1], COMMIT, operators=["cmp-eq", "typo"]), "typo")
    assert swaps("a.py", "if a == b:\n", operators=["cmp-eq"]) == [(1, "cmp-eq", 0, "if a != b:")]


def test_select_takes_the_lowest_ids():
    found = mutate.mutants("a.py", "a == b\n" * 30, range(1, 31), COMMIT)
    chosen = mutate.select(found, 5)
    assert [m.id for m in chosen] == sorted(m.id for m in found)[:5]
    assert mutate.select(list(reversed(found)), 5) == chosen, "the order given does not matter"
    assert len(mutate.select(found, 99)) == 30 and mutate.select(found, 0) == []


def test_score():
    assert mutate.score(["killed"] * 17 + ["survived"] * 3) == {"killed": 17, "survived": 3, "score": 0.85}
    assert mutate.score(["survived"]) == {"killed": 0, "survived": 1, "score": 0.0}
    assert mutate.score([]) == {"killed": 0, "survived": 0, "score": 0.0}, "no result is never a perfect score"
    refused(lambda: mutate.score(["killed", "refused"]), "refused")
    refused(lambda: mutate.score(["killed", None]), "None")


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print(f"ok  {name}", flush=True)
    print("all passed")
