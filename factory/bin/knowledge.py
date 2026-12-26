"""Project knowledge: the typed nodes an operator keeps beside a project's config.json, outside the repo, so the
branch under build cannot change them (RM-018, RM-098; reference/design/rm018-knowledge.md).

  load(conf)          the Store in <conf>/knowledge (conf is <home>/projects/<project>); KnowledgeError, naming every
                      problem, for a store that is not valid: nothing in it is skipped
  problems(store)     every validation failure of a Store, empty when it is valid; load() raises these

A node is nodes/<ID>.md: flat `key: value` lines between --- fences, then a Markdown body. knowledge.json holds the
schema version and the limits (DEFAULTS). Problems name files and header fields, never a body or a local path,
because a stopped job's reason is posted on its pull request.
"""

import graphlib
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import proc

KINDS = {"INV": "invariant", "CON": "contract", "ADR": "adr", "DEP": "dependency", "INC": "incident"}
STATUSES = ("accepted", "superseded", "retired")
RELATIONS = ("constrains", "implements", "supersedes", "learned-from", "depends-on")
FIELDS = {"id": True, "kind": True, "status": True, "title": True, "roles": True, "source": True,  # True: required
          "paths": False, "links": False, "supersedes": False}
MAX_TITLE = 120
VERSION = 1  # the knowledge.json schema this engine reads
DEFAULTS = {"max_node_bytes": 4000, "max_pack_bytes": 32000, "max_nodes": 500}
ID =re.compile(rf"({'|'.join(KINDS)})-[0-9]{{4}}")
SOURCE = re.compile(r"operator|repo:.+@[0-9a-f]{7,64}|inbox:PROP-[A-Za-z0-9-]+-[0-9]{3}")
HEADER = re.compile(r"\A---\n(.*?)^---(?:\n|\Z)(.*)\Z", re.S | re.M)
LINE = re.compile(r"([a-z]+):(.*)")


class KnowledgeError(ValueError):
    """A store or pack that cannot be used; args holds one string per problem."""

    def __str__(self):
        return "; ".join(self.args)


@dataclass(frozen=True)
class Node:
    file: str  # "nodes/<ID>.md"
    data: bytes  # the file as read
    id: str
    kind: str
    status: str
    title: str
    roles: tuple
    paths: tuple
    links: tuple  # (relation, id) pairs
    source: str
    supersedes: str  # an id, or ""
    body: str

    @property
    def sha256(self):
        return hashlib.sha256(self.data).hexdigest()

    @property
    def replaces(self):
        """The ids this node supersedes, by its field or by a link: both mean the same."""
        return [i for i in (self.supersedes, *(link[1] for link in self.links if len(link) == 2 and link[0] == "supersedes")) if i]


@dataclass(frozen=True)
class Store:
    settings: dict  # knowledge.json with the defaults filled in
    knowledge_json: bytes  # the file as read
    nodes: tuple
    refused: tuple  # why each file that gave no node was refused


def _settings(data):
    """knowledge.json's settings, the defaults filled in. Raises KnowledgeError: a typo never disables a limit."""
    try:
        conf = json.loads(data.decode("utf-8"))
    except ValueError:
        raise KnowledgeError("knowledge.json is not valid JSON") from None
    if not isinstance(conf, dict):
        raise KnowledgeError("knowledge.json is not a JSON object")
    found = [f"unknown key {k!r}" for k in conf if k not in ("version", "repo_sources", *DEFAULTS)]
    version = conf.get("version")
    if type(version) is not int or version != VERSION:  # type(): True == 1
        found.append(f"version {json.dumps(version)} is not one this engine reads ({VERSION})")
    found += [f"{k}: give it as a positive whole number" for k in DEFAULTS
              if k in conf and (type(conf[k]) is not int or conf[k] < 1)]
    if conf.get("repo_sources", []) != []:  # slice 7 reads them; until then listed knowledge is never left out in silence
        found.append("repo_sources: this engine does not read them yet; leave it out or empty")
    if found:
        raise KnowledgeError(*(f"knowledge.json: {f}" for f in found))
    return {"repo_sources": [], **DEFAULTS, **conf}


def _node(file, data):
    """The Node in a file's bytes, its field values not yet checked. Raises ValueError when they have no header."""
    try:
        text = data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeDecodeError:
        raise ValueError("not UTF-8") from None
    m = HEADER.match(text)
    if not m:
        raise ValueError("no header between two --- lines at the top")
    header = {}
    for number, line in enumerate(m[1].splitlines(), 2):
        found = LINE.fullmatch(line)
        if not found or found[1] not in FIELDS or found[1] in header:
            raise ValueError(f"line {number} is not `key: value` with a known key, given once")
        header[found[1]] = found[2].strip()
    missing = [k for k, required in FIELDS.items() if required and not header.get(k)]
    if missing:
        raise ValueError(f"the header has no {', '.join(missing)}")
    items = {k: tuple(v.strip() for v in header[k].split(",")) if header.get(k) else () for k in ("roles", "paths", "links")}
    return Node(file, data, header["id"], header["kind"], header["status"], header["title"], items["roles"], items["paths"],
                tuple(tuple(link.split()) for link in items["links"]), header["source"], header.get("supersedes", ""),
                m[2].strip("\n"))


def load(conf):
    """The Store in <conf>/knowledge, each file read once. Raises KnowledgeError on any problem."""
    root = Path(conf) / "knowledge"
    nodes, refused = [], []
    try:
        for folder, name in ((root, "knowledge"), (root / "nodes", "knowledge/nodes")):
            if folder.is_symlink() or not folder.is_dir():
                raise KnowledgeError(f"{name} is missing, a link or not a folder")
        manifest = root / "knowledge.json"
        if manifest.is_symlink() or not manifest.is_file():
            raise KnowledgeError("knowledge.json is missing, a link or not a regular file")
        raw = manifest.read_bytes()
        settings = _settings(raw)
        for path in sorted((root / "nodes").iterdir()):
            file = f"nodes/{path.name}"
            if path.is_symlink() or not path.is_file():
                refused.append(f"{file}: a link or not a regular file")
                continue
            data = path.read_bytes()
            try:
                nodes.append(_node(file, data))
            except ValueError as e:
                refused.append(f"{file}: {e}")
    except OSError as e:
        raise KnowledgeError(f"cannot read {Path(e.filename or root).name}: {e.strerror}") from e
    store = Store(settings, raw, tuple(nodes), tuple(refused))
    found = problems(store)
    if found:
        raise KnowledgeError(*found)
    return store


def problems(store):
    """Every validation failure of the store, naming the file and the field. Empty when it is valid."""
    found, seen = list(store.refused), {}
    ids = {n.id: n for n in store.nodes}
    most, limit = store.settings["max_nodes"], store.settings["max_node_bytes"]
    if len(store.nodes) > most:
        found.append(f"{len(store.nodes)} nodes, over max_nodes {most}")
    # Exact stems, as proc's lab roles are checked: "BUILDER" must not pass on a case-insensitive disk.
    roles = {"all", *(p.stem for p in proc.AGENTS.glob("*.md"))}
    for n in store.nodes:
        why = []
        if len(n.data) > limit:
            why.append(f"{len(n.data)} bytes, over max_node_bytes {limit}")
        prefix = ID.fullmatch(n.id)
        if not prefix:
            why.append(f"bad id {n.id!r}")
        elif PurePosixPath(n.file).name != f"{n.id}.md":
            why.append(f"id {n.id} does not match the file name")
        if seen.setdefault(n.id, n) is not n:
            why.append(f"duplicate id {n.id}, also in {seen[n.id].file}")
        if n.kind not in KINDS.values():
            why.append(f"unknown kind {n.kind!r}")
        elif prefix and KINDS[prefix[1]] != n.kind:
            why.append(f"kind {n.kind} does not match id {n.id}")
        if n.status not in STATUSES:
            why.append(f"unknown status {n.status!r}")
        if len(n.title) > MAX_TITLE:
            why.append(f"title is {len(n.title)} characters, over {MAX_TITLE}")
        if not SOURCE.fullmatch(n.source):
            why.append(f"bad source {n.source!r}")
        unknown = [repr(r) for r in n.roles if r not in roles]
        if unknown:
            why.append(f"unknown role {', '.join(unknown)}")
        for p in n.paths:
            parts = (p if "*" in p else p.removesuffix("/")).split("/")
            if "?" in p or "[" in p:
                why.append(f"path {p!r}: ? and [ are not supported, only *")
            elif "\\" in p or {"", ".", ".."} & set(parts):  # it can match no repo path, so the node would go missing
                why.append(f"path {p!r} is not relative to the repo root")
        for link in n.links:
            if len(link) != 2 or link[0] not in RELATIONS:
                why.append(f"bad link {' '.join(link)!r}")
            elif link[1] not in ids:
                why.append(f"links to {link[1]}, which does not exist")
        if n.supersedes and n.supersedes not in ids:
            why.append(f"supersedes {n.supersedes}, which does not exist")
        why += [f"supersedes {i}, whose status is {ids[i].status}, not superseded" for i in n.replaces
                if i in ids and ids[i].status != "superseded"]
        found += [f"{n.file}: {w}" for w in why]
    graph = {n.id: n.replaces for n in store.nodes}
    while True:
        try:
            graphlib.TopologicalSorter(graph).prepare()
            return found
        except graphlib.CycleError as e:  # it names one cycle: cut that one and look for the next
            cycle = e.args[1][::-1]  # each node, then the one it supersedes
            found.append(f"supersedes cycle: {', '.join(cycle)}")
            graph.update(dict.fromkeys(cycle, ()))
