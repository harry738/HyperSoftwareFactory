"""Stable requirement IDs (RM-010, slice 4): the items under the issue's `Requirements` heading get IDs REQ-1, REQ-2,
... by order, and the spec must carry each as `REQ-N: <the issue's words> (AC-1, AC-3)` under `## Requirements`,
naming at least one AC ID it has. No heading in the issue: nothing changes.

Run from anywhere: python factory/test_requirement_ids.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "bin"))
import acceptance

HEAD = "# Issue #1: x\n\n## Body\n\n"
AC = "> ## Acceptance\n> - feature.txt exists\n> - it says hello\n"
ISSUE = HEAD + "> ## Requirements\n> - Users can `log in`.\n> - Sessions end after an hour\n>\n" + AC
ACS = "## Acceptance criteria\n1. AC-1: feature.txt exists. Check: ls\n2. AC-2: it says hello. Check: cat\n"
REQ1, REQ2 = "1. REQ-1: Users can log in (AC-1, AC-2)\n", "2. REQ-2: Sessions end after an hour (AC-2)\n"


def spec(*lines):
    return "## Requirements\n" + "".join(lines) + "\n" + ACS


def problems(*lines, rescoped=False):
    return acceptance.problems(ISSUE, spec(*lines), rescoped)


def test_requirements_get_ids_by_order():
    reqs = lambda issue: acceptance.issue_criteria(issue, acceptance.REQ_HEADING)
    for heading in ("## Requirements", "**Requirements**", "Requirements:"):
        issue = HEAD + f"> {heading}\n> - one\n>   goes on\n> 2. two\n>\n"
        for after in ("> ## Notes\n", "> **Notes**\n", "> Notes:\n"):
            assert reqs(issue + after + "> - not one\n") == ["one goes on", "two"], (heading, after)
        # Neither list takes the other's items, whichever comes first.
        scope = "> Out of scope:\n> - a page\n"
        for whole in (issue + AC + scope, HEAD + AC + scope + issue.removeprefix(HEAD)):
            assert reqs(whole) == ["one goes on", "two"], whole
            assert acceptance.issue_criteria(whole) == ["feature.txt exists", "it says hello"], whole
            assert acceptance.issue_criteria(whole, acceptance.SCOPE_HEADING) == ["a page"], whole
    assert reqs(HEAD + "> The Requirements: see below\n> - one\n") == []


def test_empty_requirements_label_before_acceptance_takes_no_items():
    for after in ("Acceptance:", "Acceptance criteria:", "Out of scope:"):
        issue = HEAD + f"> Requirements:\n>\n> {after}\n> - one\n"
        assert acceptance.issue_criteria(issue, acceptance.REQ_HEADING) == [], after
    issue = HEAD + "> Requirements:\n> The system must:\n> - one\n"
    assert acceptance.issue_criteria(issue, acceptance.REQ_HEADING) == ["one"], "a lead-in label does not hide the list"


def test_dropped_or_reworded_requirement_is_refused():
    assert problems(REQ1, REQ2) == "", problems(REQ1, REQ2)
    dropped = problems(REQ1)
    assert dropped.startswith("REQ-2 must carry the issue's requirement 2 word for word"), dropped
    assert '"sessions end after an hour"' in dropped and "REQ-1" not in dropped, dropped
    assert "names no" not in dropped, "one reason per requirement"
    reworded = problems(REQ1.replace("Users", "Admins"), REQ2)
    assert reworded.startswith("REQ-1 must carry") and '"users can log in"' in reworded, reworded
    # The words with no ID, and the entries under another heading: not carried.
    assert "REQ-1 must carry" in problems("1. Users can log in (AC-1)\n", REQ2)
    assert "REQ-1 must carry" in acceptance.problems(ISSUE, ACS + REQ1 + REQ2)


def test_requirement_needs_a_real_ac_id():
    none = problems(REQ1, "2. REQ-2: Sessions end after an hour\n")
    assert none.startswith("REQ-2 names no acceptance criterion") and "REQ-1" not in none, none
    unknown = problems(REQ1, "2. REQ-2: Sessions end after an hour (AC-9)\n")
    assert unknown == "REQ-2 names AC-9, which is not under the spec's `## Acceptance criteria`.", unknown
    mixed = problems(REQ1, "2. REQ-2: Sessions end after an hour (AC-1, AC-9)\n")
    assert mixed == unknown, mixed
    # Markdown marks and an indented line do not hide the mapping.
    assert problems(REQ1, "- **REQ-2**: Sessions end after an hour\n  (`AC-1`)\n") == ""


def test_ac_id_inside_the_quoted_words_or_a_later_plain_bullet_does_not_count():
    issue = HEAD + "> ## Requirements\n> - keep AC-1 true\n>\n" + AC
    said = acceptance.problems(issue, spec("1. REQ-1: keep AC-1 true\n"))
    assert said.startswith("REQ-1 names no acceptance criterion"), said
    assert acceptance.problems(issue, spec("1. REQ-1: keep AC-1 true (AC-1)\n")) == ""
    for later in ("- also see AC-1\n", "3. also see AC-1\n", "\nAll of it is in AC-1.\n", "### Notes on AC-1\n"):
        said = problems(REQ1, "2. REQ-2: Sessions end after an hour\n", later)
        assert said.startswith("REQ-2 names no acceptance criterion"), (later, said)


def test_words_added_to_a_requirement_are_refused():
    for added in ("Users can log in only if they are admins (AC-1)", "Users can log into the admin page (AC-1)",
                  "Users can log in (AC-1) only if they are admins", "Users can log in (AC-1, for admins only)",
                  "Users can log in (admins only) (AC-1)", "Users can log in, AC-1",
                  # Markdown shows an unindented next line as part of the same item.
                  "Users can log in (AC-1)\nonly if they are admins", "Users can log in (AC-1)\n**only admins**",
                  "Users can log in (AC-1)\n\n   only if they are admins", "Users can log in (AC-1)\n  - REQ-3: only admins (AC-1)"):
        said = problems(f"1. REQ-1: {added}\n", REQ2)
        assert said.startswith("REQ-1 adds words to the issue's requirement 1"), (added, said)
    before = problems("1. REQ-1: Only admins, not all users can log in (AC-1)\n", REQ2)
    assert before.startswith("REQ-1 must carry"), before
    for mark in ("only for admins. Out of scope: the rest", "(AC-1) Out of scope: the rest"):
        said = problems(f"1. REQ-1: Users can log in {mark}\n", REQ2, rescoped=True)
        assert said.startswith("REQ-1 adds words"), (mark, said)
    for kept in ("Users can log in\n(AC-1)", "Users can log in (AC-1)\n\nA note.", "Users can log in (AC-1)\n### Notes\nA note.",
                 "Users can log in (AC-1)\n- a note", "Users can log in. (AC-1)", "Users can `log in` (`AC-1`, AC-2).", "Users can log in: (AC-1 and AC-2)"):
        assert problems(f"1. REQ-1: {kept}\n", REQ2) == "", kept
    assert problems("1. REQ-1: Users can log in (out of scope: later)\n", REQ2, rescoped=True) == ""


def test_requirement_words_do_not_eat_the_mapping_or_the_mark():
    for words in ("1", "AC-1", "scope"):
        issue = HEAD + f"> ## Requirements\n> - {words}\n>\n" + AC
        assert acceptance.problems(issue, spec(f"1. REQ-1: {words} (AC-1)\n")) == "", words
        marked = spec(f"1. REQ-1: {words}. Out of scope: later\n")
        assert acceptance.problems(issue, marked) == "REQ-1 is marked out of scope, but intake did not rescope the issue.", words
        assert acceptance.problems(issue, marked, rescoped=True) == "", words


def test_indented_heading_words_go_on_the_requirement():
    for inner in ("acceptance:", "Out of scope:", "**Notes**", "requirements:"):
        issue = HEAD + f"> ## Requirements\n> - one\n>   {inner}\n>   more\n> - two\n>\n" + AC
        got = acceptance.issue_criteria(issue, acceptance.REQ_HEADING)
        assert got == [f"one {inner.strip('*').lower()} more", "two"], (inner, got)
    # Unindented, each still ends the list, also with a space after it; other words need a blank line first.
    for end in ("Acceptance:", "Out of scope: ", "\n> **Notes** ", "\n> Notes:", "## Notes"):
        issue = HEAD + f"> Requirements:\n> - one\n> {end}\n> - not one\n"
        assert acceptance.issue_criteria(issue, acceptance.REQ_HEADING) == ["one"], end


def test_unindented_line_right_under_an_issue_item_is_part_of_the_requirement():
    issue = HEAD + "> ## Requirements\n> - Users can log in\n> with a passkey\n> only\n>\n> A note.\n" + AC
    assert acceptance.issue_criteria(issue, acceptance.REQ_HEADING) == ["users can log in with a passkey only"]
    assert acceptance.problems(issue, spec("1. REQ-1: Users can log in with a passkey only (AC-1)\n")) == ""
    assert acceptance.problems(issue, spec(REQ1)).startswith("REQ-1 must carry"), "a dropped line narrows it"
    for end in ("---", "```\n> code\n> ```", "> quoted"):  # Markdown ends the item at these
        issue = HEAD + f"> ## Requirements\n> - one\n> {end}\n> - two\n>\n" + AC
        assert acceptance.issue_criteria(issue, acceptance.REQ_HEADING) == ["one", "two"], end


def test_second_requirements_section_is_refused():
    again = "\n## Requirements\n1. REQ-1: Only admins can log in (AC-1)\n"
    assert problems(REQ1, REQ2, again) == "`## Requirements` is given twice."


def test_id_nested_under_a_requirement_is_added_words():
    for nested in ("   - REQ-3: only for admins (AC-1)\n", "\t- REQ-3: only for admins (AC-1)\n"):
        said = problems(REQ1, nested, REQ2)
        assert said.startswith("REQ-1 adds words") and "REQ-2" not in said, (nested, said)
    # An evenly indented list, or one off by a space, is still a list of entries.
    assert problems("  " + REQ1, "  " + REQ2) == "" and problems(REQ1, " " + REQ2) == ""


def test_indents_around_the_lists():
    reqs = lambda text: acceptance.issue_criteria(HEAD + text, acceptance.REQ_HEADING)
    assert reqs(">  ## Requirements\n>   for all:\n> - one\n>\n>   more\n") == ["one more"]
    # The acceptance list is read as before: an indented heading starts or ends it, a nested ID is its own entry.
    issue = HEAD + ">   ## Acceptance\n> - one\n>   **Notes**\n> - two\n"
    assert acceptance.issue_criteria(issue) == ["one"]
    assert acceptance.spec_entries("## Acceptance criteria\n1. AC-1: one\n   - AC-2: two\n")[0] == {"AC-1": "one", "AC-2": "two"}
    assert acceptance.spec_entries("## Acceptance criteria\nAC-1: one\n  AC-2 too\n- more\n")[0] == {"AC-1": "one ac-2 too - more"}
    assert problems("REQ-1: Users can log in (AC-1)\n", "\nREQ-2: Sessions end after an hour\n  (AC-2)\n") == "", "no bullets"


def test_duplicate_req_id_is_refused():
    assert problems(REQ1, REQ2, REQ1) == "REQ-1 is given twice."


def test_out_of_scope_requirement_needs_a_rescope():
    marked = "2. REQ-2: Sessions end after an hour. Out of scope: intake left it out\n"
    assert problems(REQ1, marked) == "REQ-2 is marked out of scope, but intake did not rescope the issue."
    assert problems(REQ1, marked, rescoped=True) == ""
    assert "marked out of scope" in problems(REQ1, REQ2.rstrip() + " Out of scope: later\n"), "an AC ID does not excuse the mark"
    assert problems(REQ1, "2. REQ-2: Sessions end after an hour. Out of scope\n", rescoped=True).startswith("REQ-2 names no"), \
        "the mark needs a reason"
    assert "REQ-2 must carry" in problems(REQ1, rescoped=True), "a rescope does not let a requirement go missing"


def test_ac_with_no_words_or_out_of_scope_does_not_cover_a_requirement():
    covered = lambda text, **kw: acceptance.problems(ISSUE, spec("1. REQ-1: Users can log in (AC-3)\n", REQ2) + text, **kw)
    assert covered("3. AC-3: The log-in page answers. Check: curl\n") == ""
    for text in ("3. AC-3: Out of scope: later\n", "3. AC-3: Log in works. Out of scope: later\n", "3. AC-3:\n", "3. AC-3: Check: ls\n"):
        said = covered(text)
        assert said == "REQ-1 names AC-3, which has no words or is marked out of scope.", (text, said)
    assert covered("3. AC-3: Out of scope: later\n", rescoped=True) == ""
    assert "no words" in covered("3. AC-3:\n", rescoped=True), "a rescope does not excuse an empty AC"
    # The issue's own words may say it, and an explicit narrowing is a person's to decide.
    issue = ISSUE.replace("it says hello", "Out of scope: is a heading")
    assert acceptance.problems(issue, spec(REQ1, REQ2).replace("it says hello", "Out of scope: is a heading")) == ""


def test_requirement_id_repeated_in_any_form_is_refused():
    only = "Only admins can log in"
    for again in (f"3. REQ-3: Own thing (AC-1)\n   - REQ-1: {only} (AC-1)\n", f"- [ ] REQ-1: {only} (AC-1)\n", f"3. req-1: {only}\n",
                  f"### REQ-1: {only}\n", f"\n| REQ-1 | {only} | AC-1 |\n", f"3. [REQ-1] {only}\n", f"3. <b>REQ-1</b>: {only}\n",
                  f"3. REQ-01: {only}\n", f"3. REQ-**1**: {only}\n", f"3. REQ\u20111: {only}\n"):
        assert problems(REQ1, REQ2, again) == "REQ-1 is given twice.", again
    assert problems(REQ1, REQ2, "3. REQ-3: Own thing (AC-1)\n", "4. REQ-10: Own too, as REQ-3 (AC-1)\n") == ""
    # An ID in the issue's own words is not a repeat; one more than that is.
    issue = ISSUE.replace("an hour", "an hour, as REQ-1")
    said = lambda *more: acceptance.problems(issue, spec(REQ1, REQ2.replace("an hour", "an hour, as REQ-1"), *more))
    assert said() == "", said()
    assert said(f"\nAgain, REQ-1: {only}\n") == "REQ-1 is given twice."


def test_second_requirements_heading_in_any_form_is_refused():
    again = "1. REQ-1: Only admins can log in (AC-1)\n"
    for heading in (" ## Requirements", "   ## Requirements", "### Requirements", "# Requirements", "# **Requirements**", "## **Requirements**",
                    "Requirements\n---", "Requirements\n  ===", "Functional requirements\n---", "## Functional requirements", "**Requirements**", "Requirements:"):
        for text in (spec(REQ1, REQ2) + f"\n{heading}\n{again}", f"{heading}\n{again}\n" + spec(REQ1, REQ2)):
            assert acceptance.problems(ISSUE, text) == "`## Requirements` is given twice.", text
    for other in ("# Export the requirements\n", "Export the requirements\n===\n", "- the requirements\n---\n", "    ## Requirements\n",
                  "Meets the requirements\n\n---\n", "# Meets the requirements\n---\n", "## Notes\n---\n"):
        assert acceptance.problems(ISSUE, other + spec(REQ1, REQ2)) == "", other


def test_requirements_heading_with_words_added_is_refused():
    for heading in ("## Requirements (admins only)", "## Requirements for admins", "## Requirements_admins only_"):
        said = acceptance.problems(ISSUE, spec(REQ1, REQ2).replace("## Requirements", heading))
        assert said == "Write the heading as `## Requirements`, with no words added.", (heading, said)
    for heading in ("## requirements:", "##  Requirements "):
        assert acceptance.problems(ISSUE, spec(REQ1, REQ2).replace("## Requirements", heading)) == "", heading


def test_requirements_heading_in_a_code_fence_is_not_a_section():
    narrow = "## Requirements\n1. REQ-1: Only admins can log in (AC-1)\n"
    for fence in (f"```\n{narrow}```\n", f"~~~md `x`\n{narrow}```\n~~~~ \n", f"````\n```\n{narrow}  ````\n"):
        assert acceptance.problems(ISSUE, spec(REQ1, REQ2) + "\n" + fence) == "", fence
        assert acceptance.problems(ISSUE, fence + spec(REQ1, REQ2)) == "", fence
        # The section after the fence is real, and a fence does not carry the requirements.
        assert "twice" in acceptance.problems(ISSUE, spec(REQ1, REQ2) + "\n" + fence + narrow), fence
        assert "REQ-1 must carry" in acceptance.problems(ISSUE, fence.replace(narrow, spec(REQ1, REQ2)) + ACS), fence
    # Not a fence: a code span on one line, one in a comment, or the closing line of an indented one.
    for line in ("```a``` b", "   ```", "   ```\n   x\n````", "~~~\n~~~\n  ~~~\nx\n~~~", "<!--\n```\n-->"):
        assert "twice" in acceptance.problems(ISSUE, spec(REQ1, REQ2) + f"\n- x\n{line}\n{narrow}"), line


def test_words_before_the_first_requirement_are_refused():
    for first in ("These hold only for admins:\n", "\n### For admins\n", "- For admins:\n"):
        said = problems(first, REQ1, REQ2)
        assert said == "Write nothing between `## Requirements` and its first `REQ-N` entry.", (first, said)
    assert problems("\n", REQ1, REQ2) == "" and "nothing between" not in problems()


def test_html_block_right_under_an_issue_item_ends_it():
    for tag in ("<!-- keep short -->", "</details>", "<details>", "<div align=x>", "<hr/>"):
        issue = ISSUE.replace("`log in`.\n", f"`log in`.\n> {tag}\n")
        assert acceptance.problems(issue, spec(REQ1, REQ2)) == "", tag
    for words in ("<b>only</b> admins", "<detailed> log", "<5 times"):  # Markdown keeps these in the item
        issue = ISSUE.replace("`log in`.\n", f"`log in`\n> {words}\n")
        assert acceptance.problems(issue, spec(REQ1, REQ2)).startswith("REQ-1 must carry"), words


def test_words_in_an_html_block_under_an_issue_item_are_kept():
    for block in ("<div>only with a passkey</div>", "<p>only with a passkey</p>", "<!-- x --> only with a passkey",
                  "<!-- x --> only with a passkey <!-- y -->", "<!--> only with a passkey -->", "<div>\n> only with a passkey\n> </div>",
                  "<details><summary>only with a passkey</summary>", "<div><img alt='only with a passkey'></div>",
                  "<!-- x --!> only with a passkey -->", "<!-- only with a passkey", "<p<!-- only with a passkey -->>",
                  "***<!-- only with a passkey -->"):
        issue = ISSUE.replace("`log in`.\n", f"`log in`\n> {block}\n")
        said = acceptance.problems(issue, spec(REQ1, REQ2))
        assert said.startswith("REQ-1 must carry") and "only with a passkey" in said and "REQ-2" not in said, (block, said)
        words = acceptance.issue_criteria(issue, acceptance.REQ_HEADING)[0]
        assert acceptance.problems(issue, spec(f"1. REQ-1: {words} (AC-1)\n", REQ2)) == "", "the spec can carry them"
    for tags in ("<!-- a --><!-- b -->", "<!---->", "<div><p>", "</div> <!-- end -->", "<div>\n> </div>"):
        issue = ISSUE.replace("`log in`.\n", f"`log in`.\n> {tags}\n")
        assert acceptance.problems(issue, spec(REQ1, REQ2)) == "", tags


def test_bold_or_label_line_right_under_an_issue_item_does_not_end_the_list():
    for line in ("**only with a passkey**", "**Must** use a **passkey**", "with these factors:"):
        issue = HEAD + f"> ## Requirements\n> - users can log in\n> {line}\n> - second requirement\n>\n" + AC
        words = f"users can log in {line}"
        got = acceptance.issue_criteria(issue, acceptance.REQ_HEADING)
        assert got == [acceptance.norm(words), "second requirement"], (line, got)
        said = acceptance.problems(issue, spec("1. REQ-1: users can log in (AC-1)\n"))
        assert "REQ-1 must carry" in said and "REQ-2 must carry" in said, (line, said)
        assert acceptance.problems(issue, spec(f"1. REQ-1: {words} (AC-1)\n", "2. REQ-2: second requirement (AC-2)\n")) == "", line
        # The other lists are read as before: the line ends them.
        for heading, regex in (("Acceptance", acceptance.ISSUE_HEADING), ("Out of scope", acceptance.SCOPE_HEADING)):
            assert acceptance.issue_criteria(HEAD + f"> ## {heading}\n> - one\n> {line}\n> - two\n", regex) == ["one"], line


def test_ac_that_only_mentions_out_of_scope_covers_a_requirement():
    covered = lambda text: acceptance.problems(ISSUE, spec("1. REQ-1: Users can log in (AC-3)\n", REQ2) + f"3. AC-3: {text}\n")
    for text in ("a path that is out of scope gets a 403", "a 403 for a path that is out of scope. Check: curl"):
        assert covered(text) == "", text
    for text in ("Out of scope: later", "Log in works. Out of scope: later", "Log in works out of scope: later", "Out of scope",
                 "Log in works - **out of scope**: later", "Log in works (out of scope for now)", "Log in works.\n   Out of scope, later"):
        assert covered(text) == "REQ-1 names AC-3, which has no words or is marked out of scope.", text


def test_words_after_an_unusual_line_separator_are_added_words():
    for mark in "\v\f\x1c\x1d\x1e\x85\u2028\u2029":  # str.splitlines ends a line at each; Markdown does not
        said = problems(f"1. REQ-1: Users can log in (AC-1){mark}{mark}only if they are admins\n", REQ2)
        assert said.startswith("REQ-1 adds words"), (mark, said)


def test_requirements_under_sub_headings_and_in_later_sections_are_read():
    reqs = lambda text: acceptance.issue_criteria(HEAD + text, acceptance.REQ_HEADING)
    sub = "> ## Requirements\n> ### Login\n> - one\n>\n> ### Limits\n> The system must:\n> - two\n>\n> ## Notes\n> - no\n>\n"
    assert reqs(sub + AC) == ["one", "two"]
    assert reqs("> ## Requirements\n> **Login**\n> - one\n>\n" + AC) == ["one"], "a bold line before the first item"
    for first, second in (("## Functional requirements", "## Non-functional requirements"), ("### 1. Requirements", "### Requirements (security)"),
                          ("**Functional requirements**", "**Security requirements:**"), ("Functional requirements:", "Security requirements:")):
        issue = f"> {first}\n> - one\n>\n> ## Notes\n> - no\n>\n> {second}\n> - two\n>\n" + AC
        assert reqs(issue) == ["one", "two"], (first, reqs(issue))
        said = acceptance.problems(HEAD + issue, spec("1. REQ-1: one (AC-1)\n"))
        assert said.startswith("REQ-2 must carry the issue's requirement 2"), (first, said)
    # Not read: a heading that says they are not required or only talks about them, and one in a code fence.
    for other in ("## Non-requirements", "## Requirements not covered", "## Out of scope requirements", "## No new requirements",
                  "# Export the requirements", "## How requirements are read", "It must meet all of these requirements:"):
        assert reqs(f"> {other}\n> - no\n>\n" + AC) == [], other
    for skipped in ("### Acceptance", "### Out of scope", "### Non-goals"):
        text = f"> ## Requirements\n> - one\n>\n> {skipped}\n> - no\n>\n> ### More\n> - two\n"
        assert reqs(text) == ["one", "two"], (skipped, reqs(text))
    assert reqs("> ```\n> ## Requirements\n> - no\n> ```\n>\n> ## Requirements\n> - one\n") == ["one"]
    # Right under an item, a line that ends in the word is still more of the item; a `#` line is a heading.
    assert reqs("> ## Requirements\n> - one\n> with security requirements:\n> - two\n") == ["one with security requirements", "two"]
    assert reqs("> ## Requirements\n> - one\n> ### Security requirements\n> - two\n> ### Limits\n> - three\n") == ["one", "two", "three"]


def test_what_a_requirements_section_reads_and_skips():
    reqs = lambda text: acceptance.issue_criteria(HEAD + "".join(f"> {l}\n" for l in text.split("\n")), acceptance.REQ_HEADING)
    # A sub-section of another kind is skipped with everything below it, up to the next heading at its level.
    for skipped in ("Acceptance", "Acceptance tests", "Acceptance Criteria (MVP)", "Out-of-scope", "**Out of scope**", "Not required", "Non-goals", "Notes"):
        got = reqs(f"## Requirements\n- a\n\n### {skipped}\n- no\n\n#### UI\n- no\n\n### More\n- b")
        assert got == ["a", "b"], (skipped, got)
    # Words such as `no` in a real requirements heading do not hide it, nor do marks, closing `#`s or a missing space.
    for heading in ("## Security requirements (no downtime)", "## Requirements (must not regress)", "## No-downtime requirements",
                    "## **Requirements**", "## Functional requirements ##", "##Functional requirements", "## __Functional__ requirements:"):
        assert reqs(f"{heading}\n- a\n\n## Notes\n- no") == ["a"], heading
    # Under a `#` heading, a bold or `label:` line is a group title, unless it names another kind of list.
    for title in ("**For admins**", "For admins:"):
        assert reqs(f"## Requirements\n- a\n\n{title}\n- b\n\n**Notes**\n- no") == ["a", "b"], title
    for title in ("**Out of scope**", "Acceptance tests:", "Notes:"):
        assert reqs(f"## Requirements\n- a\n\n{title}\n- no") == ["a"], title
    # A code fence gives no items and hides none, also after a one-line comment; an indented list is a list.
    assert reqs("<!-- t -->\n## Requirements\n```yaml\n# c\n- name: x\n```\n- a\n\n```\n# c\n```\n- b") == ["a", "b"]
    assert reqs("## Requirements\n  - a\n") == ["a"]


def test_a_list_indented_as_a_whole_keeps_its_items_apart():
    def read(*lines):
        return acceptance.requirements("## Requirements\n\n" + "\n".join(lines) + "\n")
    for pad in (" ", "  ", "   "):
        assert read(f"{pad}- First", f"{pad}- Second", "", f"{pad}- Third") == ["first", "second", "third"], pad
        assert read(f"{pad}1. First", f"{pad}2. Second") == ["first", "second"], pad
        # deeper lines still belong to the item above them
        assert read(f"{pad}- First", f"{pad}  - nested", f"{pad}  more", f"{pad}- Second") == [
            "first - nested more", "second"], pad
        # a part at the list's own indent ends it, as it does in a list with no indent
        assert read(f"{pad}- First", "", f"{pad}Out of scope:", f"{pad}- Never") == ["first"], pad
    # each section's list has its own indent
    assert read("  - First", "  - Second", "", "### More", "- Third", "  - nested", "- Fourth") == [
        "first", "second", "third - nested", "fourth"]


def test_no_requirements_heading_changes_nothing():
    for plain in (HEAD + AC, HEAD + "> ## Requirements\n> As we discussed.\n>\n" + AC):
        assert acceptance.issue_criteria(plain, acceptance.REQ_HEADING) == []
        for text in (ACS, spec("1. A free-text requirement\n"), spec("- REQ-1: its own\n- REQ-1: twice (AC-9)\n")):
            assert acceptance.problems(plain, text) == "", text


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name, flush=True)
    print("all passed")
