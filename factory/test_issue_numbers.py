"""Every test in factory/test_run.py queues its own fake issue numbers (RM-001, test hygiene).

The tests share one stand-in GitHub and one job folder, so two tests that label the same issue
number see each other's job. This reads test_run.py without running it, finds the numbers each
test passes to label() (directly, through a helper such as run_to_a_merge(n), or as `n = 64`), and
fails naming the tests that share one.

Run from anywhere: python factory/test_issue_numbers.py
"""

import ast
from pathlib import Path

RUN = Path(__file__).with_name("test_run.py")

# Numbers these tests share on purpose: each one takes the label off again and makes no job for it.
SHARED = {70: {"test_a_dirty_checkout_stops_the_run_and_is_left_as_it_was", "test_a_checkout_git_cannot_read_stops_the_run",
               "test_a_detached_checkout_stops_the_run_and_is_left_as_it_was",
               "test_a_checkout_that_cannot_fetch_stops_the_run",
               "test_a_checkout_on_another_branch_stops_the_run_and_is_left_as_it_was",
               "test_a_diverged_checkout_stops_the_run_and_is_left_as_it_was"}}


def _walk_scope(node):
    """Walk AST nodes in the same function/scope without descending into nested defs or classes."""
    for child in ast.iter_child_nodes(node):
        yield child
        if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            yield from _walk_scope(child)


def _assigned_targets(node):
    """Yield (var_name, value_or_None) for every assignment, loop, or walrus target in node."""
    for child in _walk_scope(node):
        if isinstance(child, ast.Assign):
            for t in child.targets:
                for sub in ast.walk(t):
                    if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store):
                        yield sub.id, child.value if len(child.targets) == 1 and sub is t else None
        elif isinstance(child, ast.AugAssign) and isinstance(child.target, ast.Name):
            yield child.target.id, None
        elif isinstance(child, ast.AnnAssign) and isinstance(child.target, ast.Name):
            yield child.target.id, child.value
        elif isinstance(child, ast.For):
            for sub in ast.walk(child.target):
                if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store):
                    yield sub.id, None
        elif isinstance(child, ast.NamedExpr):
            yield child.target.id, None


def _single_int_names(node):
    """Map var -> int for variables assigned a constant int exactly once in node; reassigned vars are excluded."""
    counts, values = {}, {}
    for name, val in _assigned_targets(node):
        counts[name] = counts.get(name, 0) + 1
        if isinstance(val, ast.Constant) and type(val.value) is int:
            values[name] = val.value
        else:
            values.pop(name, None)
    return {name: val for name, val in values.items() if counts.get(name) == 1}


def labellers(tree):
    """Return (param_map, fixed_map, unreadable) for all helpers reaching label() directly or transitively."""
    param_map = {"label": [(0, "n")]}
    fixed_map = {"label": set()}
    unreadable = set()
    defs = [d for d in ast.walk(tree) if isinstance(d, ast.FunctionDef) and not d.name.startswith("test_")]
    local_names = {d.name: _single_int_names(d) for d in defs}
    while True:
        changed = False
        for d in defs:
            params = [a.arg for a in d.args.args]
            p_set = param_map.setdefault(d.name, [])
            f_set = fixed_map.setdefault(d.name, set())
            known = {k for k, ps in param_map.items() if ps or fixed_map.get(k) or k in unreadable}
            for call in _walk_scope(d):
                if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id in known):
                    continue
                callee = call.func.id
                if callee in unreadable and d.name not in unreadable:
                    unreadable.add(d.name)
                    changed = True
                for num in fixed_map.get(callee, ()):
                    if num not in f_set:
                        f_set.add(num)
                        changed = True
                for i, pname in param_map.get(callee, ()):
                    arg = call.args[i] if len(call.args) > i else next(
                        (k.value for k in call.keywords if k.arg == pname), None)
                    if isinstance(arg, ast.Constant) and type(arg.value) is int:
                        if arg.value not in f_set:
                            f_set.add(arg.value)
                            changed = True
                    elif isinstance(arg, ast.Name) and arg.id in params:
                        entry = (params.index(arg.id), arg.id)
                        if entry not in p_set:
                            p_set.append(entry)
                            changed = True
                    elif isinstance(arg, ast.Name) and arg.id in local_names[d.name]:
                        num = local_names[d.name][arg.id]
                        if num not in f_set:
                            f_set.add(num)
                            changed = True
                    elif d.name not in unreadable:
                        unreadable.add(d.name)
                        changed = True
        if not changed:
            return ({k: v for k, v in param_map.items() if v or fixed_map.get(k) or k in unreadable},
                    fixed_map, unreadable)


def calls(node, param_map, skip=()):
    """(call, callee, has_param, arg_or_None) for each call to a labeller under node, not descending into skipped defs."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.FunctionDef) and child.name in skip:
            continue
        if isinstance(child, ast.Call) and isinstance(child.func, ast.Name) and child.func.id in param_map:
            callee = child.func.id
            if not param_map[callee]:
                yield child, callee, False, None
            for i, name in param_map[callee]:
                arg = child.args[i] if len(child.args) > i else next(
                    (k.value for k in child.keywords if k.arg == name), None)
                yield child, callee, True, arg
        yield from calls(child, param_map, skip)


def numbers_per_test(source):
    """Test name -> set of issue numbers it labels; raises on an argument it cannot read or a reassigned variable."""
    tree = ast.parse(source)
    param_map, fixed_map, unreadable = labellers(tree)
    out = {}
    for test in tree.body:
        if not (isinstance(test, ast.FunctionDef) and test.name.startswith("test_")):
            continue
        names = _single_int_names(test)
        for call, callee, has_param, arg in calls(test, param_map, skip=param_map):
            if callee in unreadable:
                raise AssertionError(f"{test.name} line {call.lineno}: helper {callee}() has an unreadable issue number")
            if fixed_map.get(callee):
                out.setdefault(test.name, set()).update(fixed_map[callee])
            if not has_param:
                continue
            if isinstance(arg, ast.Constant) and type(arg.value) is int:
                out.setdefault(test.name, set()).add(arg.value)
            elif isinstance(arg, ast.Name) and arg.id in names:
                out.setdefault(test.name, set()).add(names[arg.id])
            else:
                raise AssertionError(
                    f"{test.name} line {call.lineno}: cannot read the issue number; use a literal or single-assignment `n = <int>`")
    return out


def clashes(per_test):
    """Issue number -> sorted tests that label it, where more than one does and SHARED does not allow it."""
    users = {}
    for test, numbers in per_test.items():
        for n in numbers:
            users.setdefault(n, set()).add(test)
    return {n: sorted(t) for n, t in users.items() if len(t) > 1 and not t <= SHARED.get(n, set())}


def test_no_two_tests_in_test_run_label_the_same_issue():
    found = clashes(numbers_per_test(RUN.read_text(encoding="utf-8")))
    assert not found, "\n".join(f"issue {n} is labelled by {', '.join(t)}" for n, t in sorted(found.items()))


def test_a_clash_is_found_through_a_helper_and_a_variable():
    source = ("def label(n): pass\ndef run_to(n, x=1): label(n)\n"
              "def test_a():\n    run_to(605)\ndef test_b():\n    n = 605\n    label(n)\ndef test_c():\n    label(606)\n")
    assert numbers_per_test(source) == {"test_a": {605}, "test_b": {605}, "test_c": {606}}
    assert clashes(numbers_per_test(source)) == {605: ["test_a", "test_b"]}


def test_an_unreadable_number_fails_closed():
    try:
        numbers_per_test("def label(n): pass\ndef test_a():\n    label(600 + 5)\n")
    except AssertionError as e:
        assert "test_a line 3" in str(e), e
    else:
        raise AssertionError("an issue number it cannot read passed")


def test_a_helpers_fixed_label_call_is_attributed_to_every_caller():
    source = ("def label(n): pass\n"
              "def run_to(n):\n    label(n)\n    label(606)\n"
              "def helper_only():\n    label(607)\n"
              "def test_a():\n    run_to(605)\n    helper_only()\n"
              "def test_b():\n    label(606)\n"
              "def test_c():\n    helper_only()\n")
    got = numbers_per_test(source)
    assert got == {"test_a": {605, 606, 607}, "test_b": {606}, "test_c": {607}}, got
    assert clashes(got) == {606: ["test_a", "test_b"], 607: ["test_a", "test_c"]}, clashes(got)


def test_a_reassigned_issue_variable_is_refused():
    source = ("def label(n): pass\n"
              "def test_a():\n    n = 605\n    label(n)\n    n = 606\n    label(n)\n")
    try:
        numbers_per_test(source)
    except AssertionError as e:
        assert "test_a" in str(e), e
    else:
        raise AssertionError("a reassigned issue variable passed")


def test_subscript_store_using_n_as_index_does_not_mark_n_reassigned():
    source = ("def label(n): pass\n"
              "def test_a():\n    seen = {}\n    n = 605\n    seen[n] = True\n    label(n)\n")
    assert numbers_per_test(source) == {"test_a": {605}}


def test_uncalled_nested_def_in_helper_is_not_attributed_to_caller():
    source = ("def label(n): pass\n"
              "def run_to(n):\n    def unused():\n        label(606)\n    label(n)\n"
              "def test_a():\n    run_to(605)\n"
              "def test_b():\n    label(606)\n")
    got = numbers_per_test(source)
    assert got == {"test_a": {605}, "test_b": {606}}, got
    assert clashes(got) == {}


def test_kwargs_splat_to_tracked_param_fails_closed():
    source = ("def label(n): pass\n"
              "def test_a():\n    label(**{'n': 605})\n")
    try:
        numbers_per_test(source)
    except AssertionError as e:
        assert "test_a line 3" in str(e), e
    else:
        raise AssertionError("unreadable **kwargs call passed")


def test_helper_with_unreadable_or_reassigned_label_fails_closed():
    for body in (
        "def helper():\n    n = 605\n    label(n)\n    n = 606\n    label(n)\n    label(607)\n",
        "def helper():\n    label(600 + 5)\n    label(607)\n",
    ):
        source = f"def label(n): pass\n{body}def test_a():\n    helper()\n"
        try:
            numbers_per_test(source)
        except AssertionError as e:
            assert "test_a" in str(e) and "helper" in str(e), e
        else:
            raise AssertionError(f"helper with unreadable label passed:\n{body}")


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print("ok ", name)
    print("all passed")
