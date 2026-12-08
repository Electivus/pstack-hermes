"""Tests for the verify helper, .agents/skills/verify-pstack-hermes/scripts/pstack-verify.

The helper reads Hermes's CLI output, and three shapes of that output each gave it a false result in a real
run: a plugins table that cut the version, output that outlasted a `grep -q` under pipefail, and a sibling
profile whose name starts with the verify profile's. fake_hermes.py reproduces each shape.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from support import ROOT, Git

HELPER = ROOT / ".agents" / "skills" / "verify-pstack-hermes" / "scripts" / "pstack-verify"
FAKE = Path(__file__).resolve().parent / "fake_hermes.py"
PROFILE = "pstackverify-t"
VERSION = "0.15.51+hermes.1"
PSTACK = ["enabled", "user", VERSION, "pstack"]
LONG_SOURCE = ["enabled", "git https://github.com/NousResearch/hermes-labs-plugins", "0.4.0", "advanced-delegation"]


@unittest.skipUnless(shutil.which("bash"), "pstack-verify is a bash script")
class VerifyHelper(unittest.TestCase):
    def setUp(self):
        tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, tmp)
        self.checkout = tmp / "checkout"
        self.checkout.mkdir()
        (self.checkout / "plugin.yaml").write_text(f'name: pstack\nversion: "{VERSION}"\n', encoding="utf-8")
        (self.checkout / "__init__.py").write_text("", encoding="utf-8")
        git = Git(tmp)
        git(self.checkout, "init", "-q")
        git(self.checkout, "add", "-A")
        git(self.checkout, "commit", "-qm", "checkout")
        bin_dir = tmp / "bin"
        bin_dir.mkdir()
        hermes = bin_dir / "hermes"
        hermes.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n', encoding="utf-8")
        hermes.chmod(0o755)
        self.home = tmp / "profiles"
        self.state = tmp / "state.json"
        self.env = {**git.env, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
                    "PSTACK_VERIFY_PROFILE": PROFILE, "FAKE_HERMES_STATE": str(self.state)}

    def hermes_has(self, profiles: list[str], plugins: list[list[str]], long: tuple[str, ...] = ()) -> None:
        for name in profiles:
            (self.home / name).mkdir(parents=True)
            (self.home / name / "config.yaml").write_text("{}\n", encoding="utf-8")
        self.state.write_text(json.dumps({"home": str(self.home), "profiles": profiles, "plugins": plugins,
                                          "long": list(long)}), encoding="utf-8")

    def helper(self, command: str) -> subprocess.CompletedProcess:
        return subprocess.run(["bash", str(HELPER), command], cwd=self.checkout, env=self.env,
                              capture_output=True, text=True, timeout=120)

    def up(self) -> None:
        run = self.helper("up")
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def doctor(self) -> tuple[int, list[str]]:
        run = self.helper("doctor")
        return run.returncode, [line for line in run.stdout.splitlines() if line.startswith("FAIL")]

    def test_doctor_reads_the_version_a_plugins_table_would_cut(self):
        self.hermes_has([PROFILE], [LONG_SOURCE, PSTACK])
        self.up()
        self.assertEqual(self.doctor(), (0, []))

    def test_up_reuses_the_profile_when_the_profile_list_outlasts_its_reader(self):
        self.hermes_has([PROFILE], [PSTACK], long=("profile list",))
        self.up()
        self.assertEqual(json.loads(self.state.read_text(encoding="utf-8"))["profiles"], [PROFILE])

    def test_doctor_finds_credentials_when_the_auth_list_outlasts_its_reader(self):
        self.hermes_has([PROFILE], [PSTACK], long=("auth list",))
        self.up()
        self.assertEqual(self.doctor(), (0, []))

    def test_a_profile_named_like_the_start_of_another_is_its_own_profile(self):
        self.hermes_has([PROFILE + "-a"], [PSTACK])
        self.assertEqual(self.doctor(), (1, [f"FAIL profile '{PROFILE}' does not exist (run: pstack-verify up)"]))
        self.up()
        self.assertEqual(json.loads(self.state.read_text(encoding="utf-8"))["profiles"], [PROFILE + "-a", PROFILE])
        self.assertEqual(self.doctor(), (0, []))


if __name__ == "__main__":
    unittest.main()
