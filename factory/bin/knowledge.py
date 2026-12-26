"""Project knowledge: the typed nodes an operator keeps beside a project's config.json, outside the repo, so the
branch under build cannot change them (RM-018, RM-098; reference/design/rm018-knowledge.md).

  load(conf)          the Store in <conf>/knowledge (conf is <home>/projects/<project>); KnowledgeError, naming every
                      problem, for a store that is not valid: nothing in it is skipped
  problems(store)     every validation failure of a Store, empty when it is valid; load() raises these

A node is nodes/<ID>.md: flat `key: value` lines between --- fences, then a Markdown body. Problems name files and
header fields, never a body or a local path, because a stopped job's reason is posted on its pull request.
"""

import hashlib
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
ID = re.compile(rf"({'|'.join(KINDS)})-[0-9]{{4}}")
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


@dataclass(frozen=True)
class Store:
    nodes: tuple
    refused: tuple  # why each file that gave no node was refused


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
    store = Store(tuple(nodes), tuple(refused))
    found = problems(store)
    if found:
        raise KnowledgeError(*found)
    return store


def problems(store):
    """Every validation failure of the store, naming the file and the field. Empty when it is valid."""
    found, seen = list(store.refused), {}
    ids = {n.id for n in store.nodes}
    # Exact stems, as proc's lab roles are checked: "BUILDER" must not pass on a case-insensitive disk.
    roles = {"all", *(p.stem for p in proc.AGENTS.glob("*.md"))}
    for n in store.nodes:
        why = []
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
        found += [f"{n.file}: {w}" for w in why]
    return found
