"""The `deps` readiness row (RM-013, slice 4): dependency manifests not covered by sensitive_paths.

Run from anywhere: python factory/test_deps_row.py
"""

import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent / "bin"))
import setup


def tree(root, *paths):
    for p in paths:
        (root / p).parent.mkdir(parents=True, exist_ok=True)
        (root / p).write_text("x\n", encoding="utf-8")
    return root


def test_uncovered_manifest_is_named_and_covered_one_is_not():
    with tempfile.TemporaryDirectory(prefix="deps-row-") as d:
        repo = tree(Path(d), "requirements.txt", "package.json")
        r = setup.deps_row(repo, {"sensitive_paths": ["*package.json"]})
        assert r["id"] == "deps" and r["ok"] is False, r
        assert "requirements.txt" in r["fix"] and "package.json" not in r["fix"], r
        assert "*requirements*.txt" in r["fix"] and "security reviewer" in r["fix"], r
        r = setup.deps_row(repo, {"sensitive_paths": ["*package.json", "*requirements*.txt"]})
        assert r["ok"] is True and r["fix"] == "", r


def test_nested_manifest_by_posix_path_and_pruned_dirs_ignored():
    with tempfile.TemporaryDirectory(prefix="deps-row-") as d:
        repo = tree(Path(d), "services/api/go.mod", "node_modules/x/package.json", ".git/Cargo.toml",
                    "a/.venv/pyproject.toml", "vendor/Gemfile")
        r = setup.deps_row(repo, {"sensitive_paths": []})
        assert not r["ok"] and "services/api/go.mod" in r["fix"] and "*go.mod" in r["fix"], r
        for gone in ("package.json", "Cargo.toml", "pyproject.toml", "Gemfile"):
            assert gone not in r["fix"], (gone, r)
        assert setup.deps_row(repo, {"sensitive_paths": ["*go.mod"]})["ok"]


def test_suggested_patterns_are_sorted_and_one_per_file_name():
    with tempfile.TemporaryDirectory(prefix="deps-row-") as d:
        repo = tree(Path(d), "go.mod", "b/go.mod", "requirements-dev.txt", "Cargo.lock")
        fix = setup.deps_row(repo, {})["fix"]
        assert fix.count("*go.mod") == 1, fix
        assert fix.index("*Cargo.lock") < fix.index("*go.mod") < fix.index("*requirements*.txt"), fix


def test_no_manifests_is_ok_and_says_none_found():
    with tempfile.TemporaryDirectory(prefix="deps-row-") as d:
        repo = tree(Path(d), "README.md", "src/main.py")
        r = setup.deps_row(repo, {"sensitive_paths": ["*package.json"]})
        assert r["ok"] is True and r["fix"] == "" and "none found" in r["what"], r


def test_missing_or_null_sensitive_paths_is_empty_and_never_crashes():
    with tempfile.TemporaryDirectory(prefix="deps-row-") as d:
        repo = tree(Path(d), "package.json")
        for config in ({}, {"sensitive_paths": None}):
            r = setup.deps_row(repo, config)
            assert r["ok"] is False and "package.json" in r["fix"], r


def test_rows_include_one_deps_row_with_no_change():
    with tempfile.TemporaryDirectory(prefix="deps-row-") as d:
        repo = tree(Path(d) / "repo", "requirements.txt")
        conf = Path(d) / "alpha"
        conf.mkdir()
        (conf / "checks.sh").write_text("#!/bin/sh\ntrue\n", encoding="utf-8")
        config = {"base_branch": "main", "labels": {"queue": "factory"}}
        with patch.object(setup, "gh", return_value=(False, "", "gh: Not Found (HTTP 404)")):  # as test_adr_row.py
            out = setup.rows(repo, conf, config, [])
        deps = [r for r in out if r["id"] == "deps"]
        assert len(deps) == 1 and deps[0]["change"] == "" and not deps[0]["ok"], deps


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
