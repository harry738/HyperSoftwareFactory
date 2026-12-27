"""The plan of a DAG (RM-092): one large spec as a contract node and the nodes that build against it. Pure functions
over text and dicts, with no file, network or model call; factory/bin/dag does those.

  parse(data)                  the plan in plan.json's bytes. ValueError when they are not JSON or are over PLAN_LIMIT
  problems(plan, max_nodes)    why the plan is refused, every reason naming its node and field; [] when it is valid
  edges(nodes)                 {node id: the ids it comes after}, from a plan's nodes
  order(after)                 node ids, upstream first; a node in or behind a cycle is left out
  upstream(after, node)        every node that must merge before `node`, however far up
  path_rules(nodes, protected, sensitive)      why a node may not own a path, and each node's marks for the operator
  coverage_problems(plan, issue_md, rescoped)  why the nodes do not cover the parent issue's acceptance criteria
  propose(...), text(p)        all that the operator approves (issue bodies and spend included), and how it is shown
  marker(dag_id, node), marked(body)           the line that says which node an issue is for, and reading it
  digest(n)                    the hash of a proposed node's issue, title and body
  header(text)                 the KEY: value lines at the top of an agent's file, as factory/bin/job reads them
  enabled(central)             whether DAGs are on, which only the central config.json can say
  dag_limits(central, project), dag_limits_problem(central, project)  the effective limits, and why they are refused

plan.json is untrusted model output. Each rule is one of reference/design/rm092-dag.md 4.3's and fails closed.
"""

import fnmatch
import hashlib
import json
import posixpath
import re
import unicodedata
from collections import Counter

import acceptance
import disjoint
import proc

# Flat keys of the central config.json, and what each means when it is not there. A project may only lower one.
LIMITS = {"dag_max_nodes": 8, "dag_budget_factor": 3}
PLAN_LIMIT = 200_000  # bytes: 8 nodes of 4000-character briefs and long path lists fit many times over
PLAN_KEYS = {"version", "nodes", "out_of_scope"}
NODE_KEYS = {"id", "kind", "title", "owns", "after", "acceptance", "brief"}
KINDS = ("contract", "child", "integrate")
NODE_ID = re.compile(r"[a-z][a-z0-9-]{0,31}")
AC_ID = re.compile(r"AC-[1-9][0-9]{0,3}")
TITLE_LIMIT, BRIEF_LIMIT = 120, 4000
OWNS_LIMIT = 100  # entries per node: an operator reads them all
BODY_LIMIT = 60_000  # characters; GitHub refuses an issue body over 65536
MARKER = re.compile(r"<!-- factory-dag: ([A-Za-z0-9._-]+)/([a-z][a-z0-9-]*) -->")
# What a contract node's issue asks when the plan gives it none of the parent's criteria.
CONTRACT_CRITERION = "The interface, its stubs and tests of its shape alone exist, and the project's checks pass"


def parse(data):
    if data is None:
        raise ValueError("plan.json is missing, over the limit, or a link")
    if len(data) > PLAN_LIMIT:
        raise ValueError(f"plan.json is over the limit of {PLAN_LIMIT} bytes")
    try:
        return json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError) as e:
        raise ValueError(f"plan.json is not valid JSON: {type(e).__name__}") from None


def unprintable(text):
    """Whether text holds a control, format (zero-width, right-to-left override), surrogate or line-separator
    character: it could show the operator something other than what it is, or not be valid UTF-8."""
    return any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in text)


def path_problem(entry):
    """Why an `owns` entry is not a repo path, or a folder ending in /**, or None."""
    if not isinstance(entry, str) or not entry:
        return "give each entry as a path"
    if unprintable(entry):
        return f"{ascii(entry)} holds a control or invisible character"
    path = entry.removesuffix("/**")
    if any(c in path for c in "*?["):
        return f"{entry}: the only pattern allowed is a folder ending in /**"
    parts = path.split("/")
    # The tree may be checked out on Windows: there `\` and `:` separate, and a trailing dot or space is dropped.
    # A backtick would end the code span the path is shown in.
    if {"", ".", ".."} & set(parts) or set("\\:`") & set(path) or any(p != p.strip() or p[-1] == "." for p in parts):
        return f"{entry} is not a plain path inside the repo"
    return None


def fold(entry):
    """An entry as a case-blind, Unicode-normalising disk (Windows, macOS) compares it."""
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", entry).casefold())


def _strings(value):
    return isinstance(value, list) and all(isinstance(v, str) for v in value)


def _node_problems(n, at):
    if not isinstance(n, dict):
        return [f"node {at}: give it as an object"]
    named = isinstance(n.get("id"), str) and NODE_ID.fullmatch(n["id"])
    who = f"node {n['id'] if named else at}"
    why = [] if named else [f"{who}: id: use a lowercase letter, then up to 31 lowercase letters, digits or -"]
    why += [f"{who}: {ascii(k)[1:-1]}: unknown key" for k in sorted(set(n) - NODE_KEYS)]
    if not (isinstance(n.get("kind"), str) and n["kind"] in KINDS):
        why.append(f"{who}: kind: use one of {', '.join(KINDS)}")
    title, brief = n.get("title"), n.get("brief")
    if not (isinstance(title, str) and title.strip() and len(title) <= TITLE_LIMIT and not unprintable(title)):
        why.append(f"{who}: title: give one line of at most {TITLE_LIMIT} printable characters")
    if not (isinstance(brief, str) and brief.strip() and len(brief) <= BRIEF_LIMIT
            and not unprintable(brief.replace("\n", "").replace("\t", ""))):
        why.append(f"{who}: brief: give plain text of at most {BRIEF_LIMIT} characters")
    owns = n.get("owns")
    if not (isinstance(owns, list) and 0 < len(owns) <= OWNS_LIMIT):
        why.append(f"{who}: owns: list the paths it alone may change, at most {OWNS_LIMIT}")
    else:
        why += [f"{who}: owns: {p}" for p in map(path_problem, owns) if p]
    if not _strings(n.get("after", [])):
        why.append(f"{who}: after: give it as a list of node ids")
    ids = n.get("acceptance")
    if not (_strings(ids) and all(AC_ID.fullmatch(i) for i in ids)):
        why.append(f"{who}: acceptance: give it as a list of the issue's criterion ids, such as AC-1")
    return why


def edges(nodes):
    return {n["id"]: list(n.get("after", [])) for n in nodes}


def order(after):
    """Kahn's algorithm. Each edge is looked at once, as the config may allow any number of nodes."""
    place = {n: k for k, n in enumerate(after)}
    left, below, done = {n: len(set(ups)) for n, ups in after.items()}, {}, []
    for n, ups in after.items():
        for up in set(ups):
            below.setdefault(up, []).append(n)
    ready = [n for n in after if not left[n]]
    while ready:
        done += ready
        free = []
        for up in ready:
            for n in below.get(up, []):
                left[n] -= 1
                if not left[n]:
                    free.append(n)
        ready = sorted(free, key=place.get)
    return done


def upstream(after, node):
    found, todo = set(), list(after[node])
    while todo:
        n = todo.pop()
        if n not in found:
            found.add(n)
            todo += after[n]
    return found


def _graph_problems(nodes):
    ids, kind = [n["id"] for n in nodes], {n["id"]: n["kind"] for n in nodes}
    if twice := sorted(i for i, times in Counter(ids).items() if times > 1):
        return [f"node {i}: id: used twice" for i in twice]
    after, why = edges(nodes), []
    for i in ids:
        why += [f"node {i}: after: {ascii(a)[1:-1]} is not another node" for a in after[i] if a not in kind or a == i]
        why += [f"node {i}: after: {a} is listed twice" for a, k in Counter(after[i]).items() if k > 1 and a in kind]
    contracts = [i for i in ids if kind[i] == "contract"]
    if len(contracts) != 1:
        why.append(f"plan: kind: exactly one contract node, not {len(contracts)}")
    if why:
        return why
    in_order = dict.fromkeys(order(after))
    if stuck := [i for i in ids if i not in in_order]:
        return [f"nodes {', '.join(stuck)}: after: the edges form a cycle"]
    contract, children = contracts[0], [i for i in ids if kind[i] == "child"]
    if after[contract]:
        why.append(f"node {contract}: after: the contract comes first, so it has none")
    behind = {contract}
    for i in in_order:  # what a node comes after is before it here
        if behind & set(after[i]):
            behind.add(i)
    why += [f"node {i}: after: must come after the contract" for i in ids if i not in behind]
    last = [i for i in ids if kind[i] == "integrate"]
    if len(last) > 1:
        return [*why, f"plan: kind: at most one integrate node, not {len(last)}"]
    for i in last:
        ups = upstream(after, i)
        why += [f"node {i}: after: must come after {c}: the integrate node is last" for c in children if c not in ups]
    return why


def _ownership_problems(nodes):
    """Rule 6: two entries overlap when their folded paths are the same or one is above the other. `a` and `a/**` do:
    `a` cannot be a file and a folder. Every entry goes in one tree of folders and is then followed down it, not
    compared with every other, and gives one reason, naming the first node it meets."""
    entries = [(at, p, fold(p).removesuffix("/**").split("/")) for at, n in enumerate(nodes) for p in n["owns"]]
    tree, why = {}, []
    for at, p, parts in entries:
        here = tree
        for part in parts:
            here = here.setdefault(part, {})
        here.setdefault("", {}).setdefault(at, p)  # "" is no part of a path
    for at, p, parts in entries:
        here = tree
        for depth, part in enumerate(parts, 1):
            here = here[part]
            met = next(((a, q) for a, q in here.get("", {}).items() if a != at), None)
            if met and (depth < len(parts) or met[0] < at):  # the later of two with the same path gives the reason
                (a, p), (b, q) = sorted([met, (at, p)])
                why.append(f"node {nodes[b]['id']}: owns: {q} overlaps {p} of node {nodes[a]['id']}")
                break
    return why


def problems(plan, max_nodes):
    if not isinstance(plan, dict):
        return ["plan: give it as a JSON object"]
    why = [f"plan: {ascii(k)[1:-1]}: unknown key" for k in sorted(set(plan) - PLAN_KEYS)]
    if type(plan.get("version")) is not int or plan["version"] != 1:
        why.append("plan: version: must be 1")
    nodes = plan.get("nodes")
    if not (isinstance(nodes, list) and 2 <= len(nodes) <= max_nodes):
        return [*why, f"plan: nodes: give a list of 2 to {max_nodes} nodes"]
    for at, n in enumerate(nodes, 1):
        why += _node_problems(n, at)
    return why or _graph_problems(nodes) + _ownership_problems(nodes)  # these read every field, so each must be valid


def is_protected(path, patterns):
    """A copy of factory/bin/gate's is_protected: gate acts when it is loaded, so it cannot be imported.
    factory/test_dagplan.py fails when the two differ."""
    p = posixpath.normpath(path.replace("\\", "/")).lower()
    return any(fnmatch.fnmatchcase(p, pat.lower()) or pat.lower().startswith(p + "/") for pat in patterns)


def _touches(entry, patterns):
    """Whether an entry could hold a path one of `patterns` names. For a folder, by comparing its path with the
    pattern's text up to its first glob character, so it says yes when it cannot tell (`*.pem` is in every folder)."""
    if not entry.endswith("/**"):
        return is_protected(entry, patterns)
    folder = fold(entry[:-2])
    heads = [fold(re.split(r"[*?\[]", pat, maxsplit=1)[0]) for pat in patterns]
    return any(folder.startswith(head) or head.startswith(folder) for head in heads)


def path_rules(nodes, protected, sensitive):
    """Rule 7, as (why, {node: marks}): a protected file no node may own, and what the operator is told about the
    rest. A mark never allows anything: the gate still fails a change to a protected file in an owned folder."""
    why, marks = [], {}
    for n in nodes:
        why += [f"node {n['id']}: owns: {p} is protected: the gate fails any change to it" for p in n["owns"]
                if not p.endswith("/**") and is_protected(p, protected)]
        marks[n["id"]] = ["always-stop"] * any(_touches(p, sensitive) for p in n["owns"]) + \
            ["contains protected paths"] * any(_touches(p, protected) for p in n["owns"])
    return why, marks


def coverage_problems(plan, issue_md, rescoped):
    """Rule 8: each acceptance criterion of the parent's issue.md is in exactly one node, or, when intake rescoped the
    issue, in the plan's out_of_scope."""
    count = len(acceptance.issue_criteria(issue_md))
    if not count:
        return ["plan: acceptance: a DAG needs acceptance criteria to split; add an Acceptance section"]
    known, held, why = dict.fromkeys(f"AC-{k}" for k in range(1, count + 1)), {}, []
    for n in plan["nodes"]:
        who = f"node {n['id']}: acceptance:"
        # A contract may have none: it ships an interface, and dagplan gives its issue a criterion of its own.
        if not n["acceptance"] and n["kind"] != "contract":
            why.append(f"{who} name at least one of the issue's criteria")
        for i in n["acceptance"]:
            if i not in known:
                why.append(f"{who} {i} is not one of the issue's {count} criteria")
            elif i in held:
                why.append(f"{who} {i} is already in {held[i]}")
            held.setdefault(i, f"node {n['id']}")
    out = plan.get("out_of_scope", [])
    if not _strings(out):
        return [*why, "plan: out_of_scope: give it as a list of the issue's criterion ids"]
    if out and not rescoped:
        why.append("plan: out_of_scope: only a job intake rescoped (RESCOPED: yes) may leave a criterion out")
    why += [f"plan: out_of_scope: {ascii(i)[1:-1]} is not one of the issue's {count} criteria" for i in out if i not in known]
    why += [f"plan: out_of_scope: {i} is in out_of_scope and in {held[i]}" for i in out if i in held]
    left_out = set(out)
    return why + [f"plan: acceptance: {i} is in no node" for i in known if i not in held and i not in left_out]


def marker(dag_id, node):
    return f"<!-- factory-dag: {dag_id}/{node} -->"


def marked(body):
    """The (dag id, node id) an issue body is for: its first marker, which the engine writes above any other text."""
    m = MARKER.search(body or "")
    return m.groups() if m else None


def header(text):
    """A copy of factory/bin/job's header(), which reads a file: it ends at the first blank line, and the last of a key
    counts. factory/test_dagplan.py fails when the two differ."""
    fields = {}
    for line in text.splitlines():
        if not line.strip():
            break
        key, _, value = line.partition(":")
        fields[key.strip().upper()] = value.strip()
    return fields


def digest(n):
    return hashlib.sha256(f"{n['title']}\n{n['body']}".encode()).hexdigest()


def _quiet(text):
    """The issue's own words, fit to post from the operator's account: nothing invisible, no HTML comment, and nobody
    notified. A text with an @, however it is written (`&#64;`), or with a tag goes in one code span whole: a span
    around the @name alone is undone by a `\\` before it or a tag around it, and a tag can undo a later line's too.
    This one starts its line, and holds no backtick to end it. The words stay (acceptance.norm ignores backticks)."""
    text = "".join(c for c in text if not unprintable(c)).replace("<!--", "<! --")
    return f"`{text.replace('`', '')}`" if re.search(r"[@<]|&#|&commat", text) else text


def _words(issue_md, heading):
    """acceptance.issue_criteria's items as the issue wrote them; it returns them in lower case without marks."""
    items = []
    for line in acceptance.issue_body(issue_md):
        if item := acceptance.ITEM.fullmatch(line):
            items.append(item.group(1))
        elif items and line.strip() and line[0].isspace():
            items[-1] += " " + line.strip()
    written = {acceptance.norm(i): i for i in items}
    return [_quiet(written.get(c, c)) for c in acceptance.issue_criteria(issue_md, heading)]


def _fenced(text):  # as factory/bin/job's fenced(): a code block the text cannot break out of
    fence = "~" * max([4, *(len(run) + 1 for run in re.findall(r"~{4,}", text))])
    return f"{fence}\n{text}\n{fence}"


def _bullets(owns):
    """Owned paths as disjoint.declared reads them under `## Paths`: a folder ends in / there, not in /**."""
    return [f"- `{p.removesuffix('**')}`" for p in owns]


def _render(n, plan, dag_id, issue, criteria, scope):
    """(the issue body of node n, why it cannot be used or None). Built so the engine's readers find the node's own
    criteria and paths in it, whatever the brief says, and then read back with those readers to prove it."""
    own = [f"{criteria[int(i[3:]) - 1]} [parent {i} of #{issue}]" for i in n["acceptance"]] or [CONTRACT_CRITERION]
    lines = [f"Node `{n['id']}` ({n['kind']}) of the DAG `{dag_id}`, split from #{issue}.", marker(dag_id, n["id"]), "",
             "## Acceptance", "", *(f"{k}. {text}" for k, text in enumerate(own, 1))]
    if scope:
        lines += ["", "## Out of scope", "", *(f"- {text}" for text in scope)]
    lines += ["", "## Paths", "", *_bullets(n["owns"]), "",
              "This node may change these paths and no others. A path ending in / is a folder with everything in it."]
    if n["kind"] != "contract":
        [contract] = [c for c in plan["nodes"] if c["kind"] == "contract"]
        lines += ["", "## Contract", "", "It has merged before this node starts. Build against these files; read them, do "
                  "not change them.", "", *_bullets(contract["owns"])]
    body = "\n".join([*lines, "", "## Brief", "", _fenced(n["brief"])])
    if len(body) > BODY_LIMIT:
        return body, f"node {n['id']}: its issue would be over GitHub's limit ({len(body)} of {BODY_LIMIT} characters)"
    read = "\n## Body\n\n" + "\n".join("> " + line for line in body.splitlines()) + "\n"  # as job's write_issue_md
    norm = lambda texts: [acceptance.norm(t) for t in texts]
    if (acceptance.issue_criteria(read) != norm(own) or marked(body) != (dag_id, n["id"])
            or acceptance.issue_criteria(read, acceptance.SCOPE_HEADING)[:len(scope)] != norm(scope)
            or disjoint.declared(read) != {p.removesuffix("/**").lower() for p in n["owns"]}):
        return body, f"node {n['id']}: its issue does not read back as its criteria and paths"
    return body, None


def propose(data, issue_md, intake_md, dag_id, issue, limits, protected, sensitive):
    """All that the operator approves, from the plan's bytes read once: (proposal, []), or (None, why). `limits` is
    dag_limits' answer plus job_budget_usd. The approval is a hash of the whole proposal, so changing the plan, an
    issue body, a mark or a budget after it was shown is refused."""
    try:
        plan = parse(data)
    except ValueError as e:
        return None, [str(e)]
    if why := problems(plan, limits["dag_max_nodes"]):
        return None, why
    why, marks = path_rules(plan["nodes"], protected, sensitive)
    why += coverage_problems(plan, issue_md, header(intake_md).get("RESCOPED") == "yes")  # as job reads the answer
    if why:
        return None, why
    criteria, scope = _words(issue_md, acceptance.ISSUE_HEADING), _words(issue_md, acceptance.SCOPE_HEADING)
    by_id, nodes = {n["id"]: n for n in plan["nodes"]}, []
    for i in order(edges(plan["nodes"])):
        n = by_id[i]
        body, wrong = _render(n, plan, dag_id, issue, criteria, scope)
        why += [wrong] if wrong else []
        nodes.append({"id": i, "kind": n["kind"], "title": n["title"], "after": n.get("after", []), "owns": n["owns"],
                      "acceptance": n["acceptance"], "marks": marks[i], "body": body})
    budget, factor = limits["job_budget_usd"], limits["dag_budget_factor"]
    try:
        most, cap = round(float(len(nodes) * budget), 2), round(float(budget * factor), 2)
    except OverflowError:
        most = cap = float("inf")
    if not (0 < cap < float("inf") and most < float("inf")):  # before the first issue: a DAG must have a budget
        why.append(f"config.json: job_budget_usd {budget} x dag_budget_factor {factor} is no budget: it comes to ${cap}")
    if why:
        return None, why
    return {"dag": dag_id, "issue": issue, "plan_sha256": hashlib.sha256(data).hexdigest(), "nodes": nodes,
            "out_of_scope": plan.get("out_of_scope", []), "job_budget_usd": budget, "dag_budget_factor": factor,
            "max_spend_usd": most, "budget_usd": cap}, []


def text(p):
    """A proposal as the operator reads it: the nodes, then each issue in full, then what it may cost."""
    usd = lambda x: "$" + f"{x:.2f}".rstrip("0").rstrip(".")
    lines = [f"DAG {p['dag']}, from issue #{p['issue']}: {len(p['nodes'])} nodes, built in this order", ""]
    for n in p["nodes"]:
        lines += [f"{n['id']} ({n['kind']}): {n['title']}", f"  after: {', '.join(n['after']) or '-'}",
                  f"  criteria: {', '.join(n['acceptance']) or '-'}", f"  may change: {', '.join(n['owns'])}"]
        lines += [f"  marks: {', '.join(n['marks'])}"] if n["marks"] else []
    if p["out_of_scope"]:
        lines += ["", f"left out of scope: {', '.join(p['out_of_scope'])}"]
    for n in p["nodes"]:
        lines += ["", f"Issue for {n['id']}: {n['title']}", *("  | " + line for line in n["body"].splitlines())]
    return "\n".join([*lines, "", "max spend if every node used its job budget: "
                      f"{len(p['nodes'])} x {usd(p['job_budget_usd'])} = {usd(p['max_spend_usd'])}",
                      f"DAG budget cap: {usd(p['job_budget_usd'])} x {p['dag_budget_factor']} = {usd(p['budget_usd'])}"])


def enabled(central):
    """Whether DAGs are on: `dag_enabled` true in the central config.json, and nothing else."""
    return central.get("dag_enabled") is True


def dag_limits(central, project):
    """The effective {dag_max_nodes, dag_budget_factor}. Valid only for configs dag_limits_problem accepts."""
    return {key: project.get(key, central.get(key, default)) for key, default in LIMITS.items()}


def dag_limits_problem(central, project):
    """Why the DAG keys of either config.json cannot be used, naming the setting, or None. Not proc.RUN_LIMITS: a
    project must set every limit the centre sets there, and here one that sets none inherits the centre's."""
    if "dag_enabled" in project:
        return "dag_enabled: only the central config.json may set it"
    if not isinstance(central.get("dag_enabled", False), bool):
        return "central dag_enabled: give it as true or false"
    for key, default in LIMITS.items():
        kind = "cpus" if key == "dag_budget_factor" else key  # proc._limit: any positive number, else a whole one
        for where, conf in (("central ", central), ("", project)):
            if key in conf and not proc._limit(conf[key], kind):
                return f"{where}{key}: give it as a positive {'number' if kind == 'cpus' else 'whole number'}"
        most = central.get(key, default)
        if project.get(key, most) > most:
            return f"{key}: {project[key]} is above the central limit of {most}"
    return None
