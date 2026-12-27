"""The plan of a DAG (RM-092): one large spec as a contract node and the nodes that build against it. Pure functions
over text and dicts, with no file, network or model call; factory/bin/dag does those.

  parse(data)                  the plan in plan.json's bytes. ValueError when they are not JSON or are over PLAN_LIMIT
  problems(plan, max_nodes)    why the plan is refused, every reason naming its node and field; [] when it is valid
  edges(nodes)                 {node id: the ids it comes after}, from a plan's nodes
  order(after)                 node ids, upstream first; a node in or behind a cycle is left out
  upstream(after, node)        every node that must merge before `node`, however far up

plan.json is untrusted model output. Each rule is one of reference/design/rm092-dag.md 4.3's and fails closed.
"""

import json
import re
import unicodedata

PLAN_LIMIT = 200_000  # bytes: 8 nodes of 4000-character briefs and long path lists fit many times over
PLAN_KEYS = {"version", "nodes", "out_of_scope"}
NODE_KEYS = {"id", "kind", "title", "owns", "after", "acceptance", "brief"}
KINDS = ("contract", "child", "integrate")
NODE_ID = re.compile(r"[a-z][a-z0-9-]{0,31}")
AC_ID = re.compile(r"AC-[1-9][0-9]{0,3}")
TITLE_LIMIT, BRIEF_LIMIT = 120, 4000
OWNS_LIMIT = 100  # entries per node: every pair is compared, so a list without end would hold up the run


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
    # the tree may be checked out on Windows: there `\` and `:` separate, and a trailing dot or space is dropped
    if {"", ".", ".."} & set(parts) or "\\" in path or ":" in path or any(p != p.strip() or p[-1] == "." for p in parts):
        return f"{entry} is not a plain path inside the repo"
    return None


def fold(entry):
    """An entry as a case-blind, Unicode-normalising disk (Windows, macOS) compares it."""
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", entry).casefold())


def overlap(a, b):
    """Whether two folded entries can name one path. A file `a` and anything under `a/` count: `a` cannot be both."""
    under = lambda x, y: x.startswith(y.removesuffix("/**") + "/")
    return a == b or under(a, b) or under(b, a)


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
    done = []
    while ready := [n for n in after if n not in done and set(after[n]) <= set(done)]:
        done += ready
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
    if twice := sorted({i for i in ids if ids.count(i) > 1}):
        return [f"node {i}: id: used twice" for i in twice]
    after, why = edges(nodes), []
    for i in ids:
        why += [f"node {i}: after: {ascii(a)[1:-1]} is not another node" for a in after[i] if a not in kind or a == i]
        why += [f"node {i}: after: {a} is listed twice" for a in sorted({a for a in after[i] if after[i].count(a) > 1})]
    contracts = [i for i in ids if kind[i] == "contract"]
    if len(contracts) != 1:
        why.append(f"plan: kind: exactly one contract node, not {len(contracts)}")
    if why:
        return why
    if stuck := [i for i in ids if i not in order(after)]:
        return [f"nodes {', '.join(stuck)}: after: the edges form a cycle"]
    contract, children = contracts[0], [i for i in ids if kind[i] == "child"]
    if after[contract]:
        why.append(f"node {contract}: after: the contract comes first, so it has none")
    why += [f"node {i}: after: must come after the contract" for i in ids
            if i != contract and contract not in upstream(after, i)]
    last = [i for i in ids if kind[i] == "integrate"]
    if len(last) > 1:
        why.append(f"plan: kind: at most one integrate node, not {len(last)}")
    why += [f"node {i}: after: must come after {c}: the integrate node is last" for i in last for c in children
            if c not in upstream(after, i)]
    return why


def _ownership_problems(nodes):
    held = [(n["id"], p, fold(p)) for n in nodes for p in n["owns"]]
    return [f"node {b}: owns: {q} overlaps {p} of node {a}" for k, (b, q, fq) in enumerate(held)
            for a, p, fp in held[:k] if a != b and overlap(fp, fq)]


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
