from __future__ import annotations

import argparse
import contextlib
import errno
import io
import json
import logging
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from support import HERMES_RELOAD, ROOT, FakeCtx, GatewayStub, hermes_config, hermes_home, load_plugin

PLUGIN = "pstack_plugin_under_test"
V1, V2 = "1.0.0+hermes.1", "2.0.0+hermes.1"
HOW = "---\nname: how\ndescription: \"Use when how.\"\n---\n\n# How\n\none\ntwo\nthree\nfour\nfive\n"
TREE = {
    "how/SKILL.md": HOW,
    "how/references/walkthrough.md": "walk\n",
    "why/SKILL.md": "---\nname: why\ndescription: \"Use when why.\"\n---\n\n# Why\n",
    "tdd/SKILL.md": "---\nname: tdd\ndescription: \"Use when tdd.\"\n---\n\n# TDD\n",
    "tdd/scripts/run.sh": "#!/bin/sh\necho ok\n",
}
IGNORED = {"tdd/scripts/node_modules/dep/index.js": "dep\n", "tdd/scripts/__pycache__/x.cpython-314.pyc": "pyc",
           "how/.DS_Store": "finder\n"}
LOAD = '  load: skill_view("pstack:<name>")'
READ_ONLY_CONTRACT = [LOAD, "  edit: read-only (hermes pstack skills on makes an editable copy)",
                      "  slash: /pstack:<name>"]
EDITABLE_CONTRACT = [LOAD, '  edit: skill_manage name "pstack/<name>"', "  slash: /<name>"]
NO_GATEWAY = "# no running gateway answered; if one is running, hermes gateway restart applies this"
OFF_TAIL = ["# hermes pstack skills on brings it back", NO_GATEWAY]
RELOADED = {"reloaded": True, "home": "/served/home", "plugins": ["pstack"], "activations": [], "adapters_rewired": 0}
OPEN_SESSIONS = "# open sessions keep the skills they loaded at start"
RELOADED_ON = ["# the running gateway reloaded pstack: new sessions use the copy", OPEN_SESSIONS]
RELOADED_OFF = ["# the running gateway reloaded pstack: new sessions use the plugin skills", OPEN_SESSIONS]
INDEX_NOTE = "# index: entry has no effect on the copy; every pstack skill is listed"
KEPT_HINT = ("# sync reports a kept file again until it can apply the plugin's change; "
             "hermes pstack skills sync --resolved <path> keeps the copy's version instead")


def write_tree(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)


def snapshot(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


class SkillsCase(unittest.TestCase):
    REAL_GATEWAY_SEAM = False

    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.tmp = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.plugin_dir = self.tmp / "plugin"
        self.source = self.plugin_dir / "skills"
        write_tree(self.source, {**TREE, **IGNORED})
        (self.source / "tdd/scripts/run.sh").chmod(0o755)
        self.plugin = load_plugin(real_gateway_seam=self.REAL_GATEWAY_SEAM)
        stack.enter_context(mock.patch.object(self.plugin, "SKILLS_DIR", self.source))
        stack.enter_context(mock.patch.object(self.plugin, "VERSION", V1))
        stack.enter_context(hermes_home(self.home))
        quiet = logging.NullHandler()
        logging.getLogger(PLUGIN).addHandler(quiet)
        stack.callback(logging.getLogger(PLUGIN).removeHandler, quiet)
        self.live = self.home / "skills" / "pstack"
        self.state_dir = self.home / "pstack" / "skills"
        self.saved = self.state_dir / "saved"
        self.base = self.state_dir / "base"

    def register(self, **config) -> FakeCtx:
        ctx = FakeCtx(config)
        self.plugin.register(ctx)
        return ctx

    def cli(self, *argv: str, **config) -> tuple[int, str, str]:
        ctx = self.register(**config)
        parser = argparse.ArgumentParser()
        ctx.setup_fn(parser)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ctx.handler_fn(parser.parse_args(["skills", *argv]))
        return code, out.getvalue(), err.getvalue()

    def skills(self, *argv: str, index: str = "all") -> list[str]:
        code, out, err = self.cli(*argv, index=index)
        self.assertEqual((code, err), (0, ""), out)
        return out.splitlines()

    def refused(self, *argv: str) -> str:
        code, out, err = self.cli(*argv)
        self.assertEqual((code, out), (2, ""), err)
        self.assertTrue(err.startswith("pstack: "), err)
        return err

    def slash(self, ctx: FakeCtx) -> str:
        with hermes_config({}):
            return ctx.slash("")

    def plugin_skill_names(self) -> set[str]:
        return {"how", "tdd", "why"}

    def editable_head(self, skills: int = 3, version: str = V1) -> str:
        return f"pstack skills: editable copy at {self.live} ({skills} skills, from pstack {version})"

    def edit(self, rel: str, old: str, new: str, root: Path | None = None) -> None:
        path = (root or self.live) / rel
        text = path.read_text()
        self.assertIn(old, text)
        path.write_text(text.replace(old, new))


class PluginMode(SkillsCase):
    def test_status_prints_the_read_only_contract_and_creates_nothing(self):
        for argv in ((), ("status",)):
            with self.subTest(argv=argv):
                self.assertEqual(self.skills(*argv), ["pstack skills: plugin, read-only", *READ_ONLY_CONTRACT])
        self.assertEqual(list(self.home.iterdir()), [])
        ctx = self.register()
        self.assertEqual(set(ctx.skills), self.plugin_skill_names())
        self.assertNotIn("pstack.skills", ctx.sections)

    def test_off_and_sync_without_a_copy(self):
        self.assertEqual(self.skills("off"), ["pstack skills: plugin, read-only", *READ_ONLY_CONTRACT, "# already off"])
        self.assertIn("no editable copy to sync; hermes pstack skills on makes one", self.refused("sync"))
        self.assertEqual(list(self.home.iterdir()), [])

    def test_bare_hermes_pstack_lists_skills(self):
        ctx = self.register()
        parser = argparse.ArgumentParser()
        ctx.setup_fn(parser)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ctx.handler_fn(parser.parse_args([]))
        self.assertIn("{roles,set,unset,budget,reset,detect,probe,run,skills}", out.getvalue())


class On(SkillsCase):
    def test_on_copies_the_plugin_skills_byte_for_byte_into_a_real_directory(self):
        self.assertEqual(self.skills("on"), [self.editable_head(), *EDITABLE_CONTRACT, NO_GATEWAY])
        self.assertTrue(self.live.is_dir() and not self.live.is_symlink())
        copied = snapshot(self.live)
        self.assertEqual(json.loads(copied.pop(".pstack-edition")), {"schema": 1})
        self.assertEqual(copied, {rel: text.encode() for rel, text in TREE.items()})
        self.assertEqual(stat.S_IMODE((self.live / "tdd/scripts/run.sh").stat().st_mode), 0o755)
        self.assertEqual(snapshot(self.source), {rel: t.encode() for rel, t in {**TREE, **IGNORED}.items()})

    def test_the_next_session_serves_the_copy_with_zero_plugin_skills(self):
        self.skills("on")
        for config in ({}, {"routing": False}):
            with self.subTest(config=config):
                ctx = self.register(**config)
                self.assertEqual(ctx.skills, {})
                self.assertEqual(ctx.sections["pstack.skills"].splitlines(), [
                    f"pstack skills are an editable copy in this profile at {self.live}.",
                    'load: skill_view("pstack:<name>")',
                    'edit: skill_manage name "pstack/<name>" (it rejects "pstack:<name>")',
                    "slash: /<name> (not /pstack:<name>)",
                    f"A ../../<path> link in a pstack skill points into the plugin: {self.plugin_dir}/<path>.",
                ])
                self.assertEqual("pstack.routing" in ctx.sections, config.get("routing", True))
                self.assertEqual((ctx.cli, ctx.commands, ctx.blueprints),
                                 (["pstack"], ["pstack"], ["benny-triage", "benny-reproduce"]))

    def test_slash_command_follows_the_session_mode(self):
        plugin_first = self.slash(self.register()).splitlines()[0]
        self.assertEqual(plugin_first, "pstack skills load as `pstack:<name>`; start with `/pstack:poteto-mode <task>`.")
        self.skills("on")
        text = self.slash(self.register())
        self.assertEqual(text.splitlines()[0], "pstack skills are an editable copy (`hermes pstack skills`); "
                                               "start with `/poteto-mode <task>`.")
        for line in EDITABLE_CONTRACT:
            self.assertIn(line.strip(), text.splitlines())
        self.assertIn("# budget: default (session reasoning level)", text)
        self.assertNotIn("/pstack:", text.replace("(not /pstack:<name>)", ""))

    def test_on_twice_and_off_twice_change_nothing_the_second_time(self):
        self.skills("on")
        self.edit("how/SKILL.md", "one", "one (lesson)")
        before = snapshot(self.home)
        self.assertEqual(self.skills("on")[-1], "# already on")
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(self.skills("off")[-2:], OFF_TAIL)
        parked = snapshot(self.home)
        off = self.skills("off")
        self.assertEqual(off[-1], "# already off")
        self.assertEqual(snapshot(self.home), parked)

    def test_skills_commands_never_write_plugin_settings(self):
        ctx = FakeCtx({"index": "entry", "routing": True, "models": {"bug-fix": ["codex"]}, "budget": "large"})
        self.plugin.register(ctx)
        parser = argparse.ArgumentParser()
        ctx.setup_fn(parser)
        before = json.dumps(ctx.config, sort_keys=True)
        with contextlib.redirect_stdout(io.StringIO()):
            for action in ("status", "on", "sync", "off", "on"):
                self.assertEqual(ctx.handler_fn(parser.parse_args(["skills", action])), 0)
        self.assertEqual(json.dumps(ctx.config, sort_keys=True), before)


class OffAndOn(SkillsCase):
    def test_off_parks_the_copy_and_the_next_session_lists_plugin_skills(self):
        self.skills("on")
        self.edit("how/SKILL.md", "two", "two (lesson)")
        parked = f"pstack skills: plugin, read-only; your copy is parked at {self.saved} (1 edited, 0 added, 0 deleted)"
        self.assertEqual(self.skills("off"), [parked, *READ_ONLY_CONTRACT, *OFF_TAIL])
        self.assertFalse(os.path.lexists(self.live))
        self.assertIn("two (lesson)", (self.saved / "how/SKILL.md").read_text())
        self.assertTrue((self.saved / ".pstack-edition").is_file())
        ctx = self.register()
        self.assertEqual(set(ctx.skills), self.plugin_skill_names())
        self.assertNotIn("pstack.skills", ctx.sections)
        self.assertEqual(self.skills(), [parked, *READ_ONLY_CONTRACT, "# hermes pstack skills on brings it back"])
        self.assertIn("parked at", self.refused("sync"))

    def test_on_restores_the_parked_copy_with_its_edits_and_names_a_newer_plugin(self):
        self.skills("on")
        self.edit("how/SKILL.md", "two", "two (lesson)")
        write_tree(self.live, {"how/references/lesson.md": "learned\n"})
        shutil.rmtree(self.live / "why")
        self.skills("off")
        write_tree(self.source, {"how/references/walkthrough.md": "walk v2\n"})
        self.plugin.VERSION = V2
        restored = self.skills("on")
        self.assertEqual(restored, [
            self.editable_head(skills=2), *EDITABLE_CONTRACT,
            "edited: how/SKILL.md", "added: how/references/lesson.md", "deleted: why/SKILL.md",
            f"# compare with the plugin tree the copy last matched: diff -ru {self.base} {self.live}",
            f"# the plugin is at {V2}, the copy last matched {V1}: hermes pstack skills sync brings the plugin's "
            "skill changes in",
            NO_GATEWAY])
        self.assertIn("two (lesson)", (self.live / "how/SKILL.md").read_text())
        self.assertEqual((self.live / "how/references/walkthrough.md").read_text(), "walk\n")
        self.assertFalse((self.live / "why").exists())
        self.assertFalse(os.path.lexists(self.saved))


class Status(SkillsCase):
    def test_status_lists_edited_added_and_deleted_files_and_a_working_diff_command(self):
        self.skills("on")
        self.edit("how/SKILL.md", "three", "three (lesson)")
        write_tree(self.live, {"how/references/new.md": "new\n"})
        shutil.rmtree(self.live / "why")
        compare = f"# compare with the plugin tree the copy last matched: diff -ru {self.base} {self.live}"
        lines = self.skills()
        self.assertEqual(lines, [self.editable_head(skills=2), *EDITABLE_CONTRACT, "edited: how/SKILL.md",
                                 "added: how/references/new.md", "deleted: why/SKILL.md", compare])
        diff = subprocess.run(shlex.split(compare.split(": ", 1)[1]), capture_output=True, text=True)
        self.assertEqual(diff.returncode, 1, diff.stderr)
        self.assertIn("+three (lesson)", diff.stdout)

    def test_index_note_and_name_clash_lines(self):
        self.skills("on")
        write_tree(self.home / "skills", {
            "research/how/SKILL.md": "---\nname: how\ndescription: \"Mine.\"\n---\n",
            "notes/other/SKILL.md": "---\nname: why\ndescription: \"Also mine.\"\n---\n",
            "notes/unrelated/SKILL.md": "---\nname: unrelated\ndescription: \"Fine.\"\n---\n",
        })
        clash = '# name clash: {} is also {}; edit pstack\'s with skill_manage name "pstack/{}"'
        lines = self.skills(index="entry")
        self.assertEqual(lines[4:], [clash.format("how", self.home / "skills/research/how", "how"),
                                     clash.format("why", self.home / "skills/notes/other", "why"), INDEX_NOTE])
        self.assertNotIn(INDEX_NOTE, self.skills(index="all"))

    def test_the_stale_line_follows_the_plugin_version_everywhere(self):
        self.skills("on")
        self.plugin.VERSION = V2
        stale = (f"# the plugin is at {V2}, the copy last matched {V1}: hermes pstack skills sync brings the "
                 "plugin's skill changes in")
        self.assertEqual(self.skills(), [self.editable_head(), *EDITABLE_CONTRACT, stale])
        ctx = self.register()
        self.assertEqual(ctx.sections["pstack.skills"].splitlines()[-1],
                         f"The copy matches pstack {V1}; the plugin is at {V2}. If a pstack skill looks out of date, "
                         "tell the user that `hermes pstack skills sync` brings the plugin's skill changes in.")
        self.assertIn(stale, self.slash(ctx).splitlines())
        self.skills("sync")
        ctx = self.register()
        self.assertEqual(self.skills(), [self.editable_head(version=V2), *EDITABLE_CONTRACT])
        self.assertNotIn("matches pstack", ctx.sections["pstack.skills"])
        self.assertNotIn(stale, self.slash(ctx).splitlines())


class Sync(SkillsCase):
    def setUp(self):
        super().setUp()
        self.skills("on")
        self.plugin.VERSION = V2

    def synced(self, updated: int, merged: int, kept: int) -> str:
        return f"synced pstack {V1} -> {V2}: {updated} updated, {merged} merged, {kept} kept local"

    def kept(self, rel: str, copy: str = "", plugin: str = "") -> str:
        if not (copy or plugin):
            return f"kept local: {rel} (compare: diff {self.source}/{rel} {self.live}/{rel})"
        return f"kept local: {rel} (copy: {copy or f'{self.live}/{rel}'}; plugin: {plugin or f'{self.source}/{rel}'})"

    def again(self, *kept: str) -> list[str]:
        return [f"synced pstack {V2} -> {V2}: 0 updated, 0 merged, {len(kept)} kept local", *kept, KEPT_HINT]

    def conflict(self) -> None:
        self.edit("how/SKILL.md", "three", "three (lesson)")
        self.edit("how/SKILL.md", "three", "three (plugin)", root=self.source)
        self.assertEqual(self.skills("sync"), [self.synced(0, 0, 1), self.kept("how/SKILL.md"), KEPT_HINT, NO_GATEWAY])

    def test_untouched_files_take_the_plugin_version(self):
        write_tree(self.source, {"how/references/walkthrough.md": "walk v2\n", "arena/SKILL.md": "# Arena\n"})
        self.assertEqual(self.skills("sync"), [self.synced(2, 0, 0), NO_GATEWAY])
        copied = snapshot(self.live)
        copied.pop(".pstack-edition")
        self.assertEqual(copied, {rel: (self.source / rel).read_bytes() for rel in [*TREE, "arena/SKILL.md"]})
        self.assertEqual(self.skills(), [self.editable_head(skills=4, version=V2), *EDITABLE_CONTRACT])

    def test_edits_that_do_not_overlap_merge(self):
        self.edit("how/SKILL.md", "one", "one (lesson)")
        self.edit("how/SKILL.md", "five", "five (plugin)", root=self.source)
        self.assertEqual(self.skills("sync"), [self.synced(0, 1, 0), NO_GATEWAY])
        self.assertEqual((self.live / "how/SKILL.md").read_text(),
                         HOW.replace("one", "one (lesson)").replace("five", "five (plugin)"))
        self.assertIn("edited: how/SKILL.md", self.skills())

    def test_a_conflicting_edit_is_kept_without_conflict_markers(self):
        self.edit("how/SKILL.md", "three", "three (lesson)")
        self.edit("how/SKILL.md", "three", "three (plugin)", root=self.source)
        self.assertEqual(self.skills("sync"), [
            self.synced(0, 0, 1),
            f"kept local: how/SKILL.md (compare: diff {self.source}/how/SKILL.md {self.live}/how/SKILL.md)", KEPT_HINT,
            NO_GATEWAY])
        self.assertEqual((self.live / "how/SKILL.md").read_text(), HOW.replace("three", "three (lesson)"))
        self.assertFalse(any(b"<<<<<<<" in data for data in snapshot(self.live).values()))
        before = snapshot(self.home)
        self.assertEqual(self.skills("sync"), self.again(self.kept("how/SKILL.md")))
        self.assertEqual(snapshot(self.home), before)

    def test_a_kept_file_comes_up_until_the_copy_takes_the_plugin_change(self):
        self.conflict()
        self.edit("how/SKILL.md", "three (lesson)", "three (plugin)")
        self.assertEqual(self.skills("sync"), [f"synced pstack {V2} -> {V2}: 0 updated, 0 merged, 0 kept local"])
        self.assertEqual(self.skills("sync"), [f"pstack skills: the copy already matches pstack {V2}"])
        self.assertEqual(self.skills(), [self.editable_head(version=V2), *EDITABLE_CONTRACT])

    def test_a_kept_file_the_copy_reverts_takes_the_plugin_version(self):
        self.conflict()
        self.edit("how/SKILL.md", "three (lesson)", "three")
        self.assertEqual(self.skills("sync"), [f"synced pstack {V2} -> {V2}: 1 updated, 0 merged, 0 kept local",
                                               NO_GATEWAY])
        self.assertEqual((self.live / "how/SKILL.md").read_text(), HOW.replace("three", "three (plugin)"))
        self.assertEqual(self.skills("sync"), [f"pstack skills: the copy already matches pstack {V2}"])

    def test_resolved_keeps_the_copy_and_ends_the_report(self):
        self.conflict()
        resolved = HOW.replace("three", "three (plugin) (lesson)")
        (self.live / "how/SKILL.md").write_text(resolved)
        self.assertEqual(self.skills("sync"), self.again(self.kept("how/SKILL.md")))
        self.assertEqual(self.skills("sync", "--resolved", "how/SKILL.md"), [
            f"synced pstack {V2} -> {V2}: 0 updated, 0 merged, 0 kept local",
            "resolved, the copy keeps its version: how/SKILL.md"])
        self.assertEqual((self.live / "how/SKILL.md").read_text(), resolved)
        self.assertEqual(self.skills("sync"), [f"pstack skills: the copy already matches pstack {V2}"])
        self.plugin.VERSION = V3 = "3.0.0+hermes.1"
        self.edit("how/SKILL.md", "# How", "# How (plugin)", root=self.source)
        self.assertEqual(self.skills("sync"), [f"synced pstack {V2} -> {V3}: 0 updated, 1 merged, 0 kept local",
                                               NO_GATEWAY])
        self.assertEqual((self.live / "how/SKILL.md").read_text(), resolved.replace("# How", "# How (plugin)"))

    def test_resolved_refuses_a_path_this_sync_does_not_keep(self):
        self.conflict()
        before = snapshot(self.home)
        walk = "how/references/walkthrough.md"
        self.assertIn(walk, self.refused("sync", "--resolved", walk))
        self.assertIn("--resolved", self.refused("status", "--resolved", "how/SKILL.md"))
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(self.skills("sync"), self.again(self.kept("how/SKILL.md")))

    def test_a_later_release_does_not_merge_over_a_plugin_change_the_copy_kept_out(self):
        self.conflict()
        self.plugin.VERSION = V3 = "3.0.0+hermes.1"
        self.edit("how/SKILL.md", "# How", "# How (plugin)", root=self.source)
        self.assertEqual(self.skills("sync"), [f"synced pstack {V2} -> {V3}: 0 updated, 0 merged, 1 kept local",
                                               self.kept("how/SKILL.md"), KEPT_HINT, NO_GATEWAY])
        self.assertEqual((self.live / "how/SKILL.md").read_text(), HOW.replace("three", "three (lesson)"))

    def test_a_dropped_file_goes_unless_the_copy_edited_it(self):
        self.edit("how/references/walkthrough.md", "walk", "walk (lesson)")
        shutil.rmtree(self.source / "why")
        (self.source / "how/references/walkthrough.md").unlink()
        self.assertEqual(self.skills("sync"), [
            self.synced(1, 0, 1), self.kept("how/references/walkthrough.md", plugin="dropped"), KEPT_HINT, NO_GATEWAY])
        self.assertFalse((self.live / "why").exists())
        self.assertEqual((self.live / "how/references/walkthrough.md").read_text(), "walk (lesson)\n")
        self.assertIn("edited: how/references/walkthrough.md", self.skills())
        self.assertEqual(self.skills("sync"), self.again(self.kept("how/references/walkthrough.md", plugin="dropped")))

    def test_a_second_sync_changes_nothing(self):
        write_tree(self.source, {"how/references/walkthrough.md": "walk v2\n"})
        self.skills("sync")
        before = snapshot(self.home)
        self.assertEqual(self.skills("sync"), [f"pstack skills: the copy already matches pstack {V2}"])
        self.assertEqual(snapshot(self.home), before)

    def test_a_file_written_during_sync_keeps_the_new_write(self):
        write_tree(self.source, {"how/references/walkthrough.md": "walk v2\n"})
        target = self.live / "how/references/walkthrough.md"
        real_plan = sys.modules[f"{PLUGIN}.pstack_skills"]._plan

        def plan_then_agent_writes(*args):
            steps = real_plan(*args)
            target.write_text("walk (agent)\n")
            return steps

        with mock.patch(f"{PLUGIN}.pstack_skills._plan", plan_then_agent_writes):
            lines = self.skills("sync")
        self.assertEqual(lines, [self.synced(0, 0, 0), "changed during sync, not applied: how/references/walkthrough.md",
                                 "# run hermes pstack skills sync again to bring them in", NO_GATEWAY])
        self.assertEqual(target.read_text(), "walk (agent)\n")
        self.assertEqual(self.skills("sync")[0], f"synced pstack {V2} -> {V2}: 0 updated, 0 merged, 1 kept local")

    def test_the_next_sync_finishes_a_sync_that_crashed_between_the_copy_and_its_base(self):
        write_tree(self.source, {"how/references/walkthrough.md": "walk v2\n"})
        copy = self.live / "how/references/walkthrough.md"
        real_put, writes = sys.modules[f"{PLUGIN}.pstack_skills"]._put, []

        def crash_before_the_second_write(root, rel, data, mode):
            if rel == "how/references/walkthrough.md":
                writes.append(root)
                if len(writes) == 2:
                    raise OSError(errno.EIO, os.strerror(errno.EIO), str(root / rel))
            real_put(root, rel, data, mode)

        with mock.patch(f"{PLUGIN}.pstack_skills._put", crash_before_the_second_write):
            self.assertIn(os.strerror(errno.EIO), self.refused("sync"))
        written = copy.stat().st_ino
        self.assertEqual(self.skills("sync")[0], self.synced(0, 0, 0))
        self.assertEqual((copy.read_text(), copy.stat().st_ino), ("walk v2\n", written))
        self.assertEqual(self.skills(), [self.editable_head(version=V2), *EDITABLE_CONTRACT])
        self.assertEqual(self.skills("sync"), [f"pstack skills: the copy already matches pstack {V2}"])

    def test_a_symlink_in_the_copy_where_the_plugin_adds_a_file_is_kept(self):
        outside = self.tmp / "outside.md"
        outside.write_text("mine\n")
        link = self.live / "how/lesson.md"
        link.symlink_to(outside)
        write_tree(self.source, {"how/lesson.md": "plugin lesson\n"})
        lines = self.skills("sync")
        self.assertTrue(link.is_symlink(), "sync replaced the copy's symlink")
        self.assertEqual((os.readlink(link), outside.read_text()), (str(outside), "mine\n"))
        kept = self.kept("how/lesson.md", copy=f"a symlink, ls -l {self.live}/how/lesson.md")
        self.assertEqual(lines, [self.synced(0, 0, 1), kept, KEPT_HINT, NO_GATEWAY])
        self.assertEqual(self.skills("sync"), self.again(kept))

    def test_a_directory_in_the_copy_where_the_plugin_adds_a_file_is_kept(self):
        write_tree(self.live, {"how/lesson.md/notes.md": "mine\n"})
        write_tree(self.source, {"how/lesson.md": "plugin lesson\n"})
        before = snapshot(self.live / "how/lesson.md")
        kept = self.kept("how/lesson.md", copy=f"a directory, ls -lR {self.live}/how/lesson.md")
        self.assertEqual(self.skills("sync"), [self.synced(0, 0, 1), kept, KEPT_HINT, NO_GATEWAY])
        self.assertTrue((self.live / "how/lesson.md").is_dir())
        self.assertEqual(snapshot(self.live / "how/lesson.md"), before)
        self.assertEqual(self.skills("sync"), self.again(kept))

    def test_sync_writes_nothing_through_a_symlinked_directory_in_the_copy(self):
        outside = self.tmp / "outside"
        write_tree(outside, {"mine.md": "mine\n"})
        (self.live / "how/notes").symlink_to(outside, target_is_directory=True)
        write_tree(self.source, {"how/notes/new.md": "plugin note\n"})
        lines = self.skills("sync")
        self.assertEqual(snapshot(outside), {"mine.md": b"mine\n"}, "sync wrote through the copy's symlink")
        self.assertTrue((self.live / "how/notes").is_symlink())
        self.assertEqual(lines, [
            self.synced(0, 0, 1),
            self.kept("how/notes/new.md", copy=f"a symlink at how/notes, ls -l {self.live}/how/notes"), KEPT_HINT,
            NO_GATEWAY])

    def test_the_plugin_can_turn_a_file_into_a_directory(self):
        (self.source / "how/references/walkthrough.md").unlink()
        write_tree(self.source, {"how/references/walkthrough.md/steps.md": "step\n"})
        self.assertEqual(self.skills("sync"), [self.synced(2, 0, 0), NO_GATEWAY])
        self.assertEqual((self.live / "how/references/walkthrough.md/steps.md").read_text(), "step\n")

    def test_the_plugin_can_turn_a_directory_into_a_file(self):
        shutil.rmtree(self.source / "how/references")
        write_tree(self.source, {"how/references": "now a file\n"})
        self.assertEqual(self.skills("sync"), [self.synced(2, 0, 0), NO_GATEWAY])
        self.assertEqual((self.live / "how/references").read_text(), "now a file\n")
        self.assertEqual(self.skills("sync"), [f"pstack skills: the copy already matches pstack {V2}"])

    def test_a_directory_the_plugin_turns_into_a_file_stays_when_the_copy_edited_a_file_in_it(self):
        self.edit("how/references/walkthrough.md", "walk", "walk (lesson)")
        shutil.rmtree(self.source / "how/references")
        write_tree(self.source, {"how/references": "now a file\n"})
        kept = (self.kept("how/references/walkthrough.md",
                          plugin=f"a file at how/references, ls -l {self.source}/how/references"),
                self.kept("how/references", copy=f"a directory, ls -lR {self.live}/how/references"))
        self.assertEqual(self.skills("sync"), [self.synced(0, 0, 2), *kept, KEPT_HINT, NO_GATEWAY])
        self.assertEqual((self.live / "how/references/walkthrough.md").read_text(), "walk (lesson)\n")
        self.assertEqual(self.skills("sync"), self.again(*kept))

    def test_a_directory_the_plugin_turns_into_a_file_stays_when_the_copy_added_a_file_in_it(self):
        write_tree(self.live, {"how/references/mine.md": "mine\n"})
        shutil.rmtree(self.source / "how/references")
        write_tree(self.source, {"how/references": "now a file\n"})
        kept = self.kept("how/references", copy=f"a directory, ls -lR {self.live}/how/references")
        self.assertEqual(self.skills("sync"), [self.synced(1, 0, 1), kept, KEPT_HINT, NO_GATEWAY])
        self.assertEqual(snapshot(self.live / "how/references"), {"mine.md": b"mine\n"})
        self.assertEqual(self.skills("sync"), self.again(kept))

    def assert_untracked_entry_keeps_the_directory(self, make) -> None:
        make(self.live / "how/references")
        shutil.rmtree(self.source / "how/references")
        write_tree(self.source, {"how/references": "now a file\n"})
        kept = self.kept("how/references", copy=f"a directory, ls -lR {self.live}/how/references")
        self.assertEqual(self.skills("sync"), [self.synced(1, 0, 1), kept, KEPT_HINT, NO_GATEWAY])
        self.assertEqual(self.skills("sync"), self.again(kept))

    def test_a_dotfile_keeps_a_directory_the_plugin_turns_into_a_file(self):
        self.assert_untracked_entry_keeps_the_directory(lambda d: (d / ".DS_Store").write_text("finder\n"))

    def test_an_empty_directory_keeps_a_directory_the_plugin_turns_into_a_file(self):
        self.assert_untracked_entry_keeps_the_directory(lambda d: (d / "empty").mkdir())

    def test_a_file_the_copy_added_where_the_plugin_adds_a_directory_is_kept(self):
        write_tree(self.live, {"how/extra": "mine\n"})
        write_tree(self.source, {"how/extra/y.md": "plugin\n"})
        kept = self.kept("how/extra/y.md", copy=f"a file at how/extra, ls -l {self.live}/how/extra")
        self.assertEqual(self.skills("sync"), [self.synced(0, 0, 1), kept, KEPT_HINT, NO_GATEWAY])
        self.assertEqual((self.live / "how/extra").read_text(), "mine\n")
        self.assertEqual(self.skills("sync"), self.again(kept))

    def test_a_file_the_plugin_turns_into_a_directory_stays_when_the_copy_edited_it(self):
        walk = "how/references/walkthrough.md"
        self.edit(walk, "walk", "walk (lesson)")
        (self.source / walk).unlink()
        write_tree(self.source, {f"{walk}/steps.md": "step\n"})
        kept = (self.kept(walk, plugin=f"a directory, ls -lR {self.source}/{walk}"),
                self.kept(f"{walk}/steps.md", copy=f"a file at {walk}, ls -l {self.live}/{walk}"))
        self.assertEqual(self.skills("sync"), [self.synced(0, 0, 2), *kept, KEPT_HINT, NO_GATEWAY])
        self.assertEqual((self.live / walk).read_text(), "walk (lesson)\n")
        self.assertEqual(self.skills("sync"), self.again(*kept))

    def test_a_file_both_sides_turned_into_a_directory_takes_the_plugin_files(self):
        walk = "how/references/walkthrough.md"
        (self.live / walk).unlink()
        write_tree(self.live, {f"{walk}/mine.md": "mine\n"})
        (self.source / walk).unlink()
        write_tree(self.source, {f"{walk}/steps.md": "step\n"})
        self.assertEqual(self.skills("sync"), [self.synced(1, 0, 0), NO_GATEWAY])
        self.assertEqual(snapshot(self.live / walk), {"mine.md": b"mine\n", "steps.md": b"step\n"})
        self.assertEqual(self.skills("sync"), [f"pstack skills: the copy already matches pstack {V2}"])

    def test_a_file_both_sides_dropped_under_a_file_of_the_copy_is_not_reported(self):
        shutil.rmtree(self.live / "how/references")
        write_tree(self.live, {"how/references": "mine\n"})
        shutil.rmtree(self.source / "how/references")
        self.assertEqual(self.skills("sync"), [self.synced(0, 0, 0), NO_GATEWAY])
        self.assertEqual((self.live / "how/references").read_text(), "mine\n")

    def test_a_write_under_a_file_an_agent_kept_during_sync_is_not_applied(self):
        walk = "how/references/walkthrough.md"
        (self.source / walk).unlink()
        write_tree(self.source, {f"{walk}/steps.md": "step\n"})
        real_plan = sys.modules[f"{PLUGIN}.pstack_skills"]._plan

        def plan_then_agent_writes(*args):
            steps = real_plan(*args)
            (self.live / walk).write_text("walk (agent)\n")
            return steps

        with mock.patch(f"{PLUGIN}.pstack_skills._plan", plan_then_agent_writes):
            lines = self.skills("sync")
        self.assertEqual(lines, [self.synced(0, 0, 0), f"changed during sync, not applied: {walk}",
                                 f"changed during sync, not applied: {walk}/steps.md",
                                 "# run hermes pstack skills sync again to bring them in", NO_GATEWAY])
        self.assertEqual((self.live / walk).read_text(), "walk (agent)\n")

    def test_a_file_the_copy_deleted_stays_deleted_when_the_plugin_changes_it(self):
        (self.live / "how/references/walkthrough.md").unlink()
        write_tree(self.source, {"how/references/walkthrough.md": "walk v2\n"})
        self.assertEqual(self.skills("sync"), [
            self.synced(0, 0, 1), self.kept("how/references/walkthrough.md", copy="deleted"), KEPT_HINT, NO_GATEWAY])
        self.assertFalse((self.live / "how/references/walkthrough.md").exists())

    def test_a_symlink_made_during_sync_is_left_alone(self):
        outside = self.tmp / "outside.md"
        outside.write_text("mine\n")
        link = self.live / "how/lesson.md"
        write_tree(self.source, {"how/lesson.md": "plugin lesson\n"})
        real_plan = sys.modules[f"{PLUGIN}.pstack_skills"]._plan

        def plan_then_agent_links(*args):
            steps = real_plan(*args)
            link.symlink_to(outside)
            return steps

        with mock.patch(f"{PLUGIN}.pstack_skills._plan", plan_then_agent_links):
            lines = self.skills("sync")
        self.assertTrue(link.is_symlink(), "sync replaced a symlink made while it ran")
        self.assertEqual(outside.read_text(), "mine\n")
        self.assertEqual(lines, [self.synced(0, 0, 0), "changed during sync, not applied: how/lesson.md",
                                 "# run hermes pstack skills sync again to bring them in", NO_GATEWAY])


class Conflicts(SkillsCase):
    def assert_refused_and_untouched(self, occupant: Path, *, serves_copy: bool = False):
        before = snapshot(self.tmp)
        link = os.readlink(occupant) if occupant.is_symlink() else None
        for action in ("on", "off", "sync"):
            with self.subTest(action=action):
                self.assertIn(str(occupant), self.refused(action))
        self.assertEqual(snapshot(self.tmp), before)
        self.assertEqual(os.readlink(occupant) if occupant.is_symlink() else None, link)
        with self.assertLogs(PLUGIN, "WARNING") as logs:
            ctx = self.register()
        self.assertIn(str(occupant), logs.output[0])
        if serves_copy:
            self.assertEqual(ctx.skills, {})
            self.assertIn("pstack.skills", ctx.sections)
        else:
            self.assertEqual(set(ctx.skills), self.plugin_skill_names())
            self.assertNotIn("pstack.skills", ctx.sections)
        status = self.skills()
        self.assertTrue(status[0].startswith(f"pstack skills: conflict, "), status)
        self.assertEqual(status[1:4], EDITABLE_CONTRACT if serves_copy else READ_ONLY_CONTRACT)
        self.assertTrue(status[-1].startswith("# move "), status)

    def test_foreign_occupants_refuse_every_change_and_keep_plugin_skills(self):
        outside = self.tmp / "outside"
        write_tree(outside, {"how/SKILL.md": "# Not pstack's\n"})
        cases = {
            "foreign directory": lambda: write_tree(self.live, {"how/SKILL.md": "# Mine\n"}),
            "foreign symlink": lambda: self.live.symlink_to(outside, target_is_directory=True),
            "link to the plugin tree": lambda: self.live.symlink_to(self.source, target_is_directory=True),
            "dangling symlink": lambda: self.live.symlink_to(self.tmp / "gone", target_is_directory=True),
            "file": lambda: self.live.write_text("not a directory\n"),
            "unknown marker schema": lambda: write_tree(self.live, {".pstack-edition": '{"schema": 2}\n'}),
            "boolean marker schema": lambda: write_tree(self.live, {".pstack-edition": '{"schema": true}\n'}),
        }
        for name, make in cases.items():
            with self.subTest(case=name):
                self.live.parent.mkdir(parents=True, exist_ok=True)
                make()
                self.assert_refused_and_untouched(self.live)
                if self.live.is_symlink() or self.live.is_file():
                    self.live.unlink()
                else:
                    shutil.rmtree(self.live)

    def test_a_foreign_saved_slot_refuses_too(self):
        write_tree(self.saved, {"how/SKILL.md": "# Someone's\n"})
        self.assert_refused_and_untouched(self.saved)

    def test_two_editions_refuse_changes_and_serve_the_live_one(self):
        self.skills("on")
        shutil.copytree(self.live, self.saved, symlinks=True)
        self.edit("how/SKILL.md", "one", "one (parked lesson)", root=self.saved)
        self.assert_refused_and_untouched(self.live, serves_copy=True)
        self.assertEqual(self.skills()[0], f"pstack skills: conflict, both {self.live} and {self.saved} hold a "
                                           "pstack edition")

    def test_a_staging_dir_from_another_run_is_never_removed(self):
        write_tree(self.state_dir, {".stage-foreign/sentinel": "keep me\n", "base/junk.md": "old\n"})
        (self.state_dir / "base.json").write_text('{"version": "0.0.1"}\n')
        self.assertEqual(self.skills()[0], "pstack skills: plugin, read-only")
        self.assertEqual(self.skills("on"), [self.editable_head(), *EDITABLE_CONTRACT, NO_GATEWAY])
        self.assertEqual((self.state_dir / ".stage-foreign/sentinel").read_text(), "keep me\n")
        self.assertEqual(sorted(p.name for p in self.state_dir.glob(".stage-*")), [".stage-foreign"])
        self.assertEqual(snapshot(self.base), {rel: text.encode() for rel, text in TREE.items()})
        self.assertEqual(json.loads((self.state_dir / "base.json").read_text()), {"version": V1})

    def test_a_directory_created_at_the_live_path_during_on_is_left_alone(self):
        real_copy = sys.modules[f"{PLUGIN}.pstack_skills"]._copy

        def copy_while_someone_creates_the_category(src, dst):
            self.live.mkdir(parents=True, exist_ok=True)
            real_copy(src, dst)

        with mock.patch(f"{PLUGIN}.pstack_skills._copy", copy_while_someone_creates_the_category):
            self.assertIn(f"{self.live} appeared", self.refused("on"))
        self.assertEqual(list(self.live.iterdir()), [])
        self.assertTrue(self.skills()[0].startswith(f"pstack skills: conflict, {self.live} is a directory without"))

    def test_a_move_across_filesystems_is_refused_and_keeps_the_copy(self):
        self.skills("on")
        exdev = OSError(errno.EXDEV, "Invalid cross-device link")
        with mock.patch(f"{PLUGIN}.pstack_skills.os.rename", side_effect=exdev):
            self.assertIn("different filesystems", self.refused("off"))
        self.assertTrue((self.live / ".pstack-edition").is_file())
        self.assertFalse(os.path.lexists(self.saved))
        self.assertEqual(self.skills()[0], self.editable_head())

    def test_a_failed_publish_leaves_plugin_mode_and_the_next_on_finishes(self):
        real_rename = os.rename

        def rename(src, dst):
            if Path(dst) == self.live:
                raise OSError(errno.EXDEV, "Invalid cross-device link")
            return real_rename(src, dst)

        with mock.patch(f"{PLUGIN}.pstack_skills.os.rename", side_effect=rename):
            self.assertIn("different filesystems", self.refused("on"))
        self.assertFalse(os.path.lexists(self.live))
        self.assertEqual(self.skills(), ["pstack skills: plugin, read-only", *READ_ONLY_CONTRACT])
        self.assertEqual(list(self.state_dir.glob(".stage-*")), [])
        self.assertEqual(self.skills("on")[0], self.editable_head())


class EditionLifecycle(SkillsCase):
    def test_an_emptied_edition_stays_an_edition(self):
        self.skills("on")
        for child in [p for p in self.live.iterdir() if p.is_dir()]:
            shutil.rmtree(child)
        self.assertEqual(sorted(os.listdir(self.live)), [".pstack-edition"])
        ctx = self.register()
        self.assertEqual(ctx.skills, {})
        self.assertIn("pstack.skills", ctx.sections)
        self.assertEqual(self.skills()[:4], [self.editable_head(skills=0), *EDITABLE_CONTRACT])
        self.skills("off")
        self.skills("on")
        self.assertEqual(sorted(os.listdir(self.live)), [".pstack-edition"])

    def test_two_homes_are_independent(self):
        self.skills("on")
        self.edit("how/SKILL.md", "one", "one (home A)")
        other = self.tmp / "other-home"
        other.mkdir()
        with hermes_home(other):
            self.assertEqual(self.skills()[0], "pstack skills: plugin, read-only")
            self.assertEqual(set(self.register().skills), self.plugin_skill_names())
            self.skills("on")
            self.assertEqual((other / "skills/pstack/how/SKILL.md").read_text(), HOW)
        self.assertIn("one (home A)", (self.live / "how/SKILL.md").read_text())


class GatewayReload(SkillsCase):
    @property
    def gateway(self) -> GatewayStub:
        return self.plugin._reload_gateway

    def test_on_names_each_answer_of_the_running_gateway(self):
        restart = "hermes gateway restart applies this"
        cases = [
            (RELOADED, RELOADED_ON),
            ({"reloaded": False, "error": "home is not served by this gateway"},
             [f"# the running gateway did not reload plugins (home is not served by this gateway): {restart}"]),
            ({"reloaded": False}, [f"# the running gateway did not reload plugins (no reason given): {restart}"]),
            (None, [NO_GATEWAY]),
        ]
        for n, (answer, tail) in enumerate(cases):
            home = self.tmp / f"home-{n}"
            with self.subTest(answer=answer), hermes_home(home):
                self.gateway.answer, self.gateway.calls = answer, 0
                self.assertEqual(self.skills("on"), [
                    f"pstack skills: editable copy at {home}/skills/pstack (3 skills, from pstack {V1})",
                    *EDITABLE_CONTRACT, *tail])
                self.assertEqual(self.gateway.calls, 1)

    def test_off_after_a_reload_says_new_sessions_use_the_plugin_skills(self):
        self.skills("on")
        self.gateway.answer = RELOADED
        self.assertEqual(self.skills("off"), [
            f"pstack skills: plugin, read-only; your copy is parked at {self.saved} (0 edited, 0 added, 0 deleted)",
            *READ_ONLY_CONTRACT, "# hermes pstack skills on brings it back", *RELOADED_OFF])
        self.assertEqual(self.gateway.calls, 2)

    def test_a_sync_that_wrote_reloads_the_gateway(self):
        self.skills("on")
        self.gateway.answer = RELOADED
        reloaded = "# the running gateway reloaded pstack: new sessions see this sync"
        write_tree(self.source, {"how/references/walkthrough.md": "walk v2\n"})
        self.plugin.VERSION = V2
        self.assertEqual(self.skills("sync"), [f"synced pstack {V1} -> {V2}: 1 updated, 0 merged, 0 kept local",
                                               reloaded])
        self.plugin.VERSION = "3.0.0+hermes.1"
        self.assertEqual(self.skills("sync"), [f"synced pstack {V2} -> 3.0.0+hermes.1: 0 updated, 0 merged, "
                                               "0 kept local", reloaded])
        self.assertEqual(self.gateway.calls, 3)

    def test_a_sync_that_only_reports_kept_files_asks_no_gateway(self):
        self.skills("on")
        self.edit("how/SKILL.md", "three", "three (lesson)")
        self.edit("how/SKILL.md", "three", "three (plugin)", root=self.source)
        self.plugin.VERSION = V2
        self.gateway.answer = RELOADED
        self.assertEqual(self.skills("sync")[-1], "# the running gateway reloaded pstack: new sessions see this sync")
        self.assertEqual(self.gateway.calls, 2)
        self.assertEqual(self.skills("sync")[-1], KEPT_HINT)
        self.assertEqual(self.skills("sync", "--resolved", "how/SKILL.md")[-1],
                         "resolved, the copy keeps its version: how/SKILL.md")
        self.assertEqual(self.gateway.calls, 2)

    def test_a_command_that_changes_nothing_asks_no_gateway(self):
        self.skills()
        self.assertEqual(self.skills("off")[-1], "# already off")
        self.refused("sync")
        self.assertEqual(self.gateway.calls, 0)
        self.skills("on")
        self.assertEqual(self.skills("on")[-1], "# already on")
        self.assertEqual(self.skills("sync"), [f"pstack skills: the copy already matches pstack {V1}"])
        self.skills()
        self.assertEqual(self.gateway.calls, 1)
        self.skills("off")
        self.assertEqual(self.skills("off")[-1], "# already off")
        self.refused("sync")
        write_tree(self.live, {"how/SKILL.md": "# Mine\n"})
        self.refused("on")
        self.assertEqual(self.gateway.calls, 2)

    def test_every_loaded_plugin_starts_with_a_stub_and_hermes_with_a_fake(self):
        self.assertIsInstance(load_plugin()._reload_gateway, GatewayStub)
        self.assertIs(sys.modules["hermes_cli.plugins_activation"].reload_running_gateway, HERMES_RELOAD)


class RealGatewaySeam(SkillsCase):
    REAL_GATEWAY_SEAM = True

    def setUp(self):
        super().setUp()
        for name, value in (("answer", None), ("error", None), ("calls", 0)):
            patcher = mock.patch.object(HERMES_RELOAD, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_answer_of_reload_running_gateway_reaches_the_output(self):
        HERMES_RELOAD.answer = RELOADED
        self.assertEqual(self.skills("on")[-2:], RELOADED_ON)
        self.assertEqual(HERMES_RELOAD.calls, 1)

    def test_a_missing_or_failing_hermes_is_no_answer(self):
        HERMES_RELOAD.error = RuntimeError("control socket closed")
        self.assertEqual(self.skills("on")[-1], NO_GATEWAY)
        HERMES_RELOAD.error, HERMES_RELOAD.answer = None, "reloaded"
        self.assertEqual(self.skills("off")[-1], NO_GATEWAY)
        with mock.patch.dict(sys.modules, {"hermes_cli.plugins_activation": None}):
            self.assertEqual(self.skills("on")[-1], NO_GATEWAY)
        self.assertEqual(HERMES_RELOAD.calls, 2)


class RealTree(unittest.TestCase):
    def test_the_copy_holds_exactly_the_tracked_skill_files(self):
        with tempfile.TemporaryDirectory() as tmp, hermes_home(Path(tmp).resolve()):
            plugin = load_plugin()
            try:
                listed = plugin.runner._git(ROOT, "ls-files", "-z", "skills").split("\0")
            except (OSError, subprocess.CalledProcessError):
                self.skipTest("not a git checkout")
            tracked = {path[len("skills/"):] for path in listed if path}
            if not tracked:
                self.skipTest("no tracked skills")
            ctx = FakeCtx({})
            plugin.register(ctx)
            parser = argparse.ArgumentParser()
            ctx.setup_fn(parser)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(ctx.handler_fn(parser.parse_args(["skills", "on"])), 0)
            live = Path(tmp).resolve() / "skills" / "pstack"
            copied = {p.relative_to(live).as_posix() for p in live.rglob("*") if p.is_file()} - {".pstack-edition"}
            self.assertEqual(copied, tracked)
            for rel in tracked:
                self.assertEqual((live / rel).read_bytes(), (ROOT / "skills" / rel).read_bytes(), rel)


if __name__ == "__main__":
    unittest.main()
