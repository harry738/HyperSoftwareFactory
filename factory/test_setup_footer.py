"""The onboarding PR that `factory setup` opens ends with the HSF footer (HSF <identity> · policy <id>), like
every PR body and comment the engine posts.

Run from anywhere: python factory/test_setup_footer.py
"""

import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent / "bin"))
import proc
import setup
from test_setup import make_repo_with_onboarding_branch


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

        def fake_gh(_repo, *args):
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
    test_onboarding_pr_body_ends_with_footer()
    print("ok")
