"""RM-108: the onboarding PR `factory setup` opens ends with the engine's footer, HSF <identity> · policy <id>.

Run from anywhere: python factory/test_setup_footer.py
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "bin"))
import proc
import setup
from test_setup import make_repo_with_onboarding_branch


def test_onboarding_pr_body_has_build_identity_footer():
    with tempfile.TemporaryDirectory(prefix="setup-footer-") as d:
        tmp = Path(d)
        bare, clone = tmp / "origin.git", tmp / "clone"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
        subprocess.run(["git", "clone", "-q", str(bare), str(clone)], check=True, stdout=subprocess.PIPE)
        who = ["-c", "user.name=t", "-c", "user.email=t@example.test"]
        (clone / "README.md").write_text("hello\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(clone), "add", "README.md"], check=True)
        subprocess.run(["git", "-C", str(clone), *who, "commit", "-q", "-m", "init"], check=True)
        subprocess.run(["git", "-C", str(clone), "push", "-q", "origin", "HEAD:main"], check=True)
        home = tmp / "home"
        conf = home / "projects" / "project-alpha"
        conf.mkdir(parents=True)
        config = {"base_branch": "main"}
        calls = []

        def fake_gh(repo, *args, data=None):
            calls.append(args)
            if args[:2] == ("pr", "create"):
                return True, "https://example.test/o/project-alpha/pull/1\n", ""
            return True, "[]", ""  # gh pr list: no open onboarding PR

        said = []
        with patch.object(setup, "gh", side_effect=fake_gh):
            assert setup.add_to_pr(clone, conf, config, said.append, "CONTEXT.md", "# demo\n"), said
        create = next(a for a in calls if a[:2] == ("pr", "create"))
        body = create[create.index("--body") + 1]
        policy = proc.record_policy(home, "project-alpha", config=config)  # unchanged config: same id, no new row
        assert body.endswith(f"\n\nHSF {proc.hsf()} · policy {policy}"), body
        assert proc.without_footer(body).startswith("Added by `factory setup`"), body
        assert (home / "policy-revisions.jsonl").exists()



def test_onboarding_pr_body_ends_with_footer():
    with tempfile.TemporaryDirectory(prefix="setup-footer-") as d:
        tmp = Path(d)
        _, clone, _ = make_repo_with_onboarding_branch(tmp)
        home = tmp / "home"
        conf = home / "projects" / "project-alpha"
        conf.mkdir(parents=True)
        config = {"base_branch": "main"}
        (home / "config.json").write_text("{}\n", encoding="utf-8")
        (conf / "config.json").write_text(json.dumps(config), encoding="utf-8")
        created = []

        def fake_gh(_repo, *args, data=None):
            if args[:2] == ("pr", "create"):
                created.append(args)
                return True, "https://example.test/o/demo/pull/1\n", ""
            return True, "[]", ""

        with patch.object(setup, "gh", side_effect=fake_gh):
            assert setup.add_to_pr(clone, conf, config, lambda line: None, "CONTEXT.md", "# demo\n")
        assert len(created) == 1, created
        body = created[0][created[0].index("--body") + 1]
        policy = proc.record_policy(home, "project-alpha")
        assert body.endswith(f"\n\nHSF {proc.hsf()} · policy {policy}"), body
        assert proc.without_footer(body).startswith("Added by `factory setup`"), body

if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
