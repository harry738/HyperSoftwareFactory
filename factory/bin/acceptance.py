"""The spec contract (RM-010): each acceptance criterion in the issue gets a stable ID from its place in the
issue (AC-1, AC-2, ...), and a spec that drops one does not pass. Plain text matching: no model decides it.

The issue's criteria are the top-level list items under its `Acceptance` heading (`## Acceptance`,
`**Acceptance criteria**`, or `Acceptance:` on a line of its own), up to the next heading or `Label:` line.
The spec carries criterion N as `AC-N: <the issue's words>` under `## Acceptance criteria`, then how to verify
it. Markdown marks (`*`, `_`, backticks) and case do not count in the match.

RM-079: the code review must give PASS for every AC ID in the spec. A FAIL, an ID with no verdict, or a spec
or review that cannot be read turns its PASS into CHANGES (`verdict_problems`, applied by `job sync`).

No silent narrowing: a spec that drops, merges or rewords an issue criterion is refused, unless it says so on a
line `NARROWED: AC-<n>: <why>`. Then the job stops for a person (`narrowings`): no model narrows the scope.

Explicit scope constraints: the list items under the issue's `Out of scope` heading get IDs OOS-1, OOS-2, ... the
same way. The spec carries each as `OOS-N: <the issue's words>` under `## Out of scope`, and the code review gives
`OOS-N: RESPECTED` or `VIOLATED` under `## Scope`; a VIOLATED or missing verdict counts like a FAIL.

Stable requirement IDs: the list items under the issue's `Requirements` headings get IDs REQ-1, REQ-2, ... the same
way. The spec carries each as `REQ-N: <the issue's words> (AC-1, AC-3)` under `## Requirements`, with no words added,
naming at least one AC ID it has, so the verdicts on those ACs cover the requirement (`requirement_problems`). A note
after an entry, or prose in another section, is not read: whether it narrows a requirement is the reviewers' to judge."""

import re

ISSUE_HEADING = re.compile(r"#{1,6}\s*acceptance(?:\s+criteria)?\s*:?|(\*\*|__)acceptance(?:\s+criteria)?[.:]?\1:?"
                           r"|acceptance(?: criteria)?:", re.I)
OTHER_HEADING = re.compile(r"#{1,6}\s|(\*\*|__)[^*_].*\1:?$")
SCOPE_HEADING = re.compile(r"#{1,6}\s*out of scope\s*:?|(\*\*|__)out of scope[.:]?\1:?|out of scope:", re.I)
REQ_HEADING = re.compile(r"#{1,6}\s*requirements\s*:?|(\*\*|__)requirements[.:]?\1:?|requirements:", re.I)
# An issue also says `## Functional requirements`, `## Requirements (security)` or `Security requirements:`. These match
# its words, with no marks. A `# Title` may use the word too, so with one `#` only the plain heading counts.
REQ_TITLE = re.compile(r"requirements\b.*|.*\srequirements(?:\s*\([^()]*\))?")
REQ_LABEL = re.compile(r"(\*\*|__)(?:[^*_]*\s)?requirements[.:]?\1:?|(?:[\w-]+ ){1,2}requirements:", re.I)
NOT_REQ = re.compile(r"(?:.*\b)?(?:acceptance|out[- ]of[- ]scope|non[- ]?(?:goals?|requirements?)|not (?:required|needed|covered|in scope))\b.*"
                     r"|(?:no|not)\s.*|(?:open )?(?:notes?|examples?|questions?|background|context|references?)")
REQ_SECTION = re.compile(r"# requirements$|#{2,6} .*\brequirements")
LABEL = re.compile(r"[A-Za-z][^:]{0,60}:")  # `Out of scope:` on a line of its own, not indented
ENDS_ITEM = re.compile(r"[`~]{3}|>|[-_*]{3,}\s*$"  # a fence, quote or rule under a list item is not more of its text,
                       # nor is a line with nothing but block tags (and whole comments: see ends_item)
                       r"|(?:\s|</?(?:details|summary|div|p|table|hr)(?:[\s/][^<>]*)?>)+$", re.I)
OUT_MARK = re.compile(r"(?:^|[^\w\s]\s*)out of scope\b|out of scope\s*:")  # not words like `a path that is out of scope`
ITEM = re.compile(r"(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?(.*)")
SPEC_ENTRY, SCOPE_ENTRY, REQ_ENTRY = (
    re.compile(rf"(\s*)((?:[-*+]|\d+[.)])?)\s*[*_`]*({p}-\d+)\b[*_`]*[:.)]?\s*(.*)") for p in ("AC", "OOS", "REQ"))
REQ_END = re.compile(r"\(\s*ac-\d+(?:(?:\s*,|,? and)\s*ac-\d+)*\s*\)|\(?out of scope:\s*[^\s)].*")  # all that may follow a REQ
NARROWED = re.compile(r"\s*(?:[-*+]\s+)?[*_`]*NARROWED:[*_`]*\s*[*_`]*(AC-\d+)\b[*_`]*\W*(.*)")
VERDICT = re.compile(r"\b(AC-\d+)\b\W*(PASS|FAIL)\b")
SCOPE_VERDICT = re.compile(r"\b(OOS-\d+)\b\W*(RESPECTED|VIOLATED)\b")


def norm(text):
    return " ".join(re.sub(r"[*_`]", "", text).lower().split()).rstrip(".;:,")


def issue_body(issue_md):
    """The issue's own text from issue.md: the quoted `## Body`, not the comments."""
    body = issue_md.split("\n## Body\n", 1)[-1].split("\n## Comments\n", 1)[0]
    return [re.sub(r"^> ?", "", line) for line in body.splitlines()]


def ends_item(line):
    """Whether a line right under a list item is not more of its text. Whole comments do not count as words."""
    words, end = "", 0
    while line[0] == "<" and (start := line.find("<!--", end)) >= 0:
        close = line.find("-->", start + 4)
        comment = line[start + 4:close]
        if close < 0 or comment.startswith((">", "->")) or "--!>" in comment:  # these end a comment early: words follow
            return False
        words, end = words + line[end:start] + "<p>", close + 3  # a whole tag, so the text around it cannot join up
    return bool(ENDS_ITEM.match(words + line[end:]))


def issue_criteria(issue_md, heading=ISSUE_HEADING):
    """The issue's acceptance criteria, in order: criterion N is AC-N. With SCOPE_HEADING, item N is OOS-N;
    with REQ_HEADING, REQ-N (see `requirements`)."""
    if heading is REQ_HEADING:
        return requirements(issue_md)
    criteria, inside = [], False
    for line in issue_body(issue_md):
        bare = line.strip()
        if heading.fullmatch(bare):
            inside = True
            continue
        if not inside:
            continue
        if OTHER_HEADING.match(bare) or (criteria and LABEL.fullmatch(line)):
            break
        item = ITEM.fullmatch(line)
        if item:
            criteria.append(item.group(1))
        elif bare and criteria and line[0].isspace():  # it goes on over more lines
            criteria[-1] += " " + bare
    return [norm(c) for c in criteria if norm(c)]


def requirements(issue_md):
    """The issue's requirements, in order: item N is REQ-N. They are read from every requirements section, also under its
    deeper `#` headings and the bold or `label:` lines in it; a part that says acceptance, out of scope, not required,
    notes or the like is skipped. An unindented line right under an item is part of it, as in Markdown."""
    # ponytail: lists only, REQ IDs need list items: a table or prose is not read. Nor is a second bold group in a section
    # that itself starts with a bold or `label:` line: nothing shows where that section ends.
    items, inside, under, start, pad = [], False, False, 0, 0  # pad: the indent of the list being read
    level = skip = 0  # the `#` count of the section, and of the part of it that is skipped; 0: none
    lines = issue_body(issue_md)
    for line, unfenced in zip(lines, indent_fences("\n".join(lines)).split("\n")):
        if unfenced != line:  # in a code fence
            under = False
            continue
        whole, line = line, re.sub(rf"^ {{0,{pad}}}", "", line)
        bare = line.strip()
        # After an item, an indented `Acceptance:` or the like is the item's own words, not a heading.
        head = line.rstrip() if items else bare
        title = norm(head.strip("# "))
        other = bool(NOT_REQ.fullmatch(title))
        if hashes := re.match(r"#{1,6}(?=\s|requirements)|#{2,6}(?=[a-z].*\srequirements)", head, re.I):
            depth = len(hashes.group())
            level, skip = 0 if depth <= level else level, 0 if depth <= skip else skip
            if not level and not other and (title == "requirements" or (depth > 1 and REQ_TITLE.fullmatch(title))):
                level, skip = depth, 0
            elif level and other:
                skip = skip or depth
            inside, under, start = bool(level) and not skip, False, len(items)
            continue
        # Right under an item, Markdown reads a bold or `label:` line as more of its words.
        if not under and not other and (REQ_HEADING.fullmatch(head) or REQ_LABEL.fullmatch(head)):
            inside, level, start = True, level or 7, len(items)
            continue
        if not inside:
            continue
        begun = len(items) > start  # before a section's first item, a bold or `label:` line only leads in to the list
        if ISSUE_HEADING.fullmatch(head) or SCOPE_HEADING.fullmatch(head):  # another list, also right under an item
            inside = False
            continue
        if not under and (OTHER_HEADING.match(head) or LABEL.fullmatch(line)):
            inside = not other and (level < 7 or not begun)
            start = len(items)
            continue
        if not begun:
            pad = len(m.group()) if (m := re.match(r" {1,3}(?! )", whole)) else 0
            line = whole[pad:]
        item = ITEM.fullmatch(line)
        if item:
            items.append(item.group(1))
        elif bare and begun and (line[0].isspace() or (under and not ends_item(line))):  # it goes on over more lines
            items[-1] += " " + bare
        else:
            under = under and bool(re.match(r"<[^!]", line))  # an HTML block runs to the next blank line, a comment does not
            continue
        under = True
    return [norm(i) for i in items if norm(i)]


def section(text, heading):
    """The lines under `## <heading>...` up to the next `## `."""
    m = re.search(rf"^##\s+{heading}.*\n((?:(?!##\s).*\n?)*)", text, re.I | re.M)
    return m.group(1).splitlines() if m else []


def spec_entries(spec_md, heading="Acceptance", entry=SPEC_ENTRY, indented=False):
    """{AC-N: its text} from the spec's `## Acceptance criteria`, and any ID given twice. With `indented`, a line
    with no indent ends the entry before it if it is a list item, a heading or follows a blank line; else, as in
    Markdown, it goes on that entry, and so does an ID nested under it."""
    entries, twice, last, blank, depth = {}, [], None, False, 0
    for line in section(spec_md, heading):
        m = entry.fullmatch(line)
        indent = len(m.group(1).expandtabs(4)) if m else 0
        nested = indented and last and indent > depth + 1
        if m and (m.group(2) or not m.group(1)) and not nested:  # an indented line with no bullet goes on the entry before it
            last, depth = m.group(3), indent
            if last in entries:
                twice.append(last)
            entries[last] = m.group(4)
        elif indented and line[:1].strip() and (blank or ITEM.fullmatch(line) or re.match(r"#{1,6}\s", line)):
            last = None
        elif last:
            entries[last] += " " + line.strip()
        blank = not line.strip()
    return {k: norm(v) for k, v in entries.items()}, twice


def top_items(lines):
    """The list items at the top level: as in Markdown, indented less than the text of the top item before them. But
    three spaces are always a step under it: specs write that under `10. ` too, where Markdown asks for four."""
    text_at = 3
    for line in lines:
        bare = line.expandtabs(4).lstrip(" ")
        indent = len(line.expandtabs(4)) - len(bare)
        if indent < text_at and ITEM.fullmatch(bare):
            text_at = min(3, indent + re.match(r"\S+ *", bare).end())
            yield line


def hidden(spec_md):
    """Why spec_entries does not show every criterion the spec gives, or "" (RM-111: the property gate asks). An id
    that starts any line, such as a heading or a table row, must be an entry. Plain prose with no id is not seen."""
    entries, twice = spec_entries(spec_md)
    why = [f"{i} is given twice" for i in dict.fromkeys(twice)]
    if len(re.findall(r"^##\s+Acceptance", spec_md, re.I | re.M)) > 1:
        why.append("more than one Acceptance section")
    why += [f"a criterion has no AC id: {line.strip()[:80]}" for line in top_items(section(spec_md, "Acceptance"))
            if not SPEC_ENTRY.fullmatch(line) and not NARROWED.fullmatch(line)]
    led = re.findall(r"^[\W\d_]*(AC-\d+)\b", spec_md, re.M)
    why += [f"{i} is not a numbered criterion under Acceptance" for i in dict.fromkeys(led) if i not in entries]
    return "; ".join(why)


def marked_out(spec_md):
    """The AC ids whose own lines carry the mark spec-writer.md asks for: a sentence `Out of scope: <why>`. Not the
    bare words, and not an unindented line under the list, which spec_entries puts on the last criterion."""
    own = "\n".join(l for l in spec_md.splitlines() if l[:1].isspace() or l.startswith("## ") or SPEC_ENTRY.fullmatch(l))
    return {i for i, text in spec_entries(own)[0].items() if re.search(r"(?:^|[.:;!?)] )out of scope: ", text)}


def narrowed(spec_md):
    """{AC-N: why} from the spec's `NARROWED: AC-N: <why>` lines. A line with no reason does not count."""
    found = {}
    for line in spec_md.splitlines():
        m = NARROWED.fullmatch(line)
        if m and m.group(2).strip():
            found[m.group(1)] = m.group(2).strip()
    return found


def narrowings(issue_md, spec_md):
    """What a person must decide before the build: each issue criterion the spec says it narrows, or ""."""
    criteria, said = issue_criteria(issue_md), narrowed(spec_md)
    return " ".join(f"{i}: \"{criteria[int(i[3:]) - 1]}\" is narrowed: {why}." for i, why in said.items()
                    if 0 < int(i[3:]) <= len(criteria))


def problems(issue_md, spec_md, rescoped=False):
    """Why the spec breaks the contract, or "" when it keeps it. Only a rescoped job (intake's
    `RESCOPED: yes`) may mark an issue criterion `Out of scope`."""
    entries, twice = spec_entries(spec_md)
    if not entries:
        return "spec.md has no acceptance criteria with IDs: write each as `AC-<n>: ...` under `## Acceptance criteria`."
    why = [f"{i} is given twice." for i in dict.fromkeys(twice)]
    criteria, said = issue_criteria(issue_md), narrowed(spec_md)
    why += [f"NARROWED names {i}, which is not one of the issue's acceptance criteria." for i in said
            if not 0 < int(i[3:]) <= len(criteria)]
    for n, criterion in enumerate(criteria, 1):
        if f"AC-{n}" in said:  # an explicit narrowing: a person decides it (`narrowings`), not this check
            continue
        if criterion not in entries.get(f"AC-{n}", ""):
            why.append(f"AC-{n} must carry the issue's acceptance criterion {n} word for word: \"{criterion}\""
                       f" (or say why on a line `NARROWED: AC-{n}: <why>`, and a person decides).")
        elif not rescoped and "out of scope" in entries[f"AC-{n}"].replace(criterion, ""):
            why.append(f"AC-{n} is marked out of scope, but intake did not rescope the issue.")
    scope, twice = scope_entries(spec_md)
    why += [f"{i} is given twice." for i in dict.fromkeys(twice)]
    why += [f"OOS-{n} must carry the issue's out-of-scope item {n} word for word under `## Out of scope`: \"{item}\"."
            for n, item in enumerate(issue_criteria(issue_md, SCOPE_HEADING), 1) if item not in scope.get(f"OOS-{n}", "")]
    return " ".join(why + requirement_problems(issue_md, spec_md, rescoped))


def indent_fences(text):
    """`text` with the lines in each code fence indented, so that no heading in one counts. From an indented fence or
    an HTML line (not a whole comment) on, nothing changes: which later lines open or close a fence is no longer sure."""
    fence, lines, unsure = "", [], False
    for line in text.split("\n"):
        m = re.match(r"(`{3,})[^`]*$|(~{3,})", line)
        if fence and re.fullmatch(rf" {{0,3}}{fence}{fence[0]}*\s*", line):
            fence = ""
        elif fence:
            line = "    " + line
        elif re.match(r"\s+(?:`{3}|~{3})|\s*<(?!!-- [^<>]*-->\s*$)", line):
            unsure = True
        elif m and not unsure:
            fence = m.group(1) or m.group(2)
        lines.append(line)
    return "\n".join(lines)


def requirement_headings(spec_md):
    """Each heading that says requirements, at any level or as a `Requirements:` label. The spec's `# Title` may use the word."""
    heads, lines = [], spec_md.split("\n")
    for line, after in zip(lines, lines[1:] + [""]):
        rule = re.fullmatch(r" {0,3}(?:(=+)|-+)\s*", after)  # underlined: a heading too
        if rule and re.match(r" {0,3}[^\s#]", line) and not ITEM.fullmatch(line.strip()):
            line = ("# " if rule.group(1) else "## ") + line
        if re.match(r" {0,3}\S", line) and (REQ_HEADING.fullmatch(line.strip()) or REQ_SECTION.match(norm(line))):
            heads.append(norm(line))
    return heads


def requirement_problems(issue_md, spec_md, rescoped=False):
    """Why the spec does not carry the issue's requirements, one reason each: [] when it does or the issue lists none."""
    reqs = issue_criteria(issue_md, REQ_HEADING)
    if not reqs:
        return []
    acs, own = spec_entries(spec_md)[0], issue_criteria(issue_md)
    spec_md = indent_fences(re.sub(r"[\v\f\x1c-\x1e\x85\u2028\u2029]", " ", spec_md))  # `splitlines` ends a line at these
    entries, twice = spec_entries(spec_md, "Requirements", REQ_ENTRY, indented=True)
    # An ID may be given in any form (a table, a heading, `req-01`), so each may be named only once in the section.
    said, words = norm(" ".join(section(spec_md, "Requirements"))), " ".join(reqs)
    count = lambda n, text: len(re.findall(rf"\breq\W*0*{n}\b", text))
    twice += [f"REQ-{n}" for n in range(1, len(reqs) + 1) if count(n, said) > 1 + count(n, words)]
    why = [f"{i} is given twice." for i in dict.fromkeys(twice)]
    heads = requirement_headings(spec_md)
    if len(heads) > 1:  # `section` reads only the first
        why.append("`## Requirements` is given twice.")
    for n, req in enumerate(reqs, 1):
        text = entries.get(f"REQ-{n}", "")
        if not text.startswith(req):
            why.append(f"REQ-{n} must carry the issue's requirement {n} word for word under `## Requirements`: \"{req}\".")
            continue
        # ponytail: checks that the ACs named exist, not that they cover the requirement; the reviewers judge that.
        rest = text[len(req):].lstrip(" .;:,")  # an AC ID in the issue's own words is not the mapping
        named = [i.upper() for i in dict.fromkeys(re.findall(r"\bac-\d+\b", rest))]
        unknown = [i for i in named if i not in acs]
        if unknown:
            why.append(f"REQ-{n} names {', '.join(unknown)}, which is not under the spec's `## Acceptance criteria`.")
        hollow = [i for i in named if int(i[3:]) > len(own) and i in acs  # `problems` checks the issue's own ACs
                  and (re.match(r"\W*(check:|$)", acs[i]) or (OUT_MARK.search(acs[i]) and not rescoped))]
        if hollow:
            why.append(f"REQ-{n} names {', '.join(hollow)}, which has no words or is marked out of scope.")
        if "out of scope" in rest and not rescoped:
            why.append(f"REQ-{n} is marked out of scope, but intake did not rescope the issue.")
        elif not named and not re.search(r"out of scope:\s*\S", rest):
            why.append(f"REQ-{n} names no acceptance criterion: end it with the AC IDs that cover it, like `(AC-1, AC-3)`.")
        elif not REQ_END.fullmatch(rest):
            why.append(f"REQ-{n} adds words to the issue's requirement {n}: after \"{req}\" write only the AC IDs that"
                       " cover it, like `(AC-1, AC-3)`.")
    if len(heads) < 2 and heads != ["## requirements"]:
        why.append("Write the heading as `## Requirements`, with no words added.")
    first = next((line for line in section(spec_md, "Requirements") if line.strip()), "")
    if first and not REQ_ENTRY.match(first):
        why.append("Write nothing between `## Requirements` and its first `REQ-N` entry.")
    return why


def scope_entries(spec_md):
    """{OOS-N: its text} from the spec's `## Out of scope`, and any ID given twice."""
    return spec_entries(spec_md, "Out of scope", SCOPE_ENTRY)


def scope_verdicts(review_md):
    """{OOS-N: RESPECTED or VIOLATED} from a review's `## Scope` section. A VIOLATED anywhere stands."""
    found = {}
    for m in SCOPE_VERDICT.finditer("\n".join(section(review_md, "Scope"))):
        if found.get(m.group(1)) != "VIOLATED":
            found[m.group(1)] = m.group(2)
    return found


def proofs(review_md):
    """{AC-N: (PASS or FAIL, the proof the line cites after it)} from a review's `## Acceptance` section."""
    found = {}
    for line in section(review_md, "Acceptance"):
        ms = list(VERDICT.finditer(line))  # every verdict on the line: `AC-1: PASS a; AC-1: FAIL b` is a FAIL
        for m, nxt in zip(ms, ms[1:] + [None]):
            if found.get(m.group(1), ("",))[0] != "FAIL":  # an ID given twice: a FAIL anywhere stands
                found[m.group(1)] = (m.group(2), line[m.end():nxt.start() if nxt else None].strip(" :-;,"))
    return found


def verdicts(review_md):
    """{AC-N: PASS or FAIL} from a review's `## Acceptance` section."""
    return {i: v for i, (v, _) in proofs(review_md).items()}


def trace(spec_md, reviews):
    """RM-011: {AC-N: its criterion and, for each review (name: text) that judged it, the verdict and proof cited}.
    Every AC ID in the spec is listed, so one no review judged shows an empty `reviews`."""
    judged = {r: proofs(md) for r, md in reviews.items()}
    return {i: {"criterion": text, "reviews": {r: {"verdict": p[i][0], "proof": p[i][1]} for r, p in judged.items() if i in p}}
            for i, text in spec_entries(spec_md)[0].items()}


def verdict_problems(spec_md, review_md):
    """Why the code review cannot pass the spec's acceptance criteria, or "" when every AC ID has a PASS.
    Fails closed: a spec with no AC IDs, or a text that is not a string, has a problem."""
    if not isinstance(spec_md, str) or not isinstance(review_md, str):
        return "spec.md or review-code.md could not be read."
    ids = spec_entries(spec_md)[0]
    if not ids:
        return "spec.md has no AC IDs to check the code review against."
    found = verdicts(review_md)
    failed = [i for i in ids if found.get(i) == "FAIL"]
    missing = [i for i in ids if i not in found]
    why = ([f"review-code.md gives FAIL for {', '.join(failed)}."] if failed else []) +           ([f"review-code.md gives no PASS or FAIL for {', '.join(missing)} under `## Acceptance`."] if missing else [])
    oos, seen = scope_entries(spec_md)[0], scope_verdicts(review_md)
    violated, unsaid = [i for i in oos if seen.get(i) == "VIOLATED"], [i for i in oos if i not in seen]
    why += ([f"review-code.md gives VIOLATED for {', '.join(violated)}."] if violated else []) + \
           ([f"review-code.md gives no RESPECTED or VIOLATED for {', '.join(unsaid)} under `## Scope`."] if unsaid else [])
    return " ".join(why)


def evidence_entry(spec_md, review_md):
    """RM-091: the evidence bundle's record of the code review's verdict on each of the spec's AC IDs (None for an
    ID with no verdict) and verdict_problems' reasons, "" when every ID has a PASS. Unreadable texts are None."""
    ids = spec_entries(spec_md)[0] if isinstance(spec_md, str) else {}
    found = verdicts(review_md) if isinstance(review_md, str) else {}
    return {"kind": "acceptance", "verdicts": {i: found.get(i) for i in ids},
            "problems": verdict_problems(spec_md, review_md)}
