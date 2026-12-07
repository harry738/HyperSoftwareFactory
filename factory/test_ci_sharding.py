"""Unit tests for 4-way CI sharding of factory/test_run.py, scripts/test.sh,
and the fail-closed summary gates in .github/workflows/tests.yml.

Stdlib-only, plain assert, fast (no end-to-end test_run.py execution).
Run from anywhere: python factory/test_ci_sharding.py
"""

import ast
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEST_RUN = ROOT / "factory" / "test_run.py"
TEST_SH = ROOT / "scripts" / "test.sh"
WORKFLOW = ROOT / ".github" / "workflows" / "tests.yml"

sys.path.insert(0, str(ROOT / "factory" / "bin"))
import proc  # noqa: E402


def run_test_run(*args, env=None):
    merged = os.environ.copy()
    for k in ("FACTORY_TEST_PART", "FACTORY_TEST_SHARD", "FACTORY_TEST_SHARDS",
              "FACTORY_TEST_ONLY", "FACTORY_TEST_LIST_OUT"):
        merged.pop(k, None)
    if env:
        merged.update(env)
    return subprocess.run(
        [sys.executable, str(TEST_RUN), *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env=merged,
        stdin=subprocess.DEVNULL,
    )


def run_test_sh(*args, env=None):
    merged = os.environ.copy()
    for k in ("FACTORY_TEST_PART", "FACTORY_TEST_SHARD", "FACTORY_TEST_SHARDS",
              "FACTORY_TEST_ONLY", "FACTORY_TEST_LIST_OUT"):
        merged.pop(k, None)
    if env:
        merged.update(env)
    return subprocess.run(
        [proc.bash(), str(TEST_SH), *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env=merged,
        stdin=subprocess.DEVNULL,
    )


def ast_test_names():
    tree = ast.parse(TEST_RUN.read_text(encoding="utf-8"))
    return [n.name for n in tree.body if isinstance(n, ast.FunctionDef) and n.name.startswith("test_")]


def test_list_matches_ast_and_partition_is_exact_disjoint_and_balanced():
    expected = ast_test_names()
    assert len(expected) >= 100, f"expected >=100 tests in test_run.py, got {len(expected)}"

    listed = run_test_run("--list")
    assert listed.returncode == 0, listed.stderr
    assert listed.stdout.splitlines() == expected

    ordered_res = run_test_run("--list-ordered")
    assert ordered_res.returncode == 0, ordered_res.stderr
    ordered = ordered_res.stdout.splitlines()
    assert ordered, "ordered prefix must be non-empty"

    for total in (1, 2, 4, 5):
        shards = []
        for idx in range(1, total + 1):
            r = run_test_run("--list-shard", f"{idx}/{total}")
            assert r.returncode == 0, (idx, total, r.stderr)
            group = r.stdout.splitlines()
            assert group, f"shard {idx}/{total} is empty"
            # Determinism: repeating returns the exact same ordered list.
            r2 = run_test_run("--list-shard", f"{idx}/{total}")
            assert r2.returncode == 0 and r2.stdout.splitlines() == group
            shards.append(group)

        # Balanced: parallel shard sizes differ by at most 1.
        sizes = [len(s) for s in shards]
        assert max(sizes) - min(sizes) <= 1, (total, sizes)

        # Pairwise intersection across ordered + all shards is empty.
        all_groups = [ordered, *shards]
        for i in range(len(all_groups)):
            for j in range(i + 1, len(all_groups)):
                overlap = set(all_groups[i]) & set(all_groups[j])
                assert not overlap, f"overlap between groups {i} and {j}: {overlap}"

        # Exact union equals all test_* functions in factory/test_run.py.
        flat = [name for g in all_groups for name in g]
        assert len(flat) == len(expected), (len(flat), len(expected))
        assert set(flat) == set(expected), (set(expected) - set(flat), set(flat) - set(expected))

        chk = run_test_run("--check-partition", str(total))
        assert chk.returncode == 0 and "coverage ok:" in chk.stdout, chk.stdout + chk.stderr


def test_check_coverage_accepts_exact_partition_and_rejects_bad_inputs():
    expected = ast_test_names()
    ordered = run_test_run("--list-ordered").stdout.splitlines()
    shards = [run_test_run("--list-shard", f"{k}/4").stdout.splitlines() for k in range(1, 5)]

    with tempfile.TemporaryDirectory(prefix="ci-sharding-") as tmp:
        d = Path(tmp)
        paths = []
        for i, grp in enumerate([ordered, *shards]):
            p = d / f"group-{i}.txt"
            p.write_text("\n".join(grp) + "\n", encoding="utf-8", newline="\n")
            paths.append(str(p))

        ok = run_test_run("--check-coverage", *paths)
        assert ok.returncode == 0 and f"coverage ok: {len(expected)} tests in 5 groups" in ok.stdout, ok.stdout + ok.stderr

        # Dropped shard must fail.
        dropped = run_test_run("--check-coverage", *paths[:-1])
        assert dropped.returncode != 0, "missing shard must fail coverage check"

        # Duplicate test across files must fail.
        dup = d / "dup.txt"
        dup.write_text(shards[0][0] + "\n", encoding="utf-8", newline="\n")
        dup_res = run_test_run("--check-coverage", *paths, str(dup))
        assert dup_res.returncode != 0 and "duplicate" in dup_res.stderr, dup_res.stdout + dup_res.stderr

        # Extra unknown test must fail.
        extra_path = d / "group-4-extra.txt"
        extra_path.write_text("\n".join([*shards[-1], "test_does_not_exist"]) + "\n", encoding="utf-8", newline="\n")
        extra_res = run_test_run("--check-coverage", *paths[:-1], str(extra_path))
        assert extra_res.returncode != 0, "unknown test name must fail coverage check"

        # Empty file must fail.
        empty = d / "empty.txt"
        empty.write_text("\n", encoding="utf-8", newline="\n")
        empty_res = run_test_run("--check-coverage", *paths, str(empty))
        assert empty_res.returncode != 0, "empty name list must fail"

        # Missing file and no args must fail.
        assert run_test_run("--check-coverage", str(d / "nope.txt")).returncode != 0
        assert run_test_run("--check-coverage").returncode != 0


def test_invalid_shard_specs_and_cli_args_fail_nonzero():
    for bad in ("0/4", "5/4", "-1/4", "1/0", "abc", "1/4/2", "1/", "/4", "1 / 4", "1.5/4", ""):
        r = run_test_run("--list-shard", bad)
        assert r.returncode != 0, f"--list-shard {bad!r} should fail"
        r2 = run_test_run("--shard", bad)
        assert r2.returncode != 0, f"--shard {bad!r} should fail"

    for bad_total in ("0", "-1", "abc", "999"):
        r = run_test_run("--check-partition", bad_total)
        assert r.returncode != 0, f"--check-partition {bad_total!r} should fail"

    assert run_test_run("--bogus").returncode != 0
    assert run_test_run(env={"FACTORY_TEST_PART": "bogus"}).returncode != 0
    assert run_test_run(env={"FACTORY_TEST_PART": "parallel", "FACTORY_TEST_SHARD": "0", "FACTORY_TEST_SHARDS": "4"}).returncode != 0
    assert run_test_run(env={"FACTORY_TEST_PART": "parallel", "FACTORY_TEST_SHARD": "5", "FACTORY_TEST_SHARDS": "4"}).returncode != 0
    assert run_test_run(env={"FACTORY_TEST_PART": "parallel"}).returncode != 0

    # scripts/test.sh rejects bad suites, bad shard specs, and conflicting env vars.
    assert run_test_sh("bogus").returncode != 0
    assert run_test_sh("engine-shard").returncode != 0
    assert run_test_sh("engine-shard", "0/4").returncode != 0
    assert run_test_sh("engine-shard", "5/4").returncode != 0
    assert run_test_sh("engine-shard", "bad").returncode != 0
    assert run_test_sh("others", env={"FACTORY_TEST_PART": "ordered"}).returncode != 0
    assert run_test_sh("all", env={"FACTORY_TEST_PART": "ordered"}).returncode != 0

    # Bash syntax check on scripts/test.sh.
    syn = subprocess.run([proc.bash(), "-n", str(TEST_SH)], cwd=ROOT, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    assert syn.returncode == 0, syn.stderr


def test_workflow_test_sh_and_test_run_shard_counts_match():
    wf = WORKFLOW.read_text(encoding="utf-8")
    sh = TEST_SH.read_text(encoding="utf-8")
    py = TEST_RUN.read_text(encoding="utf-8")

    wf_shards_m = re.search(r'^\s*FACTORY_TEST_SHARDS:\s*"?(\d+)"?\s*$', wf, re.M)
    sh_shards_m = re.search(r'^DEFAULT_ENGINE_SHARDS=(\d+)\s*$', sh, re.M)
    py_shards_m = re.search(r'^DEFAULT_SHARDS\s*=\s*(\d+)\s*$', py, re.M)
    assert wf_shards_m and sh_shards_m and py_shards_m, (wf_shards_m, sh_shards_m, py_shards_m)

    n = int(wf_shards_m.group(1))
    assert n == int(sh_shards_m.group(1)) == int(py_shards_m.group(1)) == 4, (
        wf_shards_m.group(1), sh_shards_m.group(1), py_shards_m.group(1)
    )

    # Every shard matrix in tests.yml lists exactly [1, 2, ..., n].
    matrices = re.findall(r'^\s*shard:\s*\[([^\]]+)\]', wf, re.M)
    assert len(matrices) == 2, f"expected 2 shard matrices (ubuntu + windows), got {matrices}"
    expected_list = list(range(1, n + 1))
    for raw in matrices:
        got = [int(x.strip()) for x in raw.split(",")]
        assert got == expected_list, (got, expected_list)

    # Shard display names reflect /N.
    for os_name in ("ubuntu-latest", "windows-latest"):
        assert f"name: test-run shard ({os_name}, ${{{{ matrix.shard }}}}/{n})" in wf
        assert f"name: test ({os_name})" in wf
        assert f"name: test ({os_name}, others)" in wf

    # Least privilege: no actions: write permission.
    assert "actions: write" not in wf, "workflow must not grant actions: write"
    assert re.search(r"^permissions:\n  contents: read\b", wf, re.M), "workflow must keep contents: read"


def extract_gate_script(wf_text, step_name):
    lines = wf_text.splitlines()
    step_idx = next(i for i, line in enumerate(lines) if line.strip() == f"- name: {step_name}")
    run_idx = next(i for i in range(step_idx + 1, len(lines)) if lines[i].strip() == "run: |")
    body = []
    base_indent = None
    for line in lines[run_idx + 1:]:
        if not line.strip():
            body.append("")
            continue
        indent = len(line) - len(line.lstrip())
        if base_indent is None:
            base_indent = indent
        if indent < base_indent:
            break
        body.append(line[base_indent:])
    return "\n".join(body) + "\n"


def gha_expression_problems(wf_text):
    """Static ratchet for GitHub Actions expression contexts that pass YAML parsing
    but fail GitHub Actions workflow validation at parse time."""
    problems = []
    status_fn = re.compile(r"\b(?:always|success|failure|cancelled)\s*\(")
    in_jobs = False
    in_steps = False
    in_block_scalar = False
    block_indent = 0
    current_job = None
    job_needs = {}

    for lineno, line in enumerate(wf_text.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        if in_block_scalar:
            if indent > block_indent:
                continue
            in_block_scalar = False

        if indent == 0:
            in_jobs = stripped == "jobs:"
            in_steps = False
            current_job = None
        elif in_jobs and indent == 2 and stripped.endswith(":"):
            current_job = stripped[:-1]
            in_steps = False
            job_needs[current_job] = set()
        elif in_jobs and current_job and indent == 4:
            if stripped == "steps:":
                in_steps = True
            else:
                in_steps = False
                m_needs = re.match(r"^needs:\s*(.+)$", stripped)
                if m_needs:
                    raw = m_needs.group(1).strip().strip("[]")
                    job_needs[current_job] = {x.strip() for x in raw.split(",") if x.strip()}

        if stripped.endswith(": |") or stripped.endswith(": >") or stripped.endswith(": |-"):
            in_block_scalar = True
            block_indent = indent

        if line.count("${{") != line.count("}}"):
            problems.append(f"L{lineno}: unbalanced ${{{{ / }}}} expression")

        exprs = re.findall(r"\$\{\{(.*?)\}\}", line)
        if not exprs:
            continue

        is_if_line = bool(re.match(r"^(?:-\s+)?if:\s", stripped))
        for expr in exprs:
            if status_fn.search(expr) and not is_if_line:
                problems.append(f"L{lineno}: status function outside if: ({expr.strip()})")
            if in_jobs and current_job and not in_steps:
                if re.match(r"^(name|if|runs-on|strategy|timeout-minutes):", stripped) or indent >= 6:
                    if re.search(r"\benv\.", expr):
                        problems.append(f"L{lineno}: disallowed env.* in job-level key ({stripped})")
                    if re.search(r"\bsteps\.", expr) and not stripped.startswith("docs_only:"):
                        # steps.* is only allowed under job outputs:
                        if indent == 4:
                            problems.append(f"L{lineno}: disallowed steps.* in job-level key ({stripped})")
            for dep in re.findall(r"\bneeds\.([A-Za-z0-9_-]+)\b", expr):
                if current_job and dep not in job_needs.get(current_job, set()):
                    problems.append(f"L{lineno}: needs.{dep} not declared in {current_job}.needs")
    return problems


def test_workflow_uses_only_valid_gha_expression_contexts():
    wf = WORKFLOW.read_text(encoding="utf-8")
    assert gha_expression_problems(wf) == [], gha_expression_problems(wf)

    # Ratchet fail-then-pass proof: catch status functions in env: and env.* in job-level name:/if:.
    bad_status = "jobs:\n  t:\n    steps:\n      - env:\n          CANCELLED: ${{ cancelled() }}\n"
    assert any("status function outside if:" in p for p in gha_expression_problems(bad_status)), bad_status

    bad_env_name = "jobs:\n  t:\n    name: shard (${{ env.FACTORY_TEST_SHARDS }})\n"
    assert any("disallowed env.*" in p for p in gha_expression_problems(bad_env_name)), bad_env_name

    bad_env_if = "jobs:\n  t:\n    if: ${{ env.FOO == '1' }}\n"
    assert any("disallowed env.*" in p for p in gha_expression_problems(bad_env_if)), bad_env_if

    bad_needs = "jobs:\n  t:\n    needs: [a]\n    steps:\n      - env:\n          X: ${{ needs.b.result }}\n"
    assert any("needs.b not declared" in p for p in gha_expression_problems(bad_needs)), bad_needs


def test_summary_gate_is_strictly_fail_closed():
    wf = WORKFLOW.read_text(encoding="utf-8")
    bash = proc.bash()

    # Both summary jobs fail closed on workflow cancellation via a dedicated if: ${{ cancelled() }} step.
    assert wf.count("- name: Fail if the workflow was cancelled") == 2
    assert wf.count("if: ${{ cancelled() }}") == 2

    for step_name in ("Require every Ubuntu leg to have passed", "Require every Windows leg to have passed"):
        script = extract_gate_script(wf, step_name)
        cases = [
            # (label, env, expect_ok, expect_skip_coverage)
            ("pr-code-all-success", dict(EVENT_NAME="pull_request", CHANGES="success", DOCS_ONLY="false",
                                         ORDERED="success", SHARDS="success", OTHER="success"), True, "false"),
            ("push-main-all-success", dict(EVENT_NAME="push", CHANGES="success", DOCS_ONLY="",
                                           ORDERED="success", SHARDS="success", OTHER="success"), True, "false"),
            ("pr-changes-failed-all-success", dict(EVENT_NAME="pull_request", CHANGES="failure", DOCS_ONLY="",
                                                   ORDERED="success", SHARDS="success", OTHER="success"), True, "false"),
            ("pr-docs-only-skipped", dict(EVENT_NAME="pull_request", CHANGES="success", DOCS_ONLY="true",
                                          ORDERED="skipped", SHARDS="skipped", OTHER="skipped"), True, "true"),
            # Fail-closed cases:
            ("pr-code-shard-failed", dict(EVENT_NAME="pull_request", CHANGES="success", DOCS_ONLY="false",
                                          ORDERED="success", SHARDS="failure", OTHER="success"), False, None),
            ("pr-code-shard-cancelled", dict(EVENT_NAME="pull_request", CHANGES="success", DOCS_ONLY="false",
                                             ORDERED="success", SHARDS="cancelled", OTHER="success"), False, None),
            ("pr-code-shard-skipped", dict(EVENT_NAME="pull_request", CHANGES="success", DOCS_ONLY="false",
                                           ORDERED="success", SHARDS="skipped", OTHER="success"), False, None),
            ("pr-code-ordered-skipped", dict(EVENT_NAME="pull_request", CHANGES="success", DOCS_ONLY="false",
                                             ORDERED="skipped", SHARDS="success", OTHER="success"), False, None),
            ("pr-code-other-failed", dict(EVENT_NAME="pull_request", CHANGES="success", DOCS_ONLY="false",
                                          ORDERED="success", SHARDS="success", OTHER="failure"), False, None),
            ("pr-code-other-skipped", dict(EVENT_NAME="pull_request", CHANGES="success", DOCS_ONLY="false",
                                           ORDERED="success", SHARDS="success", OTHER="skipped"), False, None),
            ("pr-docs-shard-cancelled", dict(EVENT_NAME="pull_request", CHANGES="success", DOCS_ONLY="true",
                                             ORDERED="skipped", SHARDS="cancelled", OTHER="skipped"), False, None),
            ("push-main-never-skips", dict(EVENT_NAME="push", CHANGES="success", DOCS_ONLY="true",
                                           ORDERED="skipped", SHARDS="skipped", OTHER="skipped"), False, None),
            ("pr-changes-failed-never-skips", dict(EVENT_NAME="pull_request", CHANGES="failure", DOCS_ONLY="true",
                                                   ORDERED="skipped", SHARDS="skipped", OTHER="skipped"), False, None),
        ]
        with tempfile.TemporaryDirectory(prefix="ci-gate-") as tmp:
            for label, env_vars, expect_ok, expect_skip in cases:
                out_file = Path(tmp) / f"{label}.out"
                out_file.write_text("", encoding="utf-8")
                res = subprocess.run(
                    [bash, "-c", script],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    env={**os.environ, **env_vars, "GITHUB_OUTPUT": str(out_file)},
                    stdin=subprocess.DEVNULL,
                )
                if expect_ok:
                    assert res.returncode == 0, f"{step_name} / {label}: {res.stdout}\n{res.stderr}"
                    out_text = out_file.read_text(encoding="utf-8")
                    assert f"skip_coverage={expect_skip}" in out_text, (label, out_text)
                else:
                    assert res.returncode != 0, f"{step_name} / {label} unexpectedly passed: {res.stdout}"


def test_is_docs_treats_changelog_fragments_as_code():
    wf = WORKFLOW.read_text(encoding="utf-8")
    lines = wf.splitlines()
    start = next(i for i, line in enumerate(lines) if line.strip() == "is_docs() {")
    indent = lines[start][:len(lines[start]) - len(lines[start].lstrip())]
    end = next(i for i in range(start + 1, len(lines)) if lines[i] == indent + "}")
    func = "\n".join(lines[start:end + 1]) + "\n"
    script = func + 'for p in "$@"; do if is_docs "$p"; then echo "$p docs"; else echo "$p code"; fi; done\n'
    out = subprocess.run(
        [proc.bash(), "-c", script, "is_docs", "changelog.d/i305.md", "CHANGELOG.md", "README.md", "docs/guide.md"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.splitlines() == [
        "changelog.d/i305.md code",
        "CHANGELOG.md code",
        "README.md docs",
        "docs/guide.md docs",
    ], out.stdout


def test_lf_line_endings_on_owned_files():
    # .gitattributes enforces LF on factory/** and *.sh on every OS.
    for path in (TEST_RUN, Path(__file__).resolve(), TEST_SH):
        raw = path.read_bytes()
        assert b"\r\n" not in raw, f"CRLF found in {path}"


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"ok  {name}", flush=True)
    print("all passed")
