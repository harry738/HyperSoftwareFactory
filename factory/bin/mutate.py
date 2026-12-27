"""Mutation testing helpers (RM-090, design reference/design/rm090-assurance.md section 5.1).

  touched_lines(diff_text)   {path: [line, ...]}: the candidate-side lines of each hunk in `git diff --unified=0`
                             output, sorted and de-duplicated; deleted files and pure-deletion hunks give none
  eligible(path, extensions, exclude, default_excludes)      whether a file's lines may be mutated
  mutants(path, text, lines, commit, operators)              [Mutant]: one per occurrence of each operator on `lines`
  apply(text, mutant)                                        the file's text with that one mutant in it
  select(mutants, n)                                         the n with the lowest ids
  score(results)                                             {"killed", "survived", "score"} of "killed"/"survived"

The gate writes touched_lines() to round-N/checks-mutation-lines.json for the project's mutation command, which should
mutate only those lines. The rest is for the engine's own mutation step (mutation_step.py). It is all pure: no I/O.

An operator is a swap of text, not of syntax. Comments and Python docstrings are blanked out first; other strings are
mutated like code, since a query or a command in one is behaviour too.
# ponytail: a swap can hit text that is not an operator (`a > b` in a message, a multi-line generic). It gives a
# mutant that survives or does not build; the project's `exclude` and `min_score` are the way out, not a parser. What
# looks like a comment, a tag or a type is told from code by the marks around it, and the doubt goes to code.
"""

import functools
import hashlib
import re
from collections import namedtuple
from fnmatch import fnmatchcase
from pathlib import PurePosixPath

HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
ESCAPES = {"a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13, '"': 34, "\\": 92}


def unquote(path):
    """A path as git prints it: double-quoted with C-style escapes (octal bytes for UTF-8) when it needs it."""
    if not (len(path) > 1 and path[0] == path[-1] == '"'):
        return path
    out, s, i = bytearray(), path[1:-1], 0
    while i < len(s):
        if s[i] == "\\" and s[i + 1:i + 4].isdigit() and len(s[i + 1:i + 4]) == 3:
            out.append(int(s[i + 1:i + 4], 8) & 0xFF)
            i += 4
        elif s[i] == "\\" and s[i + 1:i + 2] in ESCAPES:
            out.append(ESCAPES[s[i + 1]])
            i += 2
        else:
            out += s[i].encode()
            i += 1
    return out.decode("utf-8", "replace")


def touched_lines(diff_text):
    lines, path, header = {}, None, False
    for row in diff_text.split("\n"):  # git's terminator only: \r, \f, \x85 ... stay inside a content row
        if row.startswith("diff --git "):
            path, header = None, True
        elif header and row.startswith("+++ "):
            # git adds a tab after a path that contains a space; /dev/null is a deleted file
            name = unquote(row[4:].removesuffix("\t"))
            path = name[2:] if name.startswith("b/") else None
        elif m := HUNK.match(row):
            header = False
            start, count = int(m[1]), int(m[2] if m[2] is not None else 1)
            if path is not None and count:
                lines.setdefault(path, set()).update(range(start, start + count))
    return {p: sorted(n) for p, n in sorted(lines.items())}


# before and after are the line's text for the record, clipped; apply() makes the file from line, operator, occurrence
Mutant = namedtuple("Mutant", "id path line operator occurrence before after")
DEFAULT_EXCLUDES = ("tests/", "test/", "__tests__/", "test_*.py", "*_test.*", "*.test.*", "*.spec.*")


def _excluded(parts, pattern):
    """`vendor/` or `src/gen/` matches those whole folders at any depth; `*_pb2.py` or `api/gen.py` the end of the
    path. fnmatch in each segment, so nothing matches part of a name by accident."""
    want = pattern.removesuffix("/").split("/")
    # "/" or "*" would match every file, and switch the check off
    if {"", ".", ".."} & set(want) or not pattern.strip("*?/"):
        raise ValueError(f"exclude: {pattern!r} is not a folder/ or a file name")
    same = lambda have: len(have) == len(want) and all(map(fnmatchcase, have, want))
    if pattern.endswith("/"):
        return any(same(parts[i:i + len(want)]) for i in range(len(parts) - len(want)))
    return same(parts[-len(want):])


def eligible(path, extensions, exclude=(), default_excludes=True):
    """Has one of `extensions` and matches no exclude pattern. `exclude` adds to DEFAULT_EXCLUDES."""
    patterns = [*exclude, *(DEFAULT_EXCLUDES if default_excludes else ())]
    hits = [_excluded(path.split("/"), p) for p in patterns]  # every pattern is read, so a bad one is always refused
    return path.lower().endswith(tuple(e.lower() for e in extensions)) and not any(hits)


PYTHON = {".py", ".pyi", ".pyw", ".pyx", ".pxd", ".pxi", ".bzl", ".bazel", ".star"}
SHELL = {".sh", ".bash", ".zsh", ".ksh", ".fish", ".ps1", ".psm1"}
QUOTED = r"\\.|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'"  # an escape on its own keeps the scan linear
# here and below, what is not closed runs to the end of the text or line, so it is read once and not from each opener
TRIPLE = (r"(?P<doc>(?<!\w)[rRuUbBfF]{0,2}(?:\"\"\"(?:\\.|[^\\])*?(?:\"\"\"|\Z)|'''(?:\\.|[^\\])*?(?:'''|\Z)))")
TICKS = r"`(?:\\.|[^`\\])*(?:`|\Z)"
# A `/` where a value must start opens a regular expression, and a `//`, `/*` or ` #` in one is not a comment.
REGEX = (r"(?:=>?|[(,:\[!&|?{;]|(?<![\w$.])(?:return|typeof|case|yield|await|else|do|in|void)\b)\s*/(?![*/])"
         r"(?:\\(?:.|\Z)|\[(?:\\(?:.|\Z)|[^\]\\\n])*(?:\]|(?=\n)|\Z)|[^/\\\[\n])*(?:/|(?=\n)|\Z)")
PERL_REGEX = (r"(?<![\w$@%&.])(?:s|tr|y)/(?:\\.|[^/\\\n])*/(?:\\.|[^/\\\n])*/|(?:[~(,=!&|?{;]|(?<![\w$@%&.])"
              r"(?:if|unless|and|or|not|split|grep|when|return)\b)\s*(?:m|qr)?/(?:\\.|[^/\\\n])*/")
HERE = r"@(?P<at>[\"'])[^\S\n]*\n.*?(?:\n(?P=at)@|\Z)"  # PowerShell's string over more lines
BLOCKS = {"/*": "*/", "<!--": "-->", "--[[": "]]", "{-": "-}", "<#": "#>"}


def _scan(line, blocks=(), code=(), before=""):
    """The pattern that splits a language's text: strings, and other `code` that may hold a comment mark, then its
    block and line comments. `before` is a look-behind that a block comment needs."""
    ends = [rf"{before}{re.escape(b)}.*?(?:{re.escape(BLOCKS[b])}|\Z)" for b in blocks] or ["(?!)"]
    return re.compile("|".join([TRIPLE, QUOTED, *code, f"(?P<block>{'|'.join(ends)})", f"(?P<line>{line})"]), re.S)


# A mark is a comment only where the language is sure to read it as one. When in doubt it is code: a comment that is
# mutated lowers the score, and code taken for a comment is not checked at all.
HASH = r"(?<![^\s;])#[^\n]*"  # not `^#`, `$#`, `${#a}` or `s/#//`
SLASHES, WORD = r"(?<![:\[])//[^\n]*", r"(?<![^\s;,(){}])"  # not `http://`; in markup not `src=//host` either
SYMBOL = r"[!#$%&*+./<=>?@\\^|~:-]"  # Haskell reads `-->` and `|--` as operators
# C, Java, Go, Rust, JavaScript and every ending not listed here; `src/*` and `/[/*]/` open no comment
ANY = _scan(SLASHES, ["/*"], [TICKS, REGEX], r"(?<![\w\[])")
SCANS = {ending: scan for endings, scan in (
    (PYTHON, _scan(r"#[^\n]*")),
    (SHELL | {".yml", ".yaml", ".toml", ".r", ".jl", ".ex", ".exs", ".mk", ".cmake", ".jq"}, _scan(HASH)),
    ({".ps1", ".psm1"}, _scan(HASH, ["<#"], [HERE])),
    ({".rb", ".pl", ".pm", ".cr", ".coffee"}, _scan(HASH, code=[PERL_REGEX])),
    ({".tf", ".tfvars", ".hcl"}, _scan(f"{HASH}|{SLASHES}", ["/*"], before=WORD)),
    ({".nix"}, _scan(HASH, ["/*"], before=WORD)),  # `cp src/* $out` in a string over more lines
    ({".php"}, _scan(rf"(?:(?<![^\s;])#(?!\[)|{WORD}//)(?:(?!\?>)[^\n])*", ["/*", "<!--"], before=WORD)),
    ({".sql"}, _scan(r"(?:(?<![\w)])--|--(?!\S))[^\n]*", ["/*"])),  # `a--1` is a sum in MySQL
    ({".lua"}, _scan(r"--[^\n]*", ["--[["])),
    ({".hs", ".elm"}, _scan(rf"(?<!{SYMBOL})--+(?!{SYMBOL})[^\n]*", ["{-"])),
    ({".f", ".for", ".f77", ".f90", ".f95", ".f03", ".f08"}, _scan(r"![^\n]*")),  # `//` joins strings
    ({".xml", ".svg", ".md"}, _scan("(?!)", ["<!--"])),
    ({".html", ".htm", ".vue", ".svelte", ".astro"}, _scan(f"{WORD}//[^\\n]*", ["<!--", "/*"], [TICKS, REGEX], WORD)),
) for ending in endings}
# A template runs what is in the comments of its text: PHP, Jinja, dbt ... And MySQL runs a `/*! ... */`.
TEMPLATES, LIVE = {".php", ".html", ".htm", ".md", ".xml", ".sql"}, re.compile(r"<\?|<%|\{[{%]|\A/\*!")
DOCSTRING, ALONE = re.compile(r"[rRuU]?(\"\"\"|''').*\1", re.S), re.compile(r"[^\S\n]*(?:[#;\n]|\Z)")
VALUE = re.compile(r"[$#]\{|\{\$|(?<!\w)(?:[fF][rR]?|[rR][fF]|\$@?|@\$)[\"']")  # `${a}`, `#{a}`, `{$a}`, f"{a}", $"{a}"


@functools.lru_cache(16)  # asked for on every line
def _suffix(path):
    return PurePosixPath(path).suffix.lower()


def _cut(text, m):
    """Whether the string `m` ends inside a value put in it, so that the quote which ended it opens another string:
    `f"{d["k"]}"`, `"$(grep "x" f)"`. Its brackets do not pair up then."""
    odd = lambda a, b: m[0].count(a) != m[0].count(b) or m[0].rfind(a) > m[0].rfind(b)
    return ("$(" in m[0] and odd("(", ")")
            or odd("{", "}") and (VALUE.search(m[0]) or VALUE.search(text, max(0, m.start() - 3), m.start() + 3)))


def _code(path, text):
    """The text with comments and docstrings blanked out, every other character at its own place. A docstring is a
    triple-quoted Python string alone on its lines, at the start of the file or after the `:` that ends a statement's
    head: not after one inside brackets, and not an f-string, which runs what is in it. An unclosed `/*` is not a
    comment, so it hides nothing. Nor is what looks like one on a line after a string that _cut() doubts.
    # ponytail: strings inside the values of strings are not read, so a real comment after one is code too."""
    out, at, last, kind = [], 0, "", _suffix(path)  # last: the last character of code before the token
    depth, doubt = 0, False  # brackets open before the token
    for m in SCANS.get(kind, ANY).finditer(text):
        token, between = m[0], text[at:m.start()]
        last = between.strip()[-1:] or last
        depth += sum(map(between.count, "([{")) - sum(map(between.count, ")]}"))
        doubt = doubt and "\n" not in between
        if m["line"] or m["block"]:
            closed = m["line"] or any(token.startswith(b) and token.endswith(e) for b, e in BLOCKS.items())
            note = closed and not doubt and not (kind in TEMPLATES and LIVE.search(token))
        else:
            first = not between.rpartition("\n")[2].strip() and (at == 0 or "\n" in between)  # on its line
            note = (kind in PYTHON and m["doc"] and first and last in ("", ":") and not depth
                    and DOCSTRING.fullmatch(token) and ALONE.match(text, m.end()))
            doubt = doubt and "\n" not in token or _cut(text, m)
        out += [between, re.sub(r"[^\n]", " ", token) if note else token]
        last, at = last if note else token[-1], m.end()
    return "".join([*out, text[at:]])


def _table(pattern, swap):
    find = re.compile(pattern)
    return lambda path, line: [(m.start(), m.end(), swap[m[0]]) for m in find.finditer(line)]


ORDER = re.compile(r"(?<![<>=!?-])(?:<=|>=|<|>)(?![<>=])")  # not =>, ->, <<, >>, <=> or the (?<= of a pattern
# what parts of a line a tag or a list of types cannot span: && || ; and or, and the ? of a ?: but not of `Int?`
ANGLES = re.compile(r"[=-]>|[<>]=|<<|<\?(?:php|=)|(?P<cut>&&|\|\||;|(?<!\S)(?:and|or)(?!\S)|(?<=[\w)\]])\s?\?(?![>,.?)\]]))"
                    r"|[<>()\[\]{}]")
OPERAND, AFTER = re.compile(r"[\w)\]]\s*\Z"), re.compile(r"\s*(?:[\w(\[\"'`.$@*+~-]|&(?!&))")
SET_END = re.compile(r"[\w)\]}]\s*\Z")
TAG = re.compile(r"</?[A-Za-z][\w-]*(?:\s+[\w:@-]+=[^<>]*|\s*/?)>")
KEYWORD = re.compile(r"(?<![\w$.])(?:return|yield|default|case|else|await)\s+\Z")  # `return <div>` compares nothing


def _compares(line, bare, at):
    """Whether the `<` at `at` in a line of Python compares two values and opens no tag: Python has no lists of types,
    so it does after a word, but for `(?P<name>`; and, outside a string, after a string or a set."""
    if re.match(r"[\w)\]]", line[at - 1:at]):
        return line[at - 2:at] != "?P"
    return bare[at] == "<" and re.match(r"[\w}]", bare[at - 1:at]) and not TAG.match(line, at)


def _brackets(path, line, bare):
    """Where a `<` and its `>` are the two ends of a tag or of a list of types: `<div>`, `Map<K, V>`.
    # ponytail: outside Python the tight `f(a<b, c>d)` is read as a list of types, as TypeScript itself may do, and the
    # `>` of `<p v-if="a>b">` as the end of the tag. With spaces both are comparisons."""
    ends, opened, python = set(), [], _suffix(path) in PYTHON
    for m in ANGLES.finditer(line):
        token, at = m[0], m.start()
        spaced = not (line[at - 1:at] + line[at + 1:at + 2]).strip()
        if token in "([{":
            opened.append((token, at))
        elif token in ")]}":  # a `<` still open inside these brackets was a comparison
            while opened and opened.pop()[0] == "<":
                pass
        elif token == "<" and not spaced:
            if not (python and _compares(line, bare, at)):
                opened.append((token, at))
        elif token == ">" and not spaced and opened and opened[-1][0] == "<":
            ends |= {opened.pop()[1], at}
        elif m["cut"]:
            while opened and opened[-1][0] == "<":
                opened.pop()
    return ends


def _order(path, line):
    """Every `<=` and `>=`, and each lone `<` or `>` with a space on both sides or between two operands, when it is not
    a bracket. In a shell a tight one is a redirection unless words are on both sides."""
    if "<" not in line and ">" not in line:
        return []
    out, kind = [], _suffix(path)
    python = kind in PYTHON
    bare = re.sub(QUOTED, lambda m: "_" * len(m[0]), line)  # each string as one word, so it is an operand like a word
    brackets = _brackets(path, line, bare)
    for m in ORDER.finditer(line):
        s, e = m.span()
        left, right = line[max(0, s - 10):s], line[e:e + 10]
        # outside a string; after one a `>` can also end a tag that began on another line, though in Python it is code
        own = bare[s] == m[0][0] and (python or m[0] == "<")
        before = OPERAND.search(left) or own and (SET_END if python else OPERAND).search(bare[max(0, s - 10):s])
        after = AFTER.match(right) or own and python and right.lstrip()[:1] == "{"
        between = before and after and not KEYWORD.search(left)
        if kind in SHELL:
            between = re.search(r"[\w)\]]\Z", left) and re.match(r"[\w(]", right)
        elif m[0] == "<" and re.match(r"-\s", right) or right[:1] == "-" and kind in (".go", ".r"):
            between = False  # `x <- y`
        if len(m[0]) == 2 or not left[-1:].strip() and not right[:1].strip() or s not in brackets and between:
            out.append((s, e, {"<": ">=", ">=": "<", ">": "<=", "<=": ">"}[m[0]]))
    return out


IF_PAREN, IF_COLON = re.compile(r"(?<![\w.$])if\s*\("), re.compile(r"\s*(?:el)?if\b")
BRACKETS = re.compile(QUOTED + r"|`(?:\\.|[^`\\])*`|[()\[\]{}]|:(?!=)", re.S)
LONGEST = 1000  # a condition longer than this is not negated, so nested ones cannot add up


def _negate(path, line):
    """`if x:` to `if not (x):` in Python, `if (x)` to `if (!(x))` elsewhere, when the condition ends on the line."""
    start = IF_COLON.match(line) if _suffix(path) in PYTHON else None
    opened, closed, colon = [], {}, None
    for m in BRACKETS.finditer(line):
        if m[0] in "([{":
            opened.append(m.start())
        elif m[0] in ")]}" and opened:
            closed[opened.pop()] = m.start()
        elif m[0] == ":" and not opened and start and m.start() >= start.end():
            colon = m.start()
            break
    if _suffix(path) in PYTHON:
        found = [(start.end(), colon, " not ({})")] if colon else []
    else:
        found = [(m.end(), closed[m.end() - 1], "!({})") for m in IF_PAREN.finditer(line) if m.end() - 1 in closed]
    return [(s, e, new) for s, e, new in found if e - s <= LONGEST and line[s:e].strip()]


# name: (path, line of code) -> [(start, end, new)], left to right; `{}` in new is the text it replaces
FINDERS = {
    "cmp-eq": _table(r"(?<![=!<>])(?:===|!==|==|!=)(?!=)", {"==": "!=", "!=": "==", "===": "!==", "!==": "==="}),
    "cmp-ord": _order,
    "bool-op": _table(r"&&|\|\||(?<!\S)(?:and|or)(?!\S)", {"&&": "||", "||": "&&", "and": "or", "or": "and"}),
    "bool-lit": _table(r"\b(?:true|false|True|False)\b",
                       {"true": "false", "false": "true", "True": "False", "False": "True"}),
    "arith": _table(r"(?<=\s)[+-](?!\S)", {"+": "-", "-": "+"}),
    "neg-cond": _negate,
}
OPERATORS = tuple(FINDERS)
SHOWN = 120  # characters of the line kept on each side of a swap in the record


def _swap(row, s, e, new):
    return row[:s] + new.replace("{}", row[s:e].strip()) + row[e:]


def mutants(path, text, lines, commit, operators=OPERATORS):
    """The mutants on `lines` (1-based) of the file `path`, whose whole text is `text`. `commit` is in the ids, so a
    new commit gives a new selection. ValueError for an unknown operator, or a line the text does not have."""
    if unknown := set(operators) - set(FINDERS):
        raise ValueError(f"unknown mutation operators: {', '.join(sorted(unknown))}")
    rows, code, out = text.split("\n"), _code(path, text).split("\n"), []  # git's line end only, as touched_lines
    for line in sorted(set(lines)):
        if not 1 <= line <= len(rows):
            raise ValueError(f"line {line} is not in the file, which has {len(rows)}")
        for operator in operators if code[line - 1].strip() else ():
            for n, (s, e, new) in enumerate(FINDERS[operator](path, code[line - 1])):
                near = max(0, s - SHOWN)
                before = rows[line - 1][near:e + SHOWN]
                name = "\0".join([commit, path, str(line), operator, str(n)])
                out.append(Mutant(hashlib.sha256(name.encode("utf-8", "surrogatepass")).hexdigest()[:12], path, line,
                                  operator, n, before.strip(), _swap(before, s - near, e - near, new).strip()))
    return out


def apply(text, mutant):
    """`text` with the one swap `mutant` names. ValueError when it is not there: the text is not the one it came from."""
    rows, code = text.split("\n"), _code(mutant.path, text).split("\n")
    row = code[mutant.line - 1] if 1 <= mutant.line <= len(rows) else ""
    found = FINDERS[mutant.operator](mutant.path, row)
    if mutant.occurrence >= len(found):
        raise ValueError(f"no {mutant.operator} {mutant.occurrence} on line {mutant.line}")
    rows[mutant.line - 1] = _swap(rows[mutant.line - 1], *found[mutant.occurrence])
    return "\n".join(rows)


def select(mutants, n):
    """The n mutants with the lowest ids: the same commit always gives the same ones."""
    return sorted(mutants)[:n]


def score(results):
    """Counts of "killed" and "survived", and killed / all: 0.0 for no results. ValueError for any other result, so a
    run that went wrong cannot be left out of the score."""
    results = list(results)
    if odd := [r for r in results if r not in ("killed", "survived")]:
        raise ValueError(f"not a mutant's result: {odd[0]!r}")
    killed = results.count("killed")
    return {"killed": killed, "survived": len(results) - killed, "score": killed / len(results) if results else 0.0}
