"""Tests for scripts/check_forbidden.py (stdlib unittest; run: python3 -m unittest discover -s tests)."""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_forbidden.py"


class CheckForbidden(unittest.TestCase):
    def check(self, files: dict[str, bytes]) -> subprocess.CompletedProcess:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        for name, data in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        subprocess.run(["git", "add", "-A", "-f"], cwd=root, check=True)
        return subprocess.run([sys.executable, str(SCRIPT)], cwd=root, capture_output=True, text=True)

    def test_clean_tree_passes(self):
        proc = self.check({"README.md": b"x", "skills/a/SKILL.md": b"y", ".envrc.md": b"z"})
        self.assertEqual(proc.returncode, 0, proc.stdout)

    def test_each_forbidden_kind_fails_and_is_named(self):
        for name in (".env", "a/.env.local", "x/state.db", "x/s.sqlite", "x/s.sqlite3", "x/s.db-wal",
                     "x/s.db-shm", "k/cert.pem", "k/id.key", "k/b.p12", "k/b.pfx", "K/ID.KEY"):
            with self.subTest(name=name):
                proc = self.check({name: b"x"})
                self.assertEqual(proc.returncode, 1)
                self.assertIn(f"forbidden: {name} ", proc.stdout)

    def test_size_limit_is_one_mebibyte(self):
        self.assertEqual(self.check({"ok.bin": b"0" * 1024 * 1024}).returncode, 0)
        proc = self.check({"big.bin": b"0" * (1024 * 1024 + 1)})
        self.assertEqual(proc.returncode, 1)
        self.assertIn("forbidden: big.bin (file over 1 MiB)", proc.stdout)

    def test_current_tree_passes(self):
        proc = subprocess.run([sys.executable, str(SCRIPT)], cwd=SCRIPT.parent.parent, capture_output=True,
                              text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout)


if __name__ == "__main__":
    unittest.main()
