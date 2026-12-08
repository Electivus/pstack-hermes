"""Tests for scripts/apply_repo_policy.py (stdlib unittest; run: python3 -m unittest discover -s tests)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "apply_repo_policy.py"
POLICY = REPO / ".github" / "repository-policy.json"

FAKE_GH = f"""#!{sys.executable}
import json, os, sys
body = sys.stdin.read() if "--input" in sys.argv else ""
with open(os.environ["FAKE_GH_LOG"], "a") as log:
    log.write(json.dumps({{"argv": sys.argv[1:], "body": body}}) + "\\n")
if sys.argv[1:4] == ["api", "-X", "GET"]:
    if sys.argv[4].startswith("repos/owner/repo/rulesets"):
        print("[]")
    else:
        print(json.dumps({{"visibility": os.environ.get("FAKE_GH_VISIBILITY", "private")}}))
"""


class ApplyRepoPolicy(unittest.TestCase):
    def run_apply(self, policy: dict, *args: str, visibility: str = "private") -> tuple[subprocess.CompletedProcess, list[dict]]:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        (root / "scripts").mkdir()
        (root / ".github").mkdir()
        (root / "bin").mkdir()
        shutil.copy(SCRIPT, root / "scripts" / "apply_repo_policy.py")
        (root / ".github" / "repository-policy.json").write_text(json.dumps(policy), encoding="utf-8")
        gh = root / "bin" / "gh"
        gh.write_text(FAKE_GH, encoding="utf-8")
        gh.chmod(0o755)
        log = root / "gh.log"
        log.touch()
        env = {**os.environ, "PATH": f"{root / 'bin'}{os.pathsep}{os.environ['PATH']}", "FAKE_GH_LOG": str(log),
               "FAKE_GH_VISIBILITY": visibility}
        proc = subprocess.run([sys.executable, str(root / "scripts" / "apply_repo_policy.py"), "owner/repo", *args],
                              capture_output=True, text=True, env=env)
        calls = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        return proc, calls

    def test_refuses_a_policy_that_sets_visibility_before_any_request(self):
        for key, value in (("visibility", "public"), ("private", False)):
            with self.subTest(key=key):
                policy = json.loads(POLICY.read_text(encoding="utf-8"))
                policy["repository"][key] = value
                proc, calls = self.run_apply(policy)
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn(key, proc.stderr)
                self.assertEqual(calls, [])

    def test_dry_run_sends_only_reads(self):
        proc, calls = self.run_apply(json.loads(POLICY.read_text(encoding="utf-8")), "--dry-run")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(calls)
        self.assertEqual({call["argv"][2] for call in calls}, {"GET"})

    def posted_targets(self, calls: list[dict]) -> list[str]:
        return [json.loads(c["body"])["target"] for c in calls
                if c["argv"][2] == "POST" and c["argv"][3].endswith("/rulesets")]

    def test_public_repository_gets_no_push_ruleset(self):
        proc, calls = self.run_apply(json.loads(POLICY.read_text(encoding="utf-8")), visibility="public")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.posted_targets(calls), ["branch", "tag"])

    def test_private_repository_still_gets_the_push_ruleset(self):
        proc, calls = self.run_apply(json.loads(POLICY.read_text(encoding="utf-8")), visibility="private")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.posted_targets(calls), ["branch", "tag", "push"])

    def test_private_vulnerability_reporting_only_in_a_public_repository(self):
        policy = json.loads(POLICY.read_text(encoding="utf-8"))
        for visibility, expected in (("public", 1), ("private", 0)):
            with self.subTest(visibility=visibility):
                _, calls = self.run_apply(policy, visibility=visibility)
                puts = [c for c in calls if c["argv"][3].endswith("/private-vulnerability-reporting")]
                self.assertEqual(len(puts), expected)

    def test_dry_run_on_a_public_repository_sends_only_reads(self):
        proc, calls = self.run_apply(json.loads(POLICY.read_text(encoding="utf-8")), "--dry-run",
                                     visibility="public")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual({call["argv"][2] for call in calls}, {"GET"})

    def test_shipped_policy_requires_check_forbidden_next_to_the_existing_checks(self):
        policy = json.loads(POLICY.read_text(encoding="utf-8"))
        branch = next(r for r in policy["rulesets"] if r["target"] == "branch")
        checks = next(r for r in branch["rules"] if r["type"] == "required_status_checks")
        contexts = [c["context"] for c in checks["parameters"]["required_status_checks"]]
        self.assertEqual(contexts, ["python", "scripts", "check-forbidden"])

    def test_shipped_policy_keeps_the_head_branch_after_a_merge(self):
        proc, calls = self.run_apply(json.loads(POLICY.read_text(encoding="utf-8")), visibility="public")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        patches = [json.loads(c["body"]) for c in calls if c["argv"][2:4] == ["PATCH", "repos/owner/repo"]]
        self.assertEqual(len(patches), 1)
        self.assertIs(patches[0]["delete_branch_on_merge"], False)


if __name__ == "__main__":
    unittest.main()
