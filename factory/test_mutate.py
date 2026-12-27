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
    assert not ok("api/v2/gen.py", "api/*/gen.py") and not ok("x/gen/a.py", "gen/*"), "a segment may be a wildcard"
    # "/" or "*" must not turn into "every file is excluded"
    for bad in ("", "/", "//", "a//b", "/abs/", "../x", "./x", "*", "**", "?*", "*/", "*/*", "??/"):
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


def test_every_comparison_counts_with_or_without_spaces():
    order = lambda line, path: after(line, path, "cmp-ord")
    assert order("if a<b and c>d:", "a.py") == ["if a>=b and c>d:", "if a<b and c<=d:"]
    assert order("if (a<b && c>d) {", "a.ts") == ["if (a>=b && c>d) {", "if (a<b && c<=d) {"]
    for path, line in (("a.ts", "if (a<b||c>d) {"), ("a.py", "if lo<x and x>hi:"), ("a.py", "return f(a<b, c>d)"),
                       ("a.js", "for(i=0;i<n;i++) if(a[i]>m) m=a[i];"), ("a.js", "for(i=0;i<n;i++){if(x>y){}}"),
                       ("a.js", "x=(a<b)==(c>d)"), ("a.js", "(a,b)=>a<b?-1:a>b?1:0"), ("a.js", "f(i<=n, x>y)"),
                       ("a.tsx", "<p a={x<y} b={x>y}>{x}</p>"), ("a.php", "<?php if ($a<$b || $a>3) echo 1 ?>"),
                       ("a.php", "if ($a<$b and $c>$d) {"), ("a.js", "x=a<b;y=c>d")):
        assert len(order(line, path)) == 2, (line, order(line, path))
    for path, line, want in (
            ("a.py", "if x>-1:", "if x<=-1:"), ("a.ts", "if (x>-1) {", "if (x<=-1) {"), ("a.py", 'if x<"b":', 'if x>="b":'),
            ("a.js", "if (x<.5) {", "if (x>=.5) {"), ("a.py", "if x >0:", "if x <=0:"), ("a.py", "if x< 0:", "if x>= 0:"),
            ("a.ts", "if (x <y) {", "if (x >=y) {"), ("a.js", "if (x<-1) {", "if (x>=-1) {"), ("a.php", "if ($a<$b) {", "if ($a>=$b) {"),
            ("a.php", "<?= $a>3 ?>", "<?= $a<=3 ?>")):
        assert order(line, path) == [want], (line, order(line, path))


def test_a_comparison_after_a_string_or_a_set_counts():
    order = lambda line, path="a.py": after(line, path, "cmp-ord")
    assert order('ok = ("a"<s, t>u)') == ['ok = ("a">=s, t>u)', 'ok = ("a"<s, t<=u)']
    assert order('if "a"<x<"z":') == ['if "a">=x<"z":', 'if "a"<x>="z":']
    assert len(order("if lo<x and {1}<s and y>hi:")) == 3 and len(order("ok = ({1}<s, t>{2})")) == 2
    for line in ("ok = 'a'<s", "ok = {1}<s", "ok = s<{1}", "ok = s>{1, 2}", 'ok = "b">s', "ok = d['k']<s"):
        assert len(order(line)) == 1, (line, order(line))
    assert order("if ('0'<c) {", "a.c") == ["if ('0'>=c) {"]
    for line in ('if c == "<":', 'x = "<b" + y', "x = '>' + y", 'f"<p>{x}</p>"', 'f"{a}<br>{b}"', '    {name}<br/>', "    {name}</p>",
                 '    {name}<a href="{url}">text</a>', '"quoted"<b>text</b>', 'x = f"{a:>{w}}"'):
        assert order(line) == [], (line, order(line))
    for path, line in (("a.tsx", '<p title="x">text</p>'), ("a.tsx", '  title="x">text</p>'), ("a.html", 'a "word"<br>text'),
                       ("a.ts", 'let r: Record<"a", string>;'), ("a.ts", "x = c === '<'")):
        assert order(line, path) == [], (line, order(line, path))


def test_the_ends_of_a_tag_or_a_type_list_are_not_comparisons():
    for path, line in (
            ("a.ts", "const m = new Map<string, List<number>>()"), ("a.ts", "let f: Foo<(a?: T) => void>;"),
            ("a.ts", "new Foo<() => void>(x)"),
            ("a.ts", "let x: Foo<{a: T; b: U}>;"), ("a.java", "Map<String, ? extends Foo> m;"), ("a.kt", "val m: Map<Int?, A>? = b"),
            ("a.tsx", "return <Foo"), ("a.tsx", "  return ok && <Foo"), ("a.tsx", "<Foo a={x && y} b={x ? y : z}>text</Foo>"),
            ("a.tsx", "{items.map(x => <li key={x}>text</li>)}"), ("a.html", '<a href="/x?y=1">text</a>'),
            ("a.py", 'p = r"(?P<name>a)(?P<n>[0-9])(?<!x)(?<=x)"'), ("a.py", 'print("usage: x <file> [n]")'),
            ("a.py", 'f"{x:>10}{y:<5}"'), ("a.py", '"<b>" + x'), ("a.go", "ch<-v"), ("a.r", "x<-1"),
            ("a.sh", 'cmd 2>"$log"'), ("a.sh", 'cat <"$in" >$out'), ("a.php", "?>text")):
        assert after(line, path, "cmp-ord") == [], (line, after(line, path, "cmp-ord"))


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


def test_comments_of_other_languages_give_no_mutants():
    for path, comment in (
            ("a.sql", "-- a == b and c"), ("a.sql", "/* a\n and b */"), ("a.lua", "-- a == b"), ("a.lua", "--[[ a\n and b ]]"),
            ("a.hs", "-- a == b"), ("a.hs", "{- a\n== b -}"), ("a.html", "<!-- a and b\n a == b -->"), ("a.md", "<!-- a and b -->"),
            ("a.vue", "// a == b"), ("a.vue", "/* a == b */"), ("a.php", "# a == b"), ("a.php", "// a == b"), ("a.php", "/* a && b */"),
            ("a.zsh", "# a == b"), ("a.hcl", "# a == b"), ("a.tf", "// a == b"), ("a.tf", "/* a && b */"), ("a.nix", "# a == b"),
            ("a.bzl", "# a == b"), ("a.ps1", "<# a\n and b #>"), ("a.rb", "# a == b"), ("a.yml", "# a == b"), ("a.go", "// a == b")):
        text = f"{comment}\nx == y {comment}\nx == y\n"
        found = {(m.line, m.operator) for m in mutate.mutants(path, text, range(1, text.count("\n") + 1), COMMIT)}
        first = comment.count("\n") + 2
        assert found == {(first, "cmp-eq"), (text.count("\n"), "cmp-eq")}, (path, comment, found)
    assert after("x == 1# a == b", "a.py") == ["x != 1# a == b"], "tight in Python too"


def test_a_comment_mark_in_code_hides_nothing():
    js = ("const strip = s => s.replace(/[/*]+$/, '');\nexport function f(n, lo, hi) {\n  if (n >= lo && n <= hi) {\n    return true;\n"
          "  }\n  return n === lo || false;\n}\n/** docs a == b */\nconst g = (a, b) => a === b;\n")
    assert {line for line, *_ in swaps("a.js", js)} == {3, 4, 6, 9}
    for path, line in (
            ("a.ts", "let r = /[/*]/; let y = a && b; /* end */"), ("a.ts", "let r = /[//]/; let y = a && b;"),
            ("a.ts", "return /[/*]/.test(x) && b; /* end */"), ("a.ts", "f(/\\/[^/*\\]]/) && b /* end */"),
            ("a.tsx", "<p>http://x.test {a && b}</p>"), ("a.html", "<img src=//x.test> <input accept=image/*> a && b /* end */"),
            ("a.pl", "$x =~ s/#// && $b;"), ("a.pl", "$x =~ s/ #// && $b;"), ("a.pl", "s/a/ #/ && $b;"), ("a.rb", "x =~ / #/ && b"),
            ("a.sh", "grep -v ^# f && x"), ("a.sh", "[ $# -gt ${#a} ] && x"), ("a.nix", "a // b && c"), ("a.lua", "a // b && c"),
            ("a.php", "#[A(1)] f() && b"), ("a.md", "a // b /* c && d"), ("a.css", "url(http://x.test) && b")):
        assert len(after(line, path, "bool-op")) == 1, (path, line, after(line, path))
    assert after("a = b / 2; // c && d / 2", "a.js") == [] and after("a = (b) / c / d; /* c && d */", "a.js") == [], "divisions"


def test_a_mark_the_language_may_read_as_code_hides_nothing():
    for path, text in (
            ("a.sh", 'cat <<EOF\n<#\nEOF\n[ "$a" ] && x\n: #>'), ("a.yml", "a: <#\nb: x && y\nc: #>"),
            ("a.r", "f <- function(a) {\n  x <#\n  a && b\n  y #>\n}"), ("a.ps1", "$a = @'\n<#\n'@\n$b && $c\n'#>'"),
            ("a.php", "<!-- <?php if ($a && $b) { boom(); } ?> -->"), ("a.php", "<script>// <?php if ($a && $b) { ?>"),
            ("a.php", "<style>/* <?= $a && $b ?> */"), ("a.php", "<?php // why ?><?= $a && $b ?>"), ("a.php", "<?php # why ?><?= $a && $b ?>"),
            ("a.html", "<!-- {% if a && b %} -->"), ("a.md", "<!-- {{ a && b }} -->"), ("a.sql", "-- {% if a && b %}"),
            ("a.sql", "/*!40101 a && b */"), ("a.sql", "select x--1 && b"), ("a.hs", "f = a --> b && c"), ("a.hs", "f = a |-- b && c"),
            ("a.elm", "f = a --> b && c"), ("a.nix", "''\n  cp src/* $out\n  a && b\n  ls */x\n''"), ("a.tf", "ls src/* && b */"),
            ("a.awk", "ls src/* && b */"), ("a.js", "if (x) /[/*]/.test(y) && b; /* end */"), ("a.f90", "s = a // b && c"),
            ("a.jq", ".a // .b && .c"), ("a.pxd", "a // b && c")):
        found = [m for m in swaps(path, text) if m[1] == "bool-op"]
        assert len(found) == 1, (path, text, found)
    for path, comment in (("a.ps1", "<# a && b #>"), ("a.php", "<!-- a && b -->"), ("a.html", "<!-- a && b -->"), ("a.hs", "--- a && b"),
                          ("a.hs", "-- | a && b"), ("a.sql", "--a && b"), ("a.nix", "/* a && b */"), ("a.f90", "! a && b"),
                          ("a.jq", "# a && b"), ("a.vue", "<!-- {{ a && b }} -->"), ("a.js", "/*! a && b */")):
        assert after(f"x {comment}", path) == [], (path, comment)


def test_a_comment_mark_in_a_string_in_a_string_hides_nothing():
    for path, line in (
            ("a.py", 'y = f"{d["k#"]}" if a && b else c'), ("a.py", "y = rf'{d['k#']}' && c"), ("a.py", 'y = f"{f"{d["#"]}"}" && c'),
            ("a.js", "y = `${a ? `${b} // x` : c}` && z"), ("a.js", "y = `${a ? `/*` : c}` && z /* end */"),
            ("a.kt", 'y = "${d["k//"]}" && z'), ("a.cs", 'y = $"{d["k//"]}" && z'), ("a.sh", 'y="$(grep "x #y" f)" && z'),
            ("a.rb", 'y = "#{h["a #"]}" && z')):
        assert len(after(line, path, "bool-op")) == 1, (path, line, after(line, path))
    for path, line in (("a.py", 'y = f"({x}, {y:>{w}}"  # a && b'), ("a.py", 'y = "{"  # a && b'), ("a.js", "y = `a ${b}` // a && b"),
                       ("a.go", "y = `{` // a && b"), ("a.sh", 'y="$(f x)" # a && b'), ("a.js", "y = '(' + x // a && b"),
                       ("a.py", 'y = f"{d["k"]}"\nz = 1  # a && b')):
        assert after(line, path, "bool-op") == [], (path, line, after(line, path))


def test_only_a_string_alone_as_a_statement_is_a_docstring():
    live = lambda text: [line for line, op, *_ in swaps("a.py", text) if op == "bool-op"]
    for text, line in (
            ('Q = {\n    "k":\n        """a and b""",\n}', 3), ('def f():\n    f"""{a and b}"""\n    return 1', 2),
            ('def f():\n    x = d[1:\n    """a and b""" ]', 3), ('def f():\n    """a and b""" in c', 2), ('f"""{a and b}"""\n', 1),
            ('def f():\n    b"""a and b"""\n', 2), ('"""a and b""".run()\n', 1), ('def f(x={\n    1:\n    """a and b"""}): pass', 3),
            ('def f():\n    """a and b\n', 2)):
        assert live(text) == [line], (text, live(text))
    for text in ('def f(\n    a: int,\n    b=(1, "x:"),\n) -> d[1:2]:\n    """a and b"""\n', 'class A:  # why\n\n    # so\n    r\'\'\'a and b\'\'\'  # why\n',
                 '#!/bin/x\n# why\n"""a\nand b"""\r\nx = 1\n', 'cpdef int f(int a):\n    u"""a and b"""', 'def f():\n    """a and b"""; return 1\n'):
        assert live(text) == [], (text, live(text))


def test_strings_are_mutated_only_docstrings_are_comments():
    assert after('q = "a = 1 and b = 2"', "a.py") == ['q = "a = 1 or b = 2"']
    call = 'run(\n    """select a and b"""\n)\n'
    assert swaps("a.py", call) == [(2, "bool-op", 0, '"""select a or b"""')], "an argument, not a docstring"
    assert after('q = {"k": """a and b"""}', "a.py") == ['q = {"k": """a or b"""}'], "a : before it is not enough"
    assert len(swaps("a.py", 'x = 1\nq = lambda: """a and b"""\n')) == 1, "nor a line before it"
    assert len(swaps("a.toml", '"""a and b"""\n')) == 1, "only Python has them"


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
    for unit in ("=/[", "=/", "=/a[b]", "s/", "=/\\", "<a", "a?", "<!-- ", "--[[", "{-", "= ", "\n"):
        for path in ("a.js", "a.pl", "a.html", "a.lua", "a.hs"):
            text = unit * (60_000 // len(unit)) + "\\"
            mutate.mutants(path, text, [1, 2] if unit == "\n" else [1], COMMIT)
    for path, units in (("a.py", ('f"{', '"a"<', "}<a b=", "}<a ", '"""a"""\n', ":\n")), ("a.sh", ('"$(',)), ("a.js", ('"${',)),
                        ("a.sql", ("--", "/*!", "/* {{ */")), ("a.hs", ("-", "--> ")), ("a.ps1", ('@"\n',)), ("a.php", ("<!-- <?",))):
        for unit in units:
            mutate.mutants(path, unit * (60_000 // len(unit)), [1, 2] if "\n" in unit else [1], COMMIT)
    took = time.process_time() - start
    assert took < 30, f"{took:.0f}s: a scan is no longer linear in the text"


def test_nested_conditions_are_not_read_again_from_each_opener():
    read = []

    class Line(str):
        def __getitem__(self, key):
            part = str.__getitem__(self, key)
            read.append(len(part))
            return part
    n = 5000
    found = mutate._negate("a.js", Line("if(" * n + "x" + ")" * n))
    assert found and sum(read) < 1_000_000, (len(found), sum(read))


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
