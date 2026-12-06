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
SHARED = {20: {"test_an_invalid_pr_policy_refuses_the_run", "test_an_unattended_merge_pins_the_commit_the_gate_passed"},
          70: {"test_a_dirty_checkout_stops_the_run_and_is_left_as_it_was", "test_a_checkout_git_cannot_read_stops_the_run",
               "test_a_detached_checkout_stops_the_run_and_is_left_as_it_was",
               "test_a_checkout_that_cannot_fetch_stops_the_run",
               "test_a_checkout_on_another_branch_stops_the_run_and_is_left_as_it_was",
               "test_a_diverged_checkout_stops_the_run_and_is_left_as_it_was"}}


def labellers(tree):
    """Function name -> (index, name) of the parameter that reaches label(), found to a fixed point."""
    found, defs = {"label": (0, "n")}, [d for d in ast.walk(tree) if isinstance(d, ast.FunctionDef)]
    while True:
        before = dict(found)
        for d in defs:
            params = [a.arg for a in d.args.args]
            for call, arg in calls(d, found):
                if isinstance(arg, ast.Name) and arg.id in params and d.name not in found:
                    found[d.name] = (params.index(arg.id), arg.id)
        if found == before:
            return found


def calls(node, found, skip=()):
    """(call, issue argument) for each call to a labeller under node, not descending into the skipped defs."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.FunctionDef) and child.name in skip:
            continue
        if isinstance(child, ast.Call) and isinstance(child.func, ast.Name) and child.func.id in found:
            i, name = found[child.func.id]
            arg = child.args[i] if len(child.args) > i else next((k.value for k in child.keywords if k.arg == name), None)
            yield child, arg
        yield from calls(child, found, skip)


def numbers_per_test(source):
    """Test name -> set of issue numbers it labels; raises on an argument it cannot read."""
    tree = ast.parse(source)
    found, out = labellers(tree), {}
    for test in tree.body:
        if not (isinstance(test, ast.FunctionDef) and test.name.startswith("test_")):
            continue
        names = {a.targets[0].id: a.value.value for a in ast.walk(test) if isinstance(a, ast.Assign)
                 and len(a.targets) == 1 and isinstance(a.targets[0], ast.Name)
                 and isinstance(a.value, ast.Constant) and type(a.value.value) is int}
        for call, arg in calls(test, found, skip=found):
            if isinstance(arg, ast.Constant) and type(arg.value) is int:
                out.setdefault(test.name, set()).add(arg.value)
            elif isinstance(arg, ast.Name) and arg.id in names:
                out.setdefault(test.name, set()).add(names[arg.id])
            else:
                raise AssertionError(f"{test.name} line {call.lineno}: cannot read the issue number; use a literal or `n = <int>`")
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


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print("ok ", name)
    print("all passed")
