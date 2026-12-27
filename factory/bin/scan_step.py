"""The scans step of the gate (RM-011, design reference/design/rm090-assurance.md section 5.4). Nothing calls it yet.

  COMMANDS                 {"candidate" or "base": {report name: command}}: the only commands a scan container runs. Each
                           writes /out/<report name>.json. The exit codes and reports are those scan.py reads
  container(project, job, command, db, image, limits, volume, docker)
                           the `docker run` arguments of one scan, for factory/bin/launcher. ValueError for a command
                           that is not one of COMMANDS, an image without its digest or a name that is not a plain one

A scan container reads the branch's files, so it gets nothing else: no network, no login, no project configuration but
the semgrep rules, and one writable folder, /out. Its mounts, all from the project's part of the work volume:

  /work     runs/<job>/gate/scan          candidate/, base/ and range.patch, which the engine wrote from its own clone
  /out      runs/<job>/scan/out           empty at the start of each run, writable
  /engine   runs/<job>/scan/in/engine     a copy of factory/scan: the scanners' configuration (secrets and deps)
  /rules    runs/<job>/scan/in/rules      a copy of the project's semgrep/ folder (sast)
  /osv      caches/osv/<version>          one version of the vulnerability database (deps)
"""

import re
import secrets
from pathlib import Path

import proc
import scan

ENGINE = Path(__file__).resolve().parents[1] / "scan"
TREES, RUN, OSV = "runs/{}/gate/scan", "runs/{}/scan", "caches/osv"  # in <home>/work/<project>; {}: the job

GITLEAKS = ("gitleaks", "detect", "--no-git", "--no-banner", "--redact", "--ignore-gitleaks-allow", "--exit-code", "3",
            "--config", "/engine/gitleaks.toml", "--gitleaks-ignore-path", "/engine/empty", "--report-format", "json")
# --offline: no call analysis (it runs build tools) and no lookup on the network. --no-ignore: a .gitignore hides nothing
OSV_SCANNER = "exec osv-scanner scan source --offline --no-ignore --config /engine/osv-scanner.toml --format json"
# By default semgrep skips a file over 1 MB, or one its rules are slow on. A run that never ends is the engine's to stop
SEMGREP = ("semgrep", "scan", "--metrics=off", "--disable-version-check", "--disable-nosem", "--no-git-ignore",
           "--max-target-bytes=0", "--timeout=0", "--config", "/rules", "--json")


def commands(tree):
    at = f"{scan.WORK}/{tree}"
    return {"secrets": [*GITLEAKS, "--source", at, "--report-path", "/out/secrets.json"],
            "deps": ["sh", "-c", f"{OSV_SCANNER} --recursive {at} > /out/deps.json"],
            "sast": [*SEMGREP, "--output", "/out/sast.json", at]}


COMMANDS = {"base": commands("base"), "candidate": {
    **commands("candidate"),
    scan.RANGE: [*GITLEAKS, "--source", f"{scan.WORK}/range.patch", "--report-path", f"/out/{scan.RANGE}.json"]}}

# By digest: a tag may name another image tomorrow, and the cached base results are only good for the image they came from
IMAGE = re.compile(r"(?:[A-Za-z0-9][A-Za-z0-9._:/-]*@)?sha256:[0-9a-f]{64}")


def plain(name):
    """A plain folder name, so that it neither leaves its folder nor adds an option to a mount."""
    return isinstance(name, str) and re.fullmatch(proc.PROJECT_NAME, name) is not None


def container(project, job, command, db, image, limits, volume, docker=("docker",)):
    """db: the version of the vulnerability database, for a deps command only. limits: as proc.containers gives them."""
    kind = next((name for tree in COMMANDS.values() for name, fixed in tree.items() if fixed == command), None)
    if kind is None:
        raise ValueError("a scan runs only the engine's own commands")
    if not plain(project) or not plain(job):
        raise ValueError(f"the project and the job must be plain folder names, not {project!r} and {job!r}")
    if not isinstance(image, str) or not IMAGE.fullmatch(image):
        raise ValueError(f"the scanner image must be named by its digest, not {image!r}")
    if not plain(db) if kind == "deps" else db is not None:
        raise ValueError(f"a deps scan takes one database version, and no other scan takes any, not {db!r}")

    def mount(target, subpath, readonly=True):  # volume-nocopy: as in the launcher
        return ["--mount", f"type=volume,src={volume},dst={target},volume-subpath={project}/{subpath},volume-nocopy"
                + (",readonly" if readonly else "")]

    run = RUN.format(job)
    return [*docker, "run", "--rm", "--name", f"factory-{project}-{job}-scan-{secrets.token_hex(4)}",
            "--label", f"factory.project={project}", "--label", f"factory.job={job}", "--label", "factory.role=scan",
            "--label", f"factory.volume={volume}",
            "--network", "none", "--user", "10001:10001", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges:true", "--read-only", "--tmpfs", "/tmp:exec,mode=1777", "--init",
            "--cpus", str(limits["cpus"]), "--memory", f"{limits['memory_mb']}m",
            "--memory-swap", f"{limits['memory_mb']}m", "--pids-limit", str(limits["pids"]),
            *mount("/work", TREES.format(job)), *mount("/out", f"{run}/out", False),
            *(mount("/rules", f"{run}/in/rules") if kind == "sast" else mount("/engine", f"{run}/in/engine")),
            *([*mount("/osv", f"{OSV}/{db}"), "-e", "OSV_SCANNER_LOCAL_DB_CACHE_DIRECTORY=/osv"] if kind == "deps" else []),
            "-e", "HOME=/tmp",  # the root is read-only, and semgrep writes its settings to the home folder
            "--workdir", scan.WORK, "--entrypoint", command[0], image, *command[1:]]
