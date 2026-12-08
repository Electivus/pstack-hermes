from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from support import Git

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
from scripts import upstream  # noqa: E402

ALPHA = "---\nname: alpha\ndisable-model-invocation: true\ndescription: Apply when testing.\n---\nOne.\nTwo.\nThree.\nFour.\nFive.\n"
ALPHA_PORT = "---\nname: alpha\ndescription: Use when testing.\n---\nOne.\nTwo.\nThree.\nFour.\nFive.\n"
BETA = "---\nname: beta\nicon: b.svg\ndescription: Apply when reviewing.\n---\nLoad /alpha first.\n"
UPSTREAM = {
    "plugin.json": '{"version": "1.0.0"}\n',
    ".cursor-plugin/plugin.json": '{"name": "pstack"}\n',
    "README.md": "Upstream readme. Run /alpha.\n",
    "skills/alpha/SKILL.md": ALPHA,
    "agents/beta.md": BETA,
}
PORT = {
    "skills/alpha/SKILL.md": ALPHA_PORT,
    "skills/beta/SKILL.md": "---\nname: beta\ndescription: Use when reviewing.\n---\nLoad /pstack:alpha first.\n",
    "docs/UPSTREAM-README.md": "Upstream readme. Run /alpha.\n",
    "notes/beta.txt": "Paraphrases skills/beta.\n",
    "plugin.yaml": 'name: pstack\nversion: "1.0.0+hermes.2"\n',
}
UNCHANGED = "plugin.yaml: 1.0.0+hermes.2, upstream version unchanged"


class MapTargets(unittest.TestCase):
    def test_relative_targets_keep_literals_and_placeholders(self):
        cases = (
            ("LICENSE", "LICENSE", "LICENSE", ("LICENSE",)),
            ("agents/{name}.md", "skills/{name}/SKILL.md", "agents/alpha.md", ("skills/alpha/SKILL.md",)),
            ("upstream/{path...}", ["{path...}", "copies/{path...}"], "upstream/.notes/file..md",
             (".notes/file..md", "copies/.notes/file..md")),
            ("{path...}", ".github/{path...}", ".gitignore", (".github/.gitignore",)),
        )
        for source, target, path, expected in cases:
            with self.subTest(target=target):
                self.assertEqual(upstream.parse_rule("map rule", source, target).apply(path), expected)

    def test_invalid_targets_name_the_rule_and_destination(self):
        where = "upstream.json: components.kit.map['assets/{name}']"
        invalid = ("", "/file.txt", "../file.txt", "docs/../file.txt", "./file.txt", "docs/./file.txt",
                   "docs//file.txt", "docs/", "docs/\0file.txt", "C:/file.txt", "c:file.txt",
                   r"C:\file.txt", r"\file.txt", r"\\server\share\file.txt", "//server/share/file.txt",
                   r"docs\file.txt", "docs//{name}", ".git/config", "docs/.GIT/{name}", ".Git")
        for path in invalid:
            for target in (path, ["valid/{name}", path]):
                with self.subTest(target=target):
                    with self.assertRaises(upstream.Failure) as raised:
                        upstream.parse_rule(where, "assets/{name}", target)
                    self.assertTrue(str(raised.exception).startswith(f"{where}: "))
                    self.assertIn(repr(path), str(raised.exception))
                    self.assertIn("relative repository path", str(raised.exception))

    def test_a_captured_value_cannot_expand_a_target_out_of_a_relative_repository_path(self):
        rules = {"one/{name}": "docs/{name}", "many/{path...}": ["{path...}", "copies/{path...}"]}
        config = {"components": {"kit": {"remote": "file:///kit", "subdir": "kit", "sha": "0" * 40, "map": rules}}}
        kit = upstream.parse_config(json.dumps(config).encode())["kit"]
        entry = upstream.TreeEntry("100644", "1" * 40)
        cases = (("one/..", "one/{name}", "docs/.."), ("one/.", "one/{name}", "docs/."),
                 (r"one/a\b", "one/{name}", r"docs/a\b"), ("many/../file", "many/{path...}", "../file"),
                 ("many/a/../file", "many/{path...}", "a/../file"), ("many/C:file", "many/{path...}", "C:file"),
                 ("one/.gIt", "one/{name}", "docs/.gIt"), ("many/a/.GIT/x", "many/{path...}", "a/.GIT/x"))
        for path, source, target in cases:
            with self.subTest(path=path):
                with self.assertRaises(upstream.Failure) as raised:
                    upstream.derive(kit, {path: entry}, {entry.oid: b"text\n"}, {})
                self.assertEqual(str(raised.exception),
                                 f"upstream.json: components.kit.map[{source!r}]: upstream path {path!r} expands to "
                                 f"target {target!r}, which must be a relative repository path with '/' separators")


class Sync(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.git = Git(self.tmp)
        self.env = self.git.env
        self.env.pop("PYTHONDONTWRITEBYTECODE", None)
        self.env["GIT_ALLOW_PROTOCOL"] = "file"
        self.up, self.port = self.tmp / "upstream", self.tmp / "port"
        self.git(self.tmp, "init", "-q", str(self.up))
        self.pin = self.upstream_commit(UPSTREAM)
        self.git(self.tmp, "init", "-q", str(self.port))
        (self.port / "scripts").mkdir()
        for script in ("check_port.py", "upstream.py"):
            shutil.copy(REPO / "scripts" / script, self.port / "scripts" / script)
        self.port_commit({**PORT, "upstream.json": self.config(self.pin)})

    def config(self, sha: str, version: str = "1.0.0", **overrides) -> str:
        body = {"remote": f"file://{self.up}", "subdir": "pstack", "sha": sha, "version": version, "version_from": "plugin.json",
                "map": {"agents/{name}.md": "skills/{name}/SKILL.md", "README.md": "docs/UPSTREAM-README.md"},
                "exclude": [".cursor-plugin/", "plugin.json"], "companions": {"skills/beta/": ["notes/beta.txt"]}}
        body.update(overrides)
        return json.dumps({"components": {"pstack": body}}, indent=2) + "\n"

    def upstream_commit(self, files: dict) -> str:
        for path, text in files.items():
            target = self.up / "pstack" / path
            if text is None:
                target.unlink()
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text, encoding="utf-8")
        self.git(self.up, "add", "-A")
        self.git(self.up, "commit", "-q", "-m", "upstream change")
        return self.git(self.up, "rev-parse", "HEAD").stdout.strip()

    def kit_commit(self, files: dict) -> str:
        for path, text in files.items():
            (self.up / "kit" / path).parent.mkdir(parents=True, exist_ok=True)
            (self.up / "kit" / path).write_text(text, encoding="utf-8")
        return self.upstream_commit({})

    def port_commit(self, files: dict) -> None:
        for path, text in files.items():
            (self.port / path).parent.mkdir(parents=True, exist_ok=True)
            (self.port / path).write_text(text, encoding="utf-8")
        self.git(self.port, "add", "-A")
        self.git(self.port, "commit", "-q", "-m", "port change")

    def run_tool(self, *args: str, where: Path | None = None) -> tuple[int, str, str]:
        where = where or self.port
        proc = subprocess.run([sys.executable, str(where / "scripts" / "upstream.py"), *args],
                              cwd=where, env=self.env, capture_output=True, text=True, timeout=30)
        return proc.returncode, proc.stdout, proc.stderr

    def read(self, path: str) -> str:
        return (self.port / path).read_text(encoding="utf-8")

    def state(self) -> tuple[str, str, str]:
        return (self.git(self.port, "rev-parse", "HEAD").stdout, self.git(self.port, "status", "--porcelain").stdout,
                self.read("upstream.json"))

    def report(self, target: str, *body: str, version: str = "1.0.0", plugin_yaml: str = UNCHANGED) -> str:
        return "\n".join([f"chore(upstream): sync pstack {self.pin[:7]} (1.0.0) -> {target[:7]} ({version})", "",
                          f"source: file://{self.up} pstack/ at {target}", plugin_yaml, "", *body]) + "\n"

    def test_dry_run_writes_nothing_and_prints_the_real_report(self):
        target = self.upstream_commit({"agents/beta.md": BETA.replace("first.", "first, then /beta.")})
        before = self.state()
        code, out, _ = self.run_tool("sync", "--dry-run", "--to", target)
        report = self.report(target, "updated, the port had upstream's text: 1", "  skills/beta/SKILL.md",
                             "companions to review: 1", "  notes/beta.txt")
        self.assertEqual((code, out), (0, report + "\ndry run: nothing written.\n"))
        self.assertEqual(self.state(), before, "dry run left HEAD, the index, the tree, and the pin alone")
        code, out, _ = self.run_tool("sync", "--to", target)
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith(report + "\nnext: "), out)
        self.git(self.port, "commit", "-q", "--no-edit", "--cleanup=strip")
        self.assertEqual(self.git(self.port, "log", "-1", "--format=%an <%ae>%n%B").stdout,
                         "Operator <operator@example.com>\n" + report + "\n", "the operator commits the report")

    def test_moved_file_updates_with_the_mechanical_rules_applied(self):
        target = self.upstream_commit({"agents/beta.md": BETA.replace("first.", "first, then /beta.")})
        self.assertEqual(self.run_tool("sync", "--to", target)[0], 0)
        self.assertEqual(self.read("skills/beta/SKILL.md"),
                         "---\nname: beta\ndescription: Use when reviewing.\n---\nLoad /pstack:alpha first, then /pstack:beta.\n")

    def test_port_edit_and_upstream_edit_on_different_lines_merge(self):
        self.port_commit({"skills/alpha/SKILL.md": ALPHA_PORT.replace("Two.", "Two, ported.")})
        target = self.upstream_commit({"skills/alpha/SKILL.md": ALPHA.replace("Four.", "Four, upstream.")})
        code, out, _ = self.run_tool("sync", "--dry-run", "--to", target)
        self.assertEqual(out, self.report(target, "merged, port edits kept: 1", "  skills/alpha/SKILL.md")
                         + "\ndry run: nothing written.\n")
        self.assertEqual(self.run_tool("sync", "--to", target)[0], 0)
        self.assertEqual(self.read("skills/alpha/SKILL.md"),
                         ALPHA_PORT.replace("Two.", "Two, ported.").replace("Four.", "Four, upstream."))

    def overlap(self) -> str:
        self.port_commit({"skills/alpha/SKILL.md": ALPHA_PORT.replace("Three.", "Three, port.")})
        return self.upstream_commit({"skills/alpha/SKILL.md": ALPHA.replace("Three.", "Three, upstream.")})

    def test_overlap_is_staged_unmerged_and_commit_refuses_until_resolved(self):
        target = self.overlap()
        code, out, _ = self.run_tool("sync", "--to", target)
        report = self.report(target, "conflicts, resolve before committing: 1 file, 1 hunk",
                             "  skills/alpha/SKILL.md: both edited, 1 hunk")
        self.assertEqual(code, 3)
        self.assertTrue(out.startswith(report + "\nnext: "), out)
        self.assertEqual(self.git(self.port, "status", "--porcelain").stdout, "UU skills/alpha/SKILL.md\nM  upstream.json\n")
        self.assertEqual(self.git(self.port, "commit", "--no-edit", check=False).returncode, 128, "git commit refuses")
        self.git(self.port, "checkout", "--theirs", "skills/alpha/SKILL.md")
        self.git(self.port, "add", "skills/alpha/SKILL.md")
        self.git(self.port, "commit", "-q", "--no-edit", "--cleanup=strip")
        self.assertEqual(self.git(self.port, "log", "-1", "--format=%an <%ae>%n%B").stdout,
                         "Operator <operator@example.com>\n" + report + "\n", "the operator commits the report")

    def test_markers_are_zdiff3_whatever_the_repo_config_says(self):
        self.git(self.port, "config", "merge.conflictStyle", "merge")
        self.run_tool("sync", "--to", self.overlap())
        self.assertEqual(re.sub(r"(?m)^([<|>]{7}) .*$", r"\1", self.read("skills/alpha/SKILL.md")), ALPHA_PORT.replace(
            "Three.\n", "<" * 7 + "\nThree, port.\n" + "|" * 7 + "\nThree.\n" + "=" * 7 + "\nThree, upstream.\n" + ">" * 7 + "\n"))

    def test_pin_and_new_version_are_staged_with_the_content(self):
        target = self.upstream_commit({"plugin.json": '{"version": "1.1.0"}\n', "README.md": "Upstream readme 2.\n"})
        code, out, _ = self.run_tool("sync", "--to", target)
        self.assertTrue(out.startswith(self.report(
            target, "updated, the port had upstream's text: 1", "  docs/UPSTREAM-README.md", "skipped, excluded in upstream.json: 1",
            "  plugin.json", version="1.1.0", plugin_yaml="plugin.yaml: 1.0.0+hermes.2 -> 1.1.0+hermes.1")), out)
        self.assertEqual(self.git(self.port, "status", "--porcelain").stdout,
                         "M  docs/UPSTREAM-README.md\nM  plugin.yaml\nM  upstream.json\n")
        self.assertEqual(self.git(self.port, "show", ":upstream.json").stdout, self.config(target, version="1.1.0"))
        self.assertEqual(self.git(self.port, "show", ":plugin.yaml").stdout, 'name: pstack\nversion: "1.1.0+hermes.1"\n')

    def test_same_upstream_version_keeps_plugin_yaml(self):
        target = self.upstream_commit({"README.md": "Upstream readme 2.\n"})
        self.assertEqual(self.run_tool("sync", "--to", target)[0], 0)
        self.assertEqual(self.git(self.port, "status", "--porcelain").stdout, "M  docs/UPSTREAM-README.md\nM  upstream.json\n")
        self.assertEqual(self.git(self.port, "show", ":upstream.json").stdout, self.config(target))

    def test_rerun_at_the_target_does_nothing(self):
        target = self.upstream_commit({"README.md": "Upstream readme 2.\n"})
        self.run_tool("sync")
        self.git(self.port, "commit", "-q", "--no-edit", "--cleanup=strip")
        before = self.state()
        self.assertEqual(self.run_tool("sync")[:2], (0, f"pstack: already at {target[:7]} (1.0.0); nothing to sync.\n"))
        self.assertEqual(self.state(), before)

    def test_change_staged_while_sync_fetches_is_refused(self):
        hook = self.tmp / "stage-in-port.sh"
        hook.write_text(f'#!/bin/sh\n(unset GIT_DIR; cd "{self.port}" && echo wip > wip.txt && git add wip.txt)\nexec "$@"\n')
        hook.chmod(0o755)
        self.git(self.tmp, "config", "--global", "uploadpack.packObjectsHook", str(hook))
        target = self.upstream_commit({"README.md": "Upstream readme 2.\n"})
        self.assertEqual(self.run_tool("sync", "--to", target), (1, "", "upstream.py: sync: the working tree has changes; commit or "
                                                                   "stash them first (git reset --hard discards a staged sync)\n"))
        self.assertEqual(self.git(self.port, "status", "--porcelain").stdout, "A  wip.txt\n", "only the hook's change is staged")

    def test_plugin_yaml_out_of_step_with_the_pin_is_a_hard_error(self):
        self.port_commit({"plugin.yaml": 'name: pstack\nversion: "0.9.0+hermes.1"\n'})
        target = self.upstream_commit({"README.md": "Upstream readme 2.\n"})
        self.assertEqual(self.run_tool("sync", "--dry-run", "--to", target), (1, "", (
            'upstream.py: plugin.yaml: version must be "1.0.0+hermes.<N>" to match upstream.json; run python3 scripts/check_port.py\n')))

    def test_hand_formatted_upstream_json_works_and_syncs_to_canonical_form(self):
        body = json.loads(self.config(self.pin))["components"]["pstack"]
        self.port_commit({"upstream.json": json.dumps({"components": {"pstack": dict(reversed(body.items()))}}, indent=4)})
        self.assertEqual(self.run_tool("check"), (0, (
            f"pstack @ {self.pin[:7]} (1.0.0): 3 carried, 3 as upstream wrote them, 0 with port edits "
            "(scripts/upstream.py diff --component pstack --stat), 2 excluded, 5 port-only\nupstream check: 0 findings\n"), ""))
        self.assertEqual(self.run_tool("diff", "--stat"), (0, "", ""))
        target = self.upstream_commit({"README.md": "Upstream readme 2.\n"})
        self.assertEqual(self.run_tool("sync", "--to", target)[0], 0)
        self.assertEqual(self.git(self.port, "show", ":upstream.json").stdout, self.config(target))

    def test_unreadable_upstream_json_is_a_hard_error(self):
        for data, error in ((None, "No such file or directory"),
                            (b"\xff{}", "not valid JSON ('utf-8' codec can't decode byte 0xff in position 0: invalid start byte)")):
            with self.subTest(error=error):
                (self.port / "upstream.json").unlink(missing_ok=True)
                if data is not None:
                    (self.port / "upstream.json").write_bytes(data)
                self.assertEqual(self.run_tool("check"), (1, "", f"upstream.py: upstream.json: {error}\n"))

    def test_help_and_noop_sync_work_without_fcntl_but_check_leaves_no_cache(self):
        # A fcntl.py on PYTHONPATH cannot hide a fcntl compiled into the interpreter: the built-in importer runs before
        # the path finder. A None entry in sys.modules makes every later import raise ModuleNotFoundError on any build.
        (self.tmp / "sitecustomize.py").write_text('import sys\nsys.modules["fcntl"] = None\n', encoding="utf-8")
        self.env["PYTHONPATH"] = str(self.tmp)
        probe = subprocess.run([sys.executable, "-c", "import fcntl"], env=self.env, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(probe.returncode, 0, "the child interpreter still imports fcntl")
        self.assertIn("ModuleNotFoundError", probe.stderr)
        for command in ((), ("check",), ("diff",), ("sync",)):
            with self.subTest(command=command):
                code, out, err = self.run_tool(*command, "--help")
                self.assertEqual((code, err), (0, ""))
                self.assertTrue(out.startswith("usage: upstream.py"), out)
        self.assertEqual(self.run_tool("sync", "--to", self.pin),
                         (0, f"pstack: already at {self.pin[:7]} (1.0.0); nothing to sync.\n", ""))
        code, out, err = self.run_tool("check")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("upstream cache locking requires Python's fcntl module", err)
        self.assertNotIn("Traceback", err)
        self.assertFalse(list((self.port / ".git").glob("upstream-cache.*")))

    def test_concurrent_checks_share_a_cold_and_warm_cache(self):
        linked = self.tmp / "linked"
        self.git(self.port, "worktree", "add", "--quiet", "--detach", str(linked))
        before = self.state()
        with ThreadPoolExecutor(max_workers=2) as pool:
            for cache in ("cold", "warm"):
                with self.subTest(cache=cache):
                    checks = [pool.submit(self.run_tool, "check", where=tree) for tree in (self.port, linked)]
                    for code, out, err in [check.result() for check in checks]:
                        self.assertEqual((code, err), (0, ""))
                        self.assertTrue(out.endswith("upstream check: 0 findings\n"), out)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.git(linked, "status", "--porcelain").stdout, "")

    def test_unavailable_upstream_fails_and_the_next_check_can_fetch(self):
        config = self.port / "upstream.json"
        config.write_text(self.config(self.pin, remote=(self.tmp / "missing").as_uri()), encoding="utf-8")
        code, out, err = self.run_tool("check")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("upstream.py: git fetch ", err)

        config.write_text(self.config(self.pin), encoding="utf-8")
        code, out, err = self.run_tool("check")
        self.assertEqual((code, err), (0, ""))
        self.assertTrue(out.endswith("upstream check: 0 findings\n"), out)

    def test_object_missing_from_the_upstream_cache_is_a_hard_error(self):
        cache = Path(self.git(self.port, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip(), "upstream-cache.git")
        self.git(self.tmp, "init", "-q", "--bare", str(cache))
        no_blobs = self.git(self.up, "rev-list", "--objects", "--no-object-names", "--filter=blob:none", self.pin).stdout
        pack = subprocess.run(["git", "-C", str(self.up), "pack-objects", "--stdout"], input=no_blobs.encode(), env=self.env,
                              capture_output=True, check=True).stdout
        subprocess.run(["git", "--git-dir", str(cache), "index-pack", "--stdin"], input=pack, env=self.env, capture_output=True, check=True)
        first = min(line.split()[2] for line in self.git(self.up, "ls-tree", "-r", self.pin).stdout.splitlines())
        self.assertEqual(self.run_tool("check"), (1, "", f"upstream.py: {cache}: has no object {first}; delete it and rerun\n"))

    def test_dirty_tree_is_refused_and_nothing_is_written(self):
        target = self.upstream_commit({"README.md": "Upstream readme 2.\n"})
        (self.port / "scratch.txt").write_text("wip\n", encoding="utf-8")
        before = self.state()
        self.assertEqual(self.run_tool("sync", "--to", target), (1, "", "upstream.py: sync: the working tree has changes; commit or "
                                                                   "stash them first (git reset --hard discards a staged sync)\n"))
        self.assertEqual(self.state(), before)

    def test_check_and_a_refused_sync_leave_a_stale_index_alone(self):
        target = self.upstream_commit({"README.md": "Upstream readme 2.\n"})
        (self.port / "scratch.txt").write_text("wip\n", encoding="utf-8")
        index = self.port / ".git" / "index"
        for stamp, command in enumerate((("check",), ("sync", "--to", target)), start=1_000_000_000):
            with self.subTest(command=command):
                for path in PORT:
                    os.utime(self.port / path, (stamp, stamp))
                before = hashlib.sha256(index.read_bytes()).hexdigest()
                self.assertEqual(self.run_tool(*command)[0], 1 if command[0] == "sync" else 0)
                self.assertEqual(hashlib.sha256(index.read_bytes()).hexdigest(), before, "the index file was not rewritten")
        (self.port / "scratch.txt").unlink()
        self.assertEqual(self.run_tool("sync", "--to", target)[0], 0)
        self.assertEqual(self.git(self.port, "status", "--porcelain").stdout, "M  docs/UPSTREAM-README.md\nM  upstream.json\n")

    def test_upstream_symlink_in_a_carried_path_is_a_hard_error(self):
        os.symlink("SKILL.md", self.up / "pstack" / "skills" / "alpha" / "link.md")
        target = self.upstream_commit({})
        before = self.state()
        self.assertEqual(self.run_tool("sync", "--to", target), (1, "", (
            "upstream.py: pstack/skills/alpha/link.md: upstream has a symlink or submodule (mode 120000) in a carried path; "
            "port it by hand and add it to exclude in upstream.json\n")))
        self.assertEqual(self.state(), before)

    def test_excluded_upstream_change_is_skipped_and_reported(self):
        target = self.upstream_commit({".cursor-plugin/plugin.json": '{"name": "pstack", "x": 1}\n'})
        code, out, _ = self.run_tool("sync", "--to", target)
        self.assertTrue(out.startswith(self.report(target, "skipped, excluded in upstream.json: 1", "  .cursor-plugin/plugin.json")), out)
        self.assertEqual(self.git(self.port, "status", "--porcelain").stdout, "M  upstream.json\n")

    def test_upstream_addition_lands_at_its_mapped_path_with_the_rules_applied(self):
        target = self.upstream_commit({"agents/gamma.md": "---\nname: gamma\ncolor: red\ndescription: Apply when adding.\n---\nThen /beta.\n"})
        code, out, _ = self.run_tool("sync", "--to", target)
        self.assertTrue(out.startswith(self.report(target, "added: 1", "  skills/gamma/SKILL.md",
                                                   "new skills, write each one's Hermes description and place it in PORTING.md: 1",
                                                   "  gamma: model-invoked upstream")), out)
        self.assertEqual(self.read("skills/gamma/SKILL.md"), "---\nname: gamma\ndescription: Use when adding.\n---\nThen /pstack:beta.\n")

    def test_new_skill_reports_whether_upstream_runs_it_only_on_request(self):
        target = self.upstream_commit({"skills/delta/SKILL.md": "---\nname: delta\ndisable-model-invocation: true\ndescription: d\n---\n"})
        self.assertIn("\n  delta: user-invoked upstream\n", self.run_tool("sync", "--dry-run", "--to", target)[1])

    def test_upstream_deletion_of_an_unedited_file_deletes_it(self):
        target = self.upstream_commit({"README.md": None})
        code, out, _ = self.run_tool("sync", "--to", target)
        self.assertTrue(out.startswith(self.report(target, "deleted: 1", "  docs/UPSTREAM-README.md")), out)
        self.assertFalse((self.port / "docs" / "UPSTREAM-README.md").exists())

    def test_upstream_deletion_of_an_edited_file_is_a_conflict(self):
        self.port_commit({"skills/beta/SKILL.md": PORT["skills/beta/SKILL.md"] + "Port note.\n"})
        target = self.upstream_commit({"agents/beta.md": None})
        code, out, _ = self.run_tool("sync", "--to", target)
        self.assertEqual(code, 3)
        self.assertTrue(out.startswith(self.report(target, "conflicts, resolve before committing: 1 file, 0 hunks",
                                                   "  skills/beta/SKILL.md: deleted upstream, edited here",
                                                   "companions to review: 1", "  notes/beta.txt")), out)

    def test_companion_keys_match_like_exclude_entries(self):
        self.port_commit({"upstream.json": self.config(self.pin, companions={"skills/beta/SKILL.md": ["notes/beta.txt"],
                                                                              "skills/bet": ["PORTING.md"]})})
        target = self.upstream_commit({"agents/beta.md": BETA.replace("first.", "first, then /beta.")})
        self.assertEqual(self.run_tool("sync", "--dry-run", "--to", target)[1], self.report(
            target, "updated, the port had upstream's text: 1", "  skills/beta/SKILL.md", "companions to review: 1", "  notes/beta.txt")
            + "\ndry run: nothing written.\n")

    def test_verbatim_file_takes_upstream_bytes_with_no_rules_applied(self):
        target = self.upstream_commit({"README.md": "Upstream readme. Run /alpha or /beta.\n"})
        self.run_tool("sync", "--to", target)
        self.assertEqual(self.read("docs/UPSTREAM-README.md"), "Upstream readme. Run /alpha or /beta.\n")

    def test_diff_shows_only_judgment_edits(self):
        self.port_commit({"skills/alpha/SKILL.md": ALPHA_PORT.replace("Two.", "Two, ported.")})
        stat = (0, " skills/alpha/SKILL.md | 2 +-\n 1 file changed, 1 insertion(+), 1 deletion(-)\n", "")
        self.assertEqual(self.run_tool("diff", "--stat"), stat)
        self.assertEqual(self.run_tool("diff", "--component=pstack", "--stat"), stat)
        self.assertEqual(self.run_tool("diff", "-h")[1].splitlines()[0], "usage: upstream.py diff [-h] [--component COMPONENT]")
        self.assertEqual(self.run_tool("diff", "--", "skills/beta/SKILL.md"),
                         (0, "", f"skills/beta/SKILL.md <- pstack/agents/beta.md @ {self.pin[:7]}\n"))

    def test_check_passes_on_a_faithful_port_and_writes_no_objects(self):
        objects = self.git(self.port, "count-objects").stdout
        self.assertEqual(self.run_tool("check"), (0, (
            f"pstack @ {self.pin[:7]} (1.0.0): 3 carried, 3 as upstream wrote them, 0 with port edits "
            "(scripts/upstream.py diff --component pstack --stat), 2 excluded, 5 port-only\nupstream check: 0 findings\n"), ""))
        self.assertEqual(self.git(self.port, "count-objects").stdout, objects)

    def test_check_flags_drift_from_upstream_at_the_pin(self):
        self.git(self.port, "rm", "-q", "skills/alpha/SKILL.md")
        (self.port / "docs" / "UPSTREAM-README.md").write_text("Edited.\n", encoding="utf-8")
        self.git(self.port, "add", "docs/UPSTREAM-README.md")
        (self.port / "upstream.json").write_text(self.config(
            self.pin, version="0.9.0", map={"agents/{name}.md": "skills/{name}/SKILL.md", "README.md": "docs/UPSTREAM-README.md",
                                            "commands/{name}.md": "skills/{name}/SKILL.md"},
            exclude=[".cursor-plugin/", "plugin.json", "gone/"]), encoding="utf-8")
        self.assertEqual(self.run_tool("check"), (1, (
            "skills/alpha/SKILL.md: upstream carries pstack/skills/alpha/SKILL.md at the pin; restore it, "
            "or add skills/alpha/SKILL.md to exclude in upstream.json\n"
            "upstream.json pstack: commands/{name}.md matches nothing at the pin; delete it\n"
            "upstream.json pstack: gone/ matches nothing at the pin; delete it\n"
            "docs/UPSTREAM-README.md: differs from pstack/README.md at the pin, and check_port.py skips it; restore upstream's bytes\n"
            "upstream.json pstack: version is 0.9.0, but pstack/plugin.json says 1.0.0 at the pin\n"
            f"pstack @ {self.pin[:7]} (0.9.0): 3 carried, 1 as upstream wrote them, 1 with port edits "
            "(scripts/upstream.py diff --component pstack --stat), 2 excluded, 5 port-only\nupstream check: 5 findings\n"), ""))

    def test_a_second_component_is_checked_with_the_first_and_synced_by_name(self):
        gamma = "---\nname: gamma\ndescription: Use when cleaning.\n---\nClean.\n"
        kit_files = {"LICENSE": "MIT, the kit authors.\n", "skills/gamma/SKILL.md": gamma, "skills/other/SKILL.md": "Not carried.\n"}
        kit_pin = self.kit_commit(kit_files)
        pstack = json.loads(self.config(self.pin))["components"]["pstack"]
        kit = {"remote": f"file://{self.up}", "subdir": "kit", "sha": kit_pin,
               "map": {"LICENSE": "skills/gamma/LICENSE"}, "exclude": ["skills/other/"]}
        self.port_commit({"upstream.json": json.dumps({"components": {"pstack": pstack, "kit": kit}}, indent=2) + "\n",
                          "skills/gamma/SKILL.md": gamma, "skills/gamma/LICENSE": kit_files["LICENSE"]})
        self.assertEqual(self.run_tool("check"), (0, (
            f"pstack @ {self.pin[:7]} (1.0.0): 3 carried, 3 as upstream wrote them, 0 with port edits "
            "(scripts/upstream.py diff --component pstack --stat), 2 excluded, 5 port-only\n"
            f"kit @ {kit_pin[:7]}: 2 carried, 2 as upstream wrote them, 0 with port edits "
            "(scripts/upstream.py diff --component kit --stat), 1 excluded, 5 port-only\nupstream check: 0 findings\n"), ""))
        for command in ("sync", "diff"):
            code, _, err = self.run_tool(command)
            self.assertEqual(code, 2)
            self.assertIn("upstream.json declares pstack, kit; pass --component", err)
        target = self.kit_commit({"skills/gamma/SKILL.md": gamma.replace("Clean.", "Clean twice.")})
        self.assertEqual(self.run_tool("sync", "--component", "kit", "--to", target)[0], 0)
        self.assertEqual(self.read("skills/gamma/SKILL.md"), gamma.replace("Clean.", "Clean twice."))
        pins = {name: body["sha"] for name, body in json.loads(self.read("upstream.json"))["components"].items()}
        self.assertEqual(pins, {"pstack": self.pin, "kit": target})
        self.assertEqual(self.read("plugin.yaml"), PORT["plugin.yaml"], "a component without a version leaves the port version alone")

    def test_one_upstream_file_lands_at_every_target_of_its_rule(self):
        gamma, delta = (f"---\nname: {n}\ndescription: Use when cleaning.\n---\nClean.\n" for n in ("gamma", "delta"))
        license = "MIT, the kit authors.\n"
        kit_pin = self.kit_commit({"LICENSE": license, "skills/gamma/SKILL.md": gamma, "skills/delta/SKILL.md": delta})
        pstack = json.loads(self.config(self.pin))["components"]["pstack"]
        kit = {"remote": f"file://{self.up}", "subdir": "kit", "sha": kit_pin,
               "map": {"LICENSE": ["skills/gamma/LICENSE", "skills/delta/LICENSE"]}}
        self.port_commit({"upstream.json": json.dumps({"components": {"pstack": pstack, "kit": kit}}, indent=2) + "\n",
                          "skills/gamma/SKILL.md": gamma, "skills/delta/SKILL.md": delta, "skills/gamma/LICENSE": license})
        pstack_line = (f"pstack @ {self.pin[:7]} (1.0.0): 3 carried, 3 as upstream wrote them, 0 with port edits "
                       "(scripts/upstream.py diff --component pstack --stat), 2 excluded, 5 port-only\n")
        kit_line = (f"kit @ {kit_pin[:7]}: 4 carried, {{}} as upstream wrote them, 0 with port edits "
                    "(scripts/upstream.py diff --component kit --stat), 0 excluded, 5 port-only\n")
        self.assertEqual(self.run_tool("check"), (1, (
            "skills/delta/LICENSE: upstream carries kit/LICENSE at the pin; restore it, or add LICENSE to exclude in upstream.json\n"
            + pstack_line + kit_line.format(3) + "upstream check: 1 finding\n"), ""))
        self.port_commit({"skills/delta/LICENSE": license})
        self.assertEqual(self.run_tool("check"), (0, pstack_line + kit_line.format(4) + "upstream check: 0 findings\n", ""))
        self.port_commit({"skills/delta/LICENSE": "MIT, edited here.\n"})
        self.assertEqual(self.run_tool("check"), (1, (
            "skills/delta/LICENSE: differs from kit/LICENSE at the pin, which the map sends to 2 paths that must stay copies; "
            "restore upstream's bytes\n" + pstack_line + kit_line.format(3).replace("0 with port edits", "1 with port edits")
            + "upstream check: 1 finding\n"), ""))
        self.port_commit({"skills/delta/LICENSE": license})
        self.assertEqual(self.run_tool("diff", "--component", "kit", "--", "skills/delta/LICENSE", "skills/gamma/LICENSE"),
                         (0, "", f"skills/delta/LICENSE <- kit/LICENSE @ {kit_pin[:7]}\nskills/gamma/LICENSE <- kit/LICENSE @ {kit_pin[:7]}\n"))
        target = self.kit_commit({"LICENSE": "MIT, the kit authors, 2027.\n"})
        code, out, _ = self.run_tool("sync", "--component", "kit", "--to", target)
        self.assertEqual(code, 0)
        self.assertIn("\nupdated, the port had upstream's text: 2\n  skills/delta/LICENSE\n  skills/gamma/LICENSE\n", out)
        self.assertEqual([self.read(f"skills/{n}/LICENSE") for n in ("gamma", "delta")], ["MIT, the kit authors, 2027.\n"] * 2)
        self.assertEqual(self.git(self.port, "show", ":upstream.json").stdout,
                         json.dumps({"components": {"pstack": pstack, "kit": {**kit, "sha": target}}}, indent=2) + "\n")

    def test_a_map_target_list_needs_distinct_strings(self):
        for targets, error in (([], "components.kit.map['LICENSE']: expected at least one target"),
                               (["a/LICENSE", "a/LICENSE"], "components.kit.map['LICENSE']: names a target twice"),
                               (["a/LICENSE", 1], "components.kit.map: expected an object of strings or string lists")):
            with self.subTest(targets=targets):
                kit = {"remote": f"file://{self.up}", "subdir": "kit", "sha": self.pin, "map": {"LICENSE": targets}}
                config = {"pstack": json.loads(self.config(self.pin))["components"]["pstack"], "kit": kit}
                (self.port / "upstream.json").write_text(json.dumps({"components": config}), encoding="utf-8")
                self.assertEqual(self.run_tool("check"), (1, "", f"upstream.py: upstream.json: {error}\n"))

    def tree_commit(self, files: dict) -> str:
        """Commits files through git mktree, which takes names such as `..` that `git add` refuses."""
        def git(*args: str, input: str) -> str:
            return subprocess.run(["git", "-C", str(self.up), *args], env=self.env, input=input,
                                  capture_output=True, text=True, check=True).stdout.strip()

        def tree(entries: dict) -> str:
            children: dict = {}
            for path, text in entries.items():
                name, _, rest = path.partition("/")
                if rest:
                    children.setdefault(name, {})[rest] = text
                else:
                    children[name] = text
            return git("mktree", input="".join(
                f"040000 tree {tree(value)}\t{name}\n" if isinstance(value, dict)
                else f"100644 blob {git('hash-object', '-w', '--stdin', input=value)}\t{name}\n"
                for name, value in children.items()))
        return git("commit-tree", tree(files), "-m", "crafted tree", input="")

    def test_an_upstream_path_no_map_rule_matches_must_be_a_relative_repository_path(self):
        controls = {"LICENSE": "MIT.\n", ".github/workflows/ci.yml": "on: push\n", "a.b": "Dotted.\n"}
        self.port_commit(controls)
        pstack = json.loads(self.config(self.pin))["components"]["pstack"]

        def check(names: tuple, exclude: tuple = ()) -> tuple[str, tuple[int, str, str]]:
            pin = self.tree_commit({f"kit/{path}": text for path, text in {**controls, **dict.fromkeys(names, "x\n")}.items()})
            kit = {"remote": f"file://{self.up}", "subdir": "kit", "sha": pin, "exclude": list(exclude)}
            (self.port / "upstream.json").write_text(json.dumps({"components": {"pstack": pstack, "kit": kit}}), encoding="utf-8")
            return pin, self.run_tool("check")

        def clean(pin: str, excluded: int) -> tuple[int, str, str]:
            return 0, (f"pstack @ {self.pin[:7]} (1.0.0): 3 carried, 3 as upstream wrote them, 0 with port edits "
                       "(scripts/upstream.py diff --component pstack --stat), 2 excluded, 5 port-only\n"
                       f"kit @ {pin[:7]}: 3 carried, 3 as upstream wrote them, 0 with port edits "
                       f"(scripts/upstream.py diff --component kit --stat), {excluded} excluded, 5 port-only\n"
                       "upstream check: 0 findings\n"), ""
        pin, result = check(())
        self.assertEqual(result, clean(pin, 0), ".github and a.b are relative repository paths")
        invalid = ("..", "a/../b", "a\\b", "C:x")
        for name in invalid:
            with self.subTest(name=name):
                self.assertEqual(check((name,))[1], (1, "", (
                    f"upstream.py: upstream.json: components.kit: upstream path {name!r} matches no map rule, so it would "
                    "land at the same path, which must be a relative repository path with '/' separators; "
                    "add it to exclude in upstream.json\n")))
        pin, result = check(invalid, exclude=invalid)
        self.assertEqual(result, clean(pin, 4), "excluding the names clears the error")

    def test_check_diff_and_sync_refuse_an_upstream_path_inside_git_metadata(self):
        controls = {".github/workflows/ci.yml": "on: push\n", ".gitignore": "*.pyc\n", "a/.gitkeep": "\n"}
        self.port_commit(controls)
        pstack = json.loads(self.config(self.pin))["components"]["pstack"]

        def configure(pin: str, exclude: tuple = ()) -> None:
            kit = {"remote": f"file://{self.up}", "subdir": "kit", "sha": pin, "exclude": list(exclude)}
            (self.port / "upstream.json").write_text(json.dumps({"components": {"pstack": pstack, "kit": kit}}), encoding="utf-8")

        def kit_pin(*names: str) -> str:
            return self.tree_commit({f"kit/{path}": text for path, text in {**controls, **dict.fromkeys(names, "x\n")}.items()})

        configure(kit_pin())
        self.assertEqual(self.run_tool("check")[0], 0, ".github, .gitignore and a/.gitkeep are repository paths")
        self.port_commit({})
        names = (".git/probe.txt", "a/.GIT/x", ".Git")
        for name in names:
            with self.subTest(name=name):
                self.git(self.port, "reset", "-q", "--hard")
                pin = kit_pin(name)
                refused = (1, "", f"upstream.py: upstream.json: components.kit: upstream path {name!r} matches no map rule, "
                                  "so it would land at the same path, which must be a relative repository path with '/' "
                                  "separators; add it to exclude in upstream.json\n")
                before = self.state()
                self.assertEqual(self.run_tool("sync", "--component", "kit", "--to", pin), refused)
                self.assertEqual(self.state(), before, "sync wrote nothing")
                configure(pin)
                self.assertEqual(self.run_tool("check"), refused)
                self.assertEqual(self.run_tool("diff", "--component", "kit", "--stat"), refused)
        configure(kit_pin(*names), exclude=(".git/", "a/.GIT/x", ".Git"))
        self.assertEqual(self.run_tool("check")[0], 0, "excluding the names clears the error")
        self.assertEqual(self.run_tool("diff", "--component", "kit", "--stat"), (0, "", ""))

    def test_a_playbook_syncs_at_its_references_path_with_its_links_rewritten(self):
        shipped_map = json.loads((REPO / "upstream.json").read_bytes())["components"]["pstack"]["map"]
        one = "# One\nThen `playbooks/two.md`.\nOne step.\n"
        self.pin = self.upstream_commit({"skills/alpha/playbooks/one.md": one})
        self.port_commit({"upstream.json": self.config(self.pin, map=shipped_map),
                          "skills/alpha/references/playbook-one.md": "# One\nThen `references/playbook-two.md`.\nOne step.\n"})
        self.assertEqual(self.run_tool("diff", "--", "skills/alpha/references/playbook-one.md"),
                         (0, "", f"skills/alpha/references/playbook-one.md <- pstack/skills/alpha/playbooks/one.md @ {self.pin[:7]}\n"))
        target = self.upstream_commit({"skills/alpha/playbooks/one.md": one.replace("One step.", "One step, done."),
                                       "skills/alpha/playbooks/three.md": "# Three\nBack to `playbooks/one.md`.\n"})
        self.assertEqual(self.run_tool("sync", "--dry-run", "--to", target)[1], self.report(
            target, "updated, the port had upstream's text: 1", "  skills/alpha/references/playbook-one.md",
            "added: 1", "  skills/alpha/references/playbook-three.md") + "\ndry run: nothing written.\n")
        self.assertEqual(self.run_tool("sync", "--to", target)[0], 0)
        self.assertEqual(self.read("skills/alpha/references/playbook-one.md"),
                         "# One\nThen `references/playbook-two.md`.\nOne step, done.\n")
        self.assertEqual(self.read("skills/alpha/references/playbook-three.md"), "# Three\nBack to `references/playbook-one.md`.\n")
        self.assertFalse((self.port / "skills" / "alpha" / "playbooks").exists())

    def test_slash_and_bold_rules_name_the_skills_of_every_component(self):
        gamma = "---\nname: gamma\ndescription: Use when cleaning.\n---\nClean after /alpha, as (**beta**) says.\n"
        self.kit_commit({"skills/gamma/SKILL.md": gamma})
        self.pin = self.upstream_commit({"agents/beta.md": BETA.replace("first.", "first, then /gamma.")})
        config = {"pstack": json.loads(self.config(self.pin))["components"]["pstack"],
                  "kit": {"remote": f"file://{self.up}", "subdir": "kit", "sha": self.pin}}
        beta = PORT["skills/beta/SKILL.md"].replace("first.", "first, then /pstack:gamma.")
        self.port_commit({"upstream.json": json.dumps({"components": config}, indent=2) + "\n", "skills/beta/SKILL.md": beta,
                          "skills/gamma/SKILL.md": gamma.replace("/alpha, as (**beta**)", "/pstack:alpha, as (`pstack:beta`)")})
        self.assertEqual(self.run_tool("check"), (0, (
            f"pstack @ {self.pin[:7]} (1.0.0): 3 carried, 3 as upstream wrote them, 0 with port edits "
            "(scripts/upstream.py diff --component pstack --stat), 2 excluded, 5 port-only\n"
            f"kit @ {self.pin[:7]}: 1 carried, 1 as upstream wrote them, 0 with port edits "
            "(scripts/upstream.py diff --component kit --stat), 0 excluded, 5 port-only\nupstream check: 0 findings\n"), ""))
        for name in ("pstack", "kit"):
            self.assertEqual(self.run_tool("diff", "--component", name), (0, "", ""))
        target = self.upstream_commit({"agents/beta.md": BETA.replace("first.", "first, then /gamma twice.")})
        code, out, _ = self.run_tool("sync", "--component", "pstack", "--to", target)
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith(self.report(target, "updated, the port had upstream's text: 1", "  skills/beta/SKILL.md",
                                                   "companions to review: 1", "  notes/beta.txt")), out)
        self.assertEqual(self.read("skills/beta/SKILL.md"), beta.replace("/pstack:gamma.", "/pstack:gamma twice."))

    def commit_a_sync_that_keeps_the_version(self, *local: str) -> str:
        """Commit a sync of skills/beta, with an edit to each of `local`, and return the commit before it."""
        self.port_commit({"upstream.json": self.config(self.pin, companions={"skills/beta/": ["pstack_runner.py"]}),
                          "pstack_runner.py": "Paraphrases skills/beta.\n"})
        base = self.git(self.port, "rev-parse", "HEAD").stdout.strip()
        target = self.upstream_commit({"agents/beta.md": BETA.replace("first.", "first, then /beta.")})
        self.assertEqual(self.run_tool("sync", "--to", target)[0], 0)
        for path in local:
            with open(self.port / path, "a", encoding="utf-8") as f:
                f.write("Local edit.\n")
            self.git(self.port, "add", path)
        self.git(self.port, "commit", "-q", "--no-edit", "--cleanup=strip")
        self.assertEqual(self.read("plugin.yaml"), PORT["plugin.yaml"])
        return base

    def version_findings(self, base: str) -> list[str]:
        proc = subprocess.run([sys.executable, str(self.port / "scripts" / "check_port.py"), "--base", base],
                              cwd=self.port, env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.stderr, "")
        return [line for line in proc.stdout.splitlines() if line.startswith(("plugin.yaml: version", "--base"))]

    def test_check_port_lets_a_sync_keep_the_version(self):
        self.assertEqual(self.version_findings(self.commit_a_sync_that_keeps_the_version()), [])

    def test_check_port_counts_the_files_the_sync_changed_and_their_companions_as_the_sync(self):
        base = self.commit_a_sync_that_keeps_the_version("skills/beta/SKILL.md", "pstack_runner.py")
        self.assertEqual(self.version_findings(base), [])

    def test_check_port_wants_a_bump_for_a_local_change_beside_a_sync(self):
        base = self.commit_a_sync_that_keeps_the_version("skills/alpha/SKILL.md")
        self.assertEqual(self.version_findings(base), [
            f"plugin.yaml: version 1.0.0+hermes.2 is unchanged since {base}, but skills/alpha/SKILL.md changed; "
            "bump the +hermes.<N> part and add its entry under \"Port changes\" in PORTING.md"])

    def test_check_port_fails_when_it_cannot_read_upstream_for_a_moved_pin(self):
        base = self.commit_a_sync_that_keeps_the_version()
        shutil.rmtree(self.up)
        shutil.rmtree(Path(self.git(self.port, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip(),
                           "upstream-cache.git"))
        findings = self.version_findings(base)
        self.assertEqual(len(findings), 1, findings)
        self.assertTrue(findings[0].startswith(
            f"--base {base}: upstream.json moves a pin, so the check reads upstream to tell the sync's files apart, "
            "and that failed: git fetch "), findings)


if __name__ == "__main__":
    unittest.main()
