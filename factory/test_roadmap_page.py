"""Checks ROADMAP.html, the page `factory roadmap <project> sync` writes beside ROADMAP.md: one self-contained
file with no URL, text from roadmap.json and GitHub escaped, the same bytes for the same inputs, and
`view --html` printing it byte for byte while reading nothing else.

Run from anywhere: python factory/test_roadmap_page.py
Needs Python only. `gh` is a stand-in; no GitHub access and no model calls.
"""

import hashlib
import html
import json
import os
import re
import tempfile
import time
from pathlib import Path

from test_roadmap_sync import GREEN, Home, issue, item, pr, roadmap, snapshot
from test_roadmap_view import it, run_bytes, staged

WINDOWS = os.name == "nt"
HOSTILE = '</script><script>alert(1)</script> <!-- <img src=x onerror=alert(1)> " onmouseover="x &amp; \u0000 ‮'


def page(h):
    return (h.conf / "ROADMAP.html").read_bytes()


def synced(doc, issues=(), prs=()):
    h = Home(doc, issues=issues, prs=prs)
    h.sync()
    return h, page(h).decode("utf-8")


def section(text, id):
    m = re.search(f'<section id="{id}".*?</section>', text, re.S)
    assert m, (id, text)
    return m.group()


def block(text, tag):
    [inner] = re.findall(f"<{tag}>(.*?)</{tag}>", text, re.S)
    return inner


def busy():
    return staged(it("R1.1", stage="R1", closed={"as": "done"}), it("R1.2", stage="R2"), it("R1.3", stage="R3"),
                  it("R1.4", never_queue=True), it("R1.5", stage="R2", never_queue=True))


BUSY_GH = {"issues": [issue(12, "Thing (R1.2)"), issue(13, "Other (R1.5)"), issue(14, "Done (R1.1)", "CLOSED")],
           "prs": [pr(30, closes=[12]), pr(31, "MERGED", closes=[14], checks=GREEN)]}


# AC-1
def test_sync_writes_the_page_and_view_html_prints_its_bytes():
    h = Home(roadmap(item("R1.1")), issues=[issue(12, "Thing (R1.1)")])
    h.sync()
    path = h.root / "projects" / "project-alpha" / "ROADMAP.html"
    assert path.is_file()
    res = run_bytes(h, "view", "--html")
    assert res.returncode == 0 and res.stdout == path.read_bytes(), (res.returncode, res.stderr)


# AC-2
def test_view_html_runs_no_gh_no_git_and_writes_nothing():
    h = Home(roadmap(item("R1.1")), issues=[issue(12, "Thing (R1.1)")])
    h.sync()
    stand = Path(tempfile.mkdtemp())
    markers = stand / "markers"
    markers.mkdir()
    for name in ("gh", "git"):
        if WINDOWS:
            (stand / f"{name}.cmd").write_text(f'@echo off\r\necho x> "{markers / name}"\r\nexit /b 3\r\n')
        else:
            (stand / name).write_text(f'#!/bin/sh\necho x > "{markers / name}"\nexit 3\n')
            (stand / name).chmod(0o755)
    # run_bytes points FACTORY_GH at the gh stand-in beside the home: make that one leave a marker too
    real_gh = (h.stand / "fake_gh.py").read_text()
    (h.stand / "fake_gh.py").write_text(f"open({str(markers / 'factory-gh')!r}, 'w').close()\n" + real_gh)
    calls, before, want = len(h.calls()), snapshot(h.root), page(h)
    path = os.environ.get("PATH", "")
    os.environ["PATH"] = str(stand) + os.pathsep + path
    try:
        res = run_bytes(h, "view", "--html")
    finally:
        os.environ["PATH"] = path
    assert res.returncode == 0 and res.stdout == want, (res.returncode, res.stderr)
    assert not any(markers.iterdir()) and len(h.calls()) == calls and snapshot(h.root) == before
    (h.conf / "roadmap.json").unlink()
    h.status.unlink()
    res = run_bytes(h, "view", "--html")
    assert res.returncode == 0 and res.stdout == want, (res.returncode, res.stderr)


def test_view_html_before_any_sync():
    h = Home(roadmap(item("R1.1")))
    res = run_bytes(h, "view", "--html")
    assert res.returncode == 1 and b"sync" in res.stdout and b"ROADMAP.html" in res.stdout, (res.returncode, res.stdout)
    assert h.calls() == [] and not (h.conf / "ROADMAP.html").exists()


# AC-3
def test_no_url_of_any_kind():
    text = synced(busy(), **BUSY_GH)[1].lower()
    for bad in ("http:", "https:", "//", "href=", "src=", "srcset=", "url(", "@import", "<link", "<img", "<iframe",
                "<object", "<base", "xmlns", "fetch(", "xmlhttprequest", "websocket", "sendbeacon", "innerhtml",
                "document.write", "eval(", "import ", "style=", "onclick", "onload", "onerror"):
        assert bad not in text, bad
    assert "#12 (open)" in text and "#30 (open)" in text


# AC-4
def test_light_dark_and_narrow_screen_markers():
    text = synced(busy(), **BUSY_GH)[1]
    for want in ('<meta name="viewport" content="width=device-width, initial-scale=1">',
                 '<meta name="color-scheme" content="light dark">', "@media (prefers-color-scheme: dark)",
                 "@media (max-width:", "overflow-x: auto", '<html lang="en">', '<meta charset="utf-8">',
                 "<title>Roadmap</title>"):
        assert want in text, want
    assert text.startswith("<!doctype html>\n")
    assert text.count("<style>") == 1 and text.count("<script>") == 1
    assert re.search(r'<div class="scroll">\n<table>', text), text


def luminance(hex):
    rgb = [int(hex[n:n + 2], 16) / 255 for n in (1, 3, 5)]
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def test_text_and_status_colours_keep_4_5_to_1():
    style = block(synced(roadmap(item("R1.1")))[1], "style")
    light, dark = re.findall(r":root \{(.*?)\}", style, re.S)
    for scheme in (light, dark):
        colours = dict(re.findall(r"--([a-z0-9]+): (#[0-9a-f]{6})", scheme))
        for fg in ["text", "muted"] + [f"s{n}" for n in range(7)]:
            for bg in ("bg", "panel"):
                a, b = sorted((luminance(colours[fg]), luminance(colours[bg])))
                assert (b + 0.05) / (a + 0.05) >= 4.5, (fg, bg, colours)


# AC-5
def test_no_stages_is_one_station():
    text = synced(roadmap(item("R1.1"), item("R1.2")))[1]
    assert text.count('class="station"') == 1 and "All items" in text and "aria-current" not in text
    assert "2 items, 0 implemented" in section(text, "stations")


def test_stages_are_stations_in_order_with_the_current_one_marked():
    text = section(synced(staged(it("R1.1", stage="R1"), it("R1.2", stage="R2"), it("R1.3", stage="R3")))[1],
                   "stations")
    stations = re.findall(r'<li class="station"[^>]*>.*?</li>', text)
    assert len(stations) == 3 == text.count('class="station"')
    assert [re.search(r'class="name">([^<]*)', s).group(1).strip() for s in stations] == ["R1", "R2", "R3"]
    assert text.count('aria-current="step"') == 1 and 'aria-current="step"' in stations[1]
    assert "current" in stations[1].split("</div>")[0] and "No stage" not in text


def test_items_with_no_stage_get_a_last_station():
    text = section(synced(busy(), **BUSY_GH)[1], "stations")
    names = [n.strip() for n in re.findall(r'class="name">([^<]*)', text)]
    assert names == ["R1", "R2", "R3", "No stage"], names
    assert "1 item, 1 implemented" in text and "2 items, 0 implemented" in text


# AC-6
def test_utf8_with_lf_on_every_system():
    title = "Café 東京"
    h, _ = synced(roadmap(it("R1.1", title=title)))
    data = page(h)
    data.decode("utf-8")
    assert title.encode("utf-8") in data and b"\r" not in data
    assert not data.startswith(b"\xef\xbb\xbf") and data.endswith(b"</html>\n") and not data.endswith(b"\n\n")
    res = run_bytes(h, "view", "--html")
    assert res.returncode == 0 and res.stdout == data


# AC-7
def hostile():
    doc = {**roadmap(it("R1.1", title=HOSTILE, stage=HOSTILE), it("R1.2")), "stages": [HOSTILE, "R2"],
           "current_stage": HOSTILE}
    return synced(doc, issues=[issue(12, HOSTILE + " (R1.1)")], prs=[pr(30, closes=[12])])[1]


def test_hostile_text_is_escaped():
    text = hostile()
    assert text.count("<script") == 1 and text.count("</script>") == 1, text
    for raw in ("<img", "<!--", "<img src=x onerror=alert(1)>", '" onmouseover="', "\u0000", "‮"):
        assert raw not in text, raw
    for escaped in ("&lt;/script&gt;", "&lt;img src=x onerror=alert(1)&gt;", "&quot; onmouseover=&quot;", "&amp;amp;"):
        assert escaped in text, escaped
    assert all(c.isprintable() or c == "\n" for c in text), [c for c in text if not c.isprintable() and c != "\n"]


# AC-8
def test_script_and_style_are_the_same_for_every_roadmap():
    plain, bad = synced(roadmap(item("R1.1")))[1], hostile()
    for tag in ("script", "style"):
        assert block(plain, tag) == block(bad, tag), tag


# AC-9
def test_same_inputs_give_the_same_bytes():
    def make(flip):
        h = Home(busy(), issues=BUSY_GH["issues"][::-1 if flip else 1], prs=BUSY_GH["prs"][::-1 if flip else 1])
        h.sync()
        return h
    a, b = make(False), make(True)
    first = page(a)
    assert first == page(b)
    a.sync()
    assert page(a) == first


def test_page_shows_what_the_sync_computed():
    h, text = synced(busy(), **BUSY_GH)
    out = json.loads(h.status.read_text(encoding="utf-8"))
    by_id = {e["id"]: e for e in out["items"]}
    totals = section(text, "totals")
    for s in ("planned", "in progress", "blocked", "implemented", "superseded", "verified", "released"):
        n = sum(1 for e in out["items"] if e["status"] == s)
        assert re.search(f'>{s}</span> <span class="n">{n}</span>', totals), (s, n, totals)
    assert "<strong>5</strong> items" in totals and 'aria-hidden="true"' in totals
    flight = [e for e in out["items"] if e["status"] == "in progress" or e["ready"]]
    want = [e["id"] for e in sorted(flight, key=lambda e: e["rank"])]
    got = re.findall(r"<strong>(R[0-9.]+)</strong>", section(text, "inflight"))
    assert got == want and "R1.5" in got and "R1.4" not in got, (got, want)
    register = section(text, "register")
    trs = re.findall(r'<tr data-status="([^"]*)">.*?<td class="id">([^<]*)</td>', register)
    order = sorted(out["items"], key=lambda e: (not e["ready"], e["rank"]))
    assert [i for _, i in trs] == [e["id"] for e in order], trs
    assert all(by_id[i]["status"] == s for s, i in trs), trs
    assert '<option value="">All statuses</option>' in register and 'type="search"' in register
    assert '<label for="filter-status">' in register and '<label for="filter-text">' in register


def test_empty_sections():
    text = synced(roadmap())[1]
    assert "<p>Nothing in flight.</p>" in section(text, "inflight")
    assert "<p>No items.</p>" in section(text, "register") and "<table>" not in text
    assert 'class="bar"' not in text and "<strong>0</strong> items" in text


def test_page_holds_no_time_path_or_version():
    h, text = synced(busy(), **BUSY_GH)
    for bad in (str(h.root), h.root.as_posix(), "project-alpha", "2026", "hsf", "version"):
        assert bad not in text.lower(), bad


# Issue #584: stage titles and outcomes on the stations
def with_info(doc, info):
    return {**doc, "stage_info": info}


def stations(text):
    return re.findall(r'<li class="station"[^>]*>.*?</li>', section(text, "stations"))


def test_stage_info_shows_on_its_station_only():
    info = {"R1": {"title": "Foundations", "outcome": "The loop runs end to end"}}
    found = stations(synced(with_info(busy(), info), **BUSY_GH)[1])
    assert len(found) == 4, found
    assert ('<div class="stage-title">Foundations</div>'
            '<div class="stage-outcome meta">The loop runs end to end</div><div class="meta">') in found[0], found[0]
    for s in found[1:]:
        assert "stage-title" not in s and "stage-outcome" not in s, s
    assert "No stage" in found[3]


def test_stage_info_text_is_escaped():
    doc = with_info(busy(), {"R1": {"title": HOSTILE, "outcome": HOSTILE}, "R2": {"title": "x", "outcome": HOSTILE}})
    text = synced(doc, **BUSY_GH)[1]
    assert text.count("<script") == 1 and text.count("</script>") == 1, text
    for raw in ("<img", "<!--", "<img src=x onerror=alert(1)>", '" onmouseover="', "\u0000", "‮"):
        assert raw not in text, raw
    part = section(text, "stations")
    for escaped in ("&lt;/script&gt;", "&lt;img src=x onerror=alert(1)&gt;", "&quot; onmouseover=&quot;", "&amp;amp;"):
        assert escaped in part, escaped


def test_page_without_stage_info_keeps_its_bytes():
    want = "30bd3b2fdf68d0cd3abe3ed4f52a9bd34a51670128d93a3fc92fca36450b162a"
    data = page(synced(busy(), **BUSY_GH)[0])
    assert len(data) == 9006 and hashlib.sha256(data).hexdigest() == want, (len(data), hashlib.sha256(data).hexdigest())
    assert page(synced(with_info(busy(), {}), **BUSY_GH)[0]) == data


def test_stage_info_leaves_the_view_and_table_alone():
    def outputs(doc):
        h = synced(doc, **BUSY_GH)[0]
        return (h.conf / "ROADMAP.md").read_bytes(), run_bytes(h, "view", "--table").stdout
    info = {"R1": {"title": "Foundations", "outcome": "The loop runs"}, "R3": {"title": "Later", "outcome": "More"}}
    plain, titled = outputs(busy()), outputs(with_info(busy(), info))
    assert plain[0] and plain[1] and plain == titled


# changes (Issue #585)
def changed(title="Item R1.1", issue_title="Thing"):
    """The AC-1 kind of home: a status change, an evidence change, an added item and an unchanged one."""
    a = dict(item("R1.1"), title=title)
    h = Home(roadmap(a, item("R1.2", {"as": "done"}), item("R1.4")),
             issues=[issue(13, "Done (R1.2)", "CLOSED")], prs=[pr(31, "MERGED", closes=[13])])
    h.sync()
    first = page(h).decode("utf-8")
    h.set_roadmap(roadmap(a, item("R1.2", {"as": "done"}), item("R1.3"), item("R1.4")))
    h.set_gh([issue(12, issue_title + " (R1.1)"), issue(13, "Done (R1.2)", "CLOSED")],
             [pr(30, closes=[12]), pr(31, "MERGED", closes=[13], checks=GREEN)])
    h.sync()
    return h, first, page(h).decode("utf-8")


def test_changes_section_only_when_something_changed():
    h, first, text = changed()
    for gone in ('id="changes"', "Changed since the last sync"):
        assert gone not in first, gone
    assert '<h2 id="changes-h">Changed since the last sync</h2>' in text
    start = text.index('<section id="changes" aria-labelledby="changes-h">')
    flight = text.index('<section id="inflight"')
    assert flight < start and text.index("</section>", flight) < start
    assert section(text, "changes") + "\n" + '<section id="register"' in text
    assert 'class="station"' not in section(text, "changes")
    h.sync()
    text = page(h).decode("utf-8")
    for gone in ('id="changes"', "Changed since the last sync"):
        assert gone not in text, gone
    assert json.loads(h.status.read_text(encoding="utf-8"))["changes"] == []


def test_changes_lines_show_was_now_and_work():
    h, _, text = changed()
    out = json.loads(h.status.read_text(encoding="utf-8"))
    lines = re.findall(r"<li>.*?</li>", section(text, "changes"))
    assert len(lines) == len(out["changes"]) == 3
    assert [re.search(r"<strong>([^<]*)</strong>", x).group(1) for x in lines] == [c["id"] for c in out["changes"]]
    status, evidence, added = lines
    assert "Item R1.1" in status and "Item R1.3" in added
    assert re.search('was <span class="st s0">planned</span>.*now <span class="st s1">in progress</span>', status)
    assert status.index("evidence none") < status.index("now")
    assert evidence.index("evidence none") < evidence.index("evidence stand-in tested")
    assert "new <span" in added and "was " not in added
    assert "Issues: #12 (OPEN)" in status and "PRs: #30 (OPEN)" in status
    assert "Issues: #13 (CLOSED)" in evidence and "PRs: #31 (MERGED)" in evidence
    assert "Issues: -" in added and "PRs: -" in added


def test_changes_section_is_escaped_without_urls_and_deterministic():
    h, first, text = changed(HOSTILE, HOSTILE)
    assert HOSTILE not in section(text, "changes") and "&lt;/script&gt;" in section(text, "changes")
    # HOSTILE itself holds src= and onerror as text: outside its escaped copies, nothing may
    shown = html.escape("".join(c if c.isprintable() else " " for c in HOSTILE), quote=True)
    assert shown in text
    low = text.replace(shown, "").lower()
    for bad in ("http:", "https:", "//", "href=", "src=", "srcset=", "url(", "@import", "<link", "<img", "<iframe",
                "<object", "<base", "xmlns", "fetch(", "xmlhttprequest", "websocket", "sendbeacon", "innerhtml",
                "document.write", "eval(", "import ", "style=", "onclick", "onload", "onerror"):
        assert bad not in low, bad
    assert text.count("<script") == 1 and text.count("</script>") == 1, text
    for raw in ("<img", "<!--", "<img src=x onerror=alert(1)>", '" onmouseover="', "\u0000", "‮"):
        assert raw not in text, raw
    plain = synced(roadmap(item("R1.1")))[1]
    for tag in ("script", "style"):
        assert block(plain, tag) == block(text, tag), tag
    again = changed(HOSTILE, HOSTILE)[0]
    assert page(again) == page(h) and again.status.read_bytes() == h.status.read_bytes()


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            start = time.monotonic()
            test()
            print(f"ok  {name}  ({time.monotonic() - start:.0f}s)", flush=True)
    print("all passed")
