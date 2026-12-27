"""The checks of a project's `watch` block (RM-062), for proc.py to call. Nothing calls them yet.

  watch_problem(project, central)     why the watch block of a project's config.json, or the central deploy_limits, is
                                      invalid, naming the setting, or None. A missing watch block is valid: no watch

`project` and `central` are the two config.json files as objects. Nothing here reads a file, runs a command or uses the
network. It must not import proc.py, which will import it.

Central `deploy_limits` only tighten: each has a direction, and a project value on its loose side is refused. A limit the
centre leaves out has a default, so a missing one is never "no limit". Design: reference/design/rm016-release.md, 4.2.
"""

# Each central limit: its default, and the lowest and highest value that it, and the project's setting, may have. A
# project's value must be at or above a min_ limit, and at or below a max_ one.
LIMITS = {
    "max_ci_minutes": (120, 10, 240),
}


def _whole(value, low, high):
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def _text(value, longest):
    """Whether value is 1 to `longest` printable characters. A control character or half a surrogate pair is not."""
    return isinstance(value, str) and 1 <= len(value) <= longest and value.isprintable()


def _keys(where, block, required, optional=()):
    """Why block is not an object with every required key and no unknown one, or None."""
    if not isinstance(block, dict):
        return f"{where}: give it as an object"
    if unknown := sorted(set(block) - {*required, *optional}):
        return f"{where}.{unknown[0]}: unknown setting; {where} may set {', '.join((*required, *optional))}"
    if missing := [key for key in required if key not in block]:
        return f"{where}.{missing[0]}: not set"
    return None


def _limits(central):
    """(the limits in force, None), or (None, why the central deploy_limits are invalid)."""
    given = central.get("deploy_limits", {})
    if why := _keys("central deploy_limits", given, (), LIMITS):
        return None, why
    for key, value in given.items():
        _, low, high = LIMITS[key]
        if not _whole(value, low, high):
            return None, f"central deploy_limits.{key}: give it as a whole number from {low} to {high}"
    return {key: given.get(key, default) for key, (default, _, _) in LIMITS.items()}, None


def _number(where, value, limit, limits):
    """Why a project's number is out of its range, or on the loose side of its central limit, or None."""
    _, low, high = LIMITS[limit]
    if not _whole(value, low, high):
        return f"{where}: give it as a whole number from {low} to {high}"
    if value > limits[limit]:
        return f"{where}: {value} is above the central limit of {limits[limit]} (deploy_limits.{limit})"
    return None


def watch_problem(project, central):
    limits, why = _limits(central)
    if why or "watch" not in project:
        return why
    watch = project["watch"]
    if why := _keys("watch", watch, ("required_checks", "ci_minutes")):
        return why
    names = watch["required_checks"]
    if not (isinstance(names, list) and 1 <= len(names) <= 20 and all(_text(n, 100) and n == n.strip() for n in names)):
        return ("watch.required_checks: give it as a list of 1 to 20 check names, each 1 to 100 printable characters "
                "with no space at either end")
    return _number("watch.ci_minutes", watch["ci_minutes"], "max_ci_minutes", limits)
