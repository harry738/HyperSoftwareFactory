"""Job images at the CI pins (RM-080, slice 2): pins.build_args, the `ci-pins` row of `factory check`, and the
PYTHON_VERSION / NODE_VERSION build args of deploy/Dockerfile. No Docker, network or model calls: node is a stand-in
on PATH and gh and claude are names that do not exist.

Run from anywhere: python factory/test_pin_images.py
"""

import importlib.machinery
import importlib.util
import json
import os
import platform
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BIN = ROOT / "factory" / "bin"
sys.path.insert(0, str(BIN))
import pins

# The factory CLI reads these at import: a throwaway home, and gh and claude that cannot run.
HOME = Path(tempfile.mkdtemp(prefix="factory-home-"))
os.environ.update(FACTORY_HOME=str(HOME), FACTORY_GH="hsf-no-such-gh", FACTORY_CLAUDE="hsf-no-such-claude")
loader = importlib.machinery.SourceFileLoader("factory_cli", str(BIN / "factory"))
factory = importlib.util.module_from_spec(importlib.util.spec_from_loader("factory_cli", loader))
loader.exec_module(factory)

PY = ".".join(platform.python_version().split(".")[:2])  # the python these tests (and the factory) run
OTHER_PY = "3.9" if PY != "3.9" else "3.10"


def project(files):
    root = Path(tempfile.mkdtemp())
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return root


def fake_node(version):
    """A folder holding a `node` that prints version (none when version is None), to put alone on PATH."""
    folder = Path(tempfile.mkdtemp())
    if version is None:
        pass
    elif os.name == "nt":
        (folder / "node.cmd").write_text(f"@echo {version}\r\n", encoding="utf-8")
    else:
        (folder / "node").write_text(f"#!/bin/sh\necho {version}\n", encoding="utf-8")
        (folder / "node").chmod(0o755)
    return folder


def with_node(version, fn):
    saved = os.environ["PATH"]
    os.environ["PATH"] = str(fake_node(version))
    try:
        return fn()
    finally:
        os.environ["PATH"] = saved


def test_build_args_for_agreeing_exact_pins():
    root = project({".github/workflows/ci.yml": "steps:\n  - with:\n      python-version: '3.11'\n      node-version: 20.11\n",
                    ".python-version": "3.11.9\n", ".nvmrc": "v20.11.1\n", ".tool-versions": "nodejs 20.11.0\n"})
    assert pins.build_args(root) == {"PYTHON_VERSION": "3.11", "NODE_VERSION": "20.11"}, pins.build_args(root)
    assert pins.build_args(project({".nvmrc": "v22\n"})) == {"NODE_VERSION": "22"}
    assert pins.build_args(project({})) == {}


def test_build_args_skip_disagreeing_pins():
    root = project({".python-version": "3.11\n", "pyproject.toml": '[project]\nrequires-python = "3.12"\n',
                    ".nvmrc": "20\n", ".node-version": "20.11.0\n", ".tool-versions": "nodejs 20.11.0\n"})
    assert pins.build_args(root) == {}, "3.11 and 3.12 disagree, and so do node 20 and 20.11"


def test_build_args_skip_ranges():
    for files in ({"pyproject.toml": '[project]\nrequires-python = ">=3.10"\n'}, {"package.json": '{"engines": {"node": "^20"}}'},
                  {".nvmrc": "~20.1\n"}, {".nvmrc": "20.x\n"}, {".nvmrc": "*\n"}, {".nvmrc": "lts/*\n"},
                  {".github/workflows/ci.yml": "steps:\n  - with:\n      python-version: ['3.10', '3.12']\n"}):
        assert pins.build_args(project(files)) == {}, files
    # a range among exact pins spoils that tool only
    root = project({".python-version": "3.11\n", "pyproject.toml": '[project]\nrequires-python = ">=3.10"\n', ".nvmrc": "20\n"})
    assert pins.build_args(root) == {"NODE_VERSION": "20"}


CENTRAL = {"containers": {"images": ["software-factory:local", "software-factory:alpha"]}}


def row(files, config=None, node="v20.11.1"):
    return with_node(node, lambda: factory.pins_row(project(files), "alpha", CENTRAL, config or {}))


def test_row_ok_when_pins_match():
    r = row({".python-version": PY + "\n", ".nvmrc": "20\n"})
    assert r["id"] == "ci-pins" and r["ok"] is True and r["fix"] == "", r
    assert f"python {PY}" in r["what"] and "node 20" in r["what"], r
    assert row({".python-version": platform.python_version() + "\n"})["ok"] is True, "a patch-level pin matches too"


def test_row_names_the_build_command_on_a_mismatch():
    r = row({".python-version": OTHER_PY + "\n", ".nvmrc": "22\n"})
    assert r["id"] == "ci-pins" and r["ok"] is False, r
    command = (f"docker build --build-arg PYTHON_VERSION={OTHER_PY} --build-arg PYTHON_DIGEST= "
               "--build-arg NODE_VERSION=22 --build-arg NODE_DIGEST= -f deploy/Dockerfile -t software-factory:alpha .")
    assert command in r["fix"], r["fix"]
    assert "central containers.images" in r["fix"] and "project's containers.image " in r["fix"], r["fix"]
    assert "jobs run 20.11.1" in r["what"], r
    r = row({".nvmrc": "20\n"}, node=None)  # no node on PATH is a mismatch, not a crash
    assert r["ok"] is False and "jobs run none" in r["what"], r


def test_row_ok_when_nothing_is_pinned():
    r = row({".nvmrc": ">=18\n"})
    assert r == {"id": "ci-pins", "ok": True, "what": "CI pins: none", "fix": "", "change": ""}, r


def test_row_does_not_compare_another_image():
    r = row({".nvmrc": "22\n"}, {"containers": {"image": "software-factory:alpha"}})
    assert r == {"id": "ci-pins", "ok": True, "what": "image software-factory:alpha: pins not compared",
                 "fix": "", "change": ""}, r
    assert row({".nvmrc": "22\n"}, {"containers": {"image": "software-factory:local"}})["ok"] is False, "the base image is compared"


def test_readiness_rows_include_the_row():
    (HOME / "config.json").write_text(json.dumps(CENTRAL), encoding="utf-8")
    conf = HOME / "projects" / "alpha"
    conf.mkdir(parents=True)
    (conf / "config.json").write_bytes((ROOT / "factory" / "config.json").read_bytes())  # the onboarding templates
    (conf / "checks.sh").write_bytes((ROOT / "factory" / "checks.sh").read_bytes())
    repo = project({".nvmrc": "22\n"})
    rows = with_node("v20.0.0", lambda: factory.readiness_rows(repo, conf))
    found = [r for r in rows if r["id"] == "ci-pins"]
    assert len(found) == 1 and found[0]["ok"] is False and "software-factory:alpha ." in found[0]["fix"], found


def test_dockerfile_args_come_before_the_first_from():
    lines = [l.strip() for l in (ROOT / "deploy" / "Dockerfile").read_text(encoding="utf-8").splitlines()]
    first = next(i for i, l in enumerate(lines) if l.startswith("FROM "))
    args = dict(re.fullmatch(r"ARG (\w+)=(\S*)", l).groups() for l in lines[:first] if l.startswith("ARG "))
    digests = {k: args.pop(k) for k in ("PYTHON_DIGEST", "NODE_DIGEST")}
    assert args == {"PYTHON_VERSION": "3.14", "NODE_VERSION": "24"}, args
    assert all(re.fullmatch(r"@sha256:[0-9a-f]{64}", d) for d in digests.values()), digests
    froms = [l for l in lines if l.startswith("FROM ")]
    assert "FROM node:${NODE_VERSION}-bookworm-slim${NODE_DIGEST} AS node" in froms, froms
    assert "FROM python:${PYTHON_VERSION}-slim-bookworm${PYTHON_DIGEST}" in froms, froms
    expand = lambda l: re.sub(r"@sha256:[0-9a-f]{64}", "", re.sub(r"\$\{(\w+)\}", lambda m: {**args, **digests}[m[1]], l))
    assert [expand(l) for l in froms][:3] == ["FROM node:24-bookworm-slim AS node", "FROM docker:29-cli AS docker",
                                              "FROM python:3.14-slim-bookworm"], "with no build args the bases are today's"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
