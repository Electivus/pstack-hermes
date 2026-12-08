"""Tests for scripts/check_port.py (stdlib unittest; run: python3 -m unittest discover -s tests)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "check_port.py"
BULLET = "- Keep the intent. End it when the skill is a user-facing command (`alpha`, `beta`). Others drop it.\n"
SENTENCE = " Runs only when the user invokes it."
OURS, BASE, THEIRS = "<" * 7 + " HEAD", "|" * 7 + " base", ">" * 7 + " theirs"

sys.path.insert(0, str(REPO / "scripts"))
import check_port  # noqa: E402
from support import Git  # noqa: E402


def run_check(root: Path, *args: str, env: dict[str, str] | None = None) -> tuple[int, list[str]]:
    proc = subprocess.run([sys.executable, str(root / "scripts" / "check_port.py"), *args],
                          capture_output=True, text=True, env=env)
    *findings, summary = proc.stdout.splitlines()
    assert summary.startswith("check_port: "), proc.stdout + proc.stderr
    return proc.returncode, findings


class TempTree(unittest.TestCase):
    def make_tree(self, porting: str, sentence_on: set[str]) -> Path:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        (root / "scripts").mkdir()
        shutil.copy(SCRIPT, root / "scripts" / "check_port.py")
        (root / "PORTING.md").write_text(porting, encoding="utf-8")
        (root / "upstream.json").write_text('{"components": {}}\n', encoding="utf-8")
        for name in ("alpha", "beta", "gamma"):
            (root / "skills" / name).mkdir(parents=True)
            desc = f"Use for /pstack:{name}." + (SENTENCE if name in sentence_on else "")
            (root / "skills" / name / "SKILL.md").write_text(
                f'---\nname: {name}\ndescription: "{desc}"\n---\nBody.\n', encoding="utf-8")
        return root


class UserCommandList(TempTree):
    def test_real_repo_is_clean(self):
        self.assertEqual(run_check(REPO), (0, []))

    def test_matching_tree_is_clean(self):
        self.assertEqual(run_check(self.make_tree(BULLET, {"alpha", "beta"})), (0, []))

    def test_listed_skill_without_sentence(self):
        root = self.make_tree(BULLET, {"alpha"})
        self.assertEqual(run_check(root), (1, [
            "skills/beta/SKILL.md: PORTING.md lists it as a user-facing command, but its description "
            "does not end with 'Runs only when the user invokes it.'",
        ]))

    def test_unlisted_skill_with_sentence(self):
        root = self.make_tree(BULLET, {"alpha", "beta", "gamma"})
        self.assertEqual(run_check(root), (1, [
            "skills/gamma/SKILL.md: description ends with 'Runs only when the user invokes it.', "
            "but PORTING.md does not list it as a user-facing command",
        ]))

    def test_missing_bullet(self):
        root = self.make_tree("# Porting\n\nNo list here.\n", {"alpha", "beta"})
        self.assertEqual(run_check(root), (1, [
            "PORTING.md: no user-facing command list found after 'the skill is a user-facing command'",
        ]))


class MechanicalRules(unittest.TestCase):
    SKILLS = {"alpha", "beta"}
    CHANGES = [
        ("skills/alpha/SKILL.md",
         "---\nname: alpha\nicon: x.svg\ndisable-model-invocation: true\ndescription: d\ncolor: red\nis_background: true\n---\nBody.\n",
         "---\nname: alpha\ndescription: d\n---\nBody.\n"),
        ("skills/alpha/SKILL.md", "---\nname: upstream-name\ndescription: d\n---\n", "---\nname: alpha\ndescription: d\n---\n"),
        ("skills/alpha/SKILL.md", '---\nname: alpha\ndescription: "Apply when x."\n---\n', '---\nname: alpha\ndescription: "Use when x."\n---\n'),
        ("skills/beta/references/r.md", "---\ndescription: Apply when x.\n---\n", "---\ndescription: Use when x.\n---\n"),
        ("docs/guide/a.md", "Run /alpha, then `/beta`.\n", "Run /pstack:alpha, then `/pstack:beta`.\n"),
        ("automations/a.md", "Per the how skill (**alpha**).\n", "Per the how skill (`pstack:alpha`).\n"),
        ("skills/alpha/SKILL.md", 'Run `playbooks/bug-fix.md`. Open file_path="playbooks/<title>.md".\n',
         'Run `references/playbook-bug-fix.md`. Open file_path="references/playbook-<title>.md".\n'),
        ("skills/alpha/references/r.md", "The Babysit playbook (`../playbooks/babysit.md`).\n",
         "The Babysit playbook (`../references/playbook-babysit.md`).\n"),
        ("docs/guide/a.md", "[Bug fix](../../skills/alpha/playbooks/bug-fix.md), [plan](../alpha/playbooks/multi-phase-plan.md).\n",
         "[Bug fix](../../skills/alpha/references/playbook-bug-fix.md), [plan](../alpha/references/playbook-multi-phase-plan.md).\n"),
        ("docs/guide/a.md", "The [playbook directory](../../skills/alpha/playbooks/) has the full set.\n",
         "The [playbook directory](../../skills/alpha/references/) has the full set.\n"),
    ]
    NO_OPS = [
        ("docs/a.md", "See skills/alpha/SKILL.md, ../alpha/, ~/.cursor/skills/alpha, and https://x/alpha.\n"),
        ("docs/a.md", "![Type /alpha in the chat](shot.png) then /gamma, /alphabet, /alpha-x, /alpha/x.\n"),
        ("docs/a.md", "Run /alpha (**alpha**). <!-- port: keep -->\n"),
        ("docs/a.md", "(**alpha**, **beta**) and (**gamma**).\n"),
        ("docs/a.md", "Body.\nname: other\ndescription: Apply when x.\n"),
        ("README.md", "Run /alpha.\n"),
        ("docs/UPSTREAM-README.md", "---\nicon: x\n---\nRun /alpha.\n"),
        ("skills/alpha/scripts/x.ts", "// Run /alpha.\n"),
        ("docs/a.md", "Twenty-three playbooks. Source playbooks. See myplaybooks/x.md and playbooks/.\n"),
        ("docs/a.md", "Upstream keeps `playbooks/feature.md`. <!-- port: keep -->\n"),
        ("skills/alpha/references/r.md", "Upstream runs `pstack/skills/alpha/playbooks/<x>.md` and `git show main:pstack/skills/alpha/playbooks/b.md`.\n"),
        ("docs/a.md", "See https://github.com/cursor/plugins/blob/main/pstack/skills/alpha/playbooks/feature.md.\n"),
        ("README.md", "See `playbooks/feature.md`.\n"),
        ("docs/UPSTREAM-README.md", "See `playbooks/feature.md`.\n"),
    ]

    def test_each_rule_rewrites_its_form(self):
        for rel, before, after in self.CHANGES:
            with self.subTest(rel=rel, before=before):
                self.assertEqual(check_port.apply_contract(rel, before, self.SKILLS), after)

    def test_forms_outside_the_rules_stay(self):
        for rel, text in self.NO_OPS:
            with self.subTest(rel=rel, text=text):
                self.assertEqual(check_port.apply_contract(rel, text, self.SKILLS), text)

    def test_no_skills_means_no_slash_rewrites(self):
        self.assertEqual(check_port.apply_contract("docs/a.md", "a / b /c\n", set()), "a / b /c\n")

    def test_idempotent(self):
        for rel, before, _ in self.CHANGES:
            with self.subTest(rel=rel, before=before):
                once = check_port.apply_contract(rel, before, self.SKILLS)
                self.assertEqual(check_port.apply_contract(rel, once, self.SKILLS), once)


class TreeFindings(TempTree):
    def test_slash_form_off_the_fixed_point(self):
        root = self.make_tree(BULLET, {"alpha", "beta"})
        (root / "docs").mkdir()
        (root / "docs" / "a.md").write_text("Intro.\nRun /alpha here.\n", encoding="utf-8")
        self.assertEqual(run_check(root), (1, [
            "docs/a.md:2: mechanical rule not applied: Run /alpha here. -> Run /pstack:alpha here.",
        ]))

    def test_cursor_frontmatter_key_off_the_fixed_point(self):
        root = self.make_tree(BULLET, {"alpha", "beta"})
        skill = root / "skills" / "gamma" / "SKILL.md"
        skill.write_text(skill.read_text(encoding="utf-8").replace("---\nBody", "icon: g.svg\n---\nBody"), encoding="utf-8")
        self.assertEqual(run_check(root), (1, [
            "skills/gamma/SKILL.md:4: mechanical rule not applied: icon: g.svg -> (line removed)",
        ]))

    def test_frontmatter_closing_at_end_of_file(self):
        root = self.make_tree(BULLET, {"alpha", "beta"})
        skill = root / "skills" / "gamma" / "SKILL.md"
        skill.write_text(skill.read_text(encoding="utf-8").replace("---\nBody.\n", "icon: g.svg\n---"), encoding="utf-8")
        self.assertEqual(run_check(root), (1, [
            "skills/gamma/SKILL.md:4: mechanical rule not applied: icon: g.svg -> (line removed)",
        ]))

    def test_conflict_markers_in_any_text_file(self):
        root = self.make_tree(BULLET, {"alpha", "beta"})
        conflicted = f"a\n{OURS}\nport\n{BASE}\nbase\n{'=' * 7}\nupstream\n{THEIRS}\n"
        (root / "skills" / "alpha" / "notes.md").write_text(conflicted, encoding="utf-8")
        (root / "tool.py").write_text(conflicted, encoding="utf-8")
        self.assertEqual(run_check(root), (1, [
            "skills/alpha/notes.md:2: unresolved merge conflict marker",
            "skills/alpha/notes.md:4: unresolved merge conflict marker",
            "skills/alpha/notes.md:8: unresolved merge conflict marker",
            "tool.py:2: unresolved merge conflict marker",
            "tool.py:4: unresolved merge conflict marker",
            "tool.py:8: unresolved merge conflict marker",
        ]))

    def test_setext_underline_is_not_a_marker(self):
        root = self.make_tree(BULLET, {"alpha", "beta"})
        (root / "skills" / "alpha" / "notes.md").write_text(f"Title\n{'=' * 7}\n", encoding="utf-8")
        self.assertEqual(run_check(root), (0, []))

    def test_a_skill_folder_outside_the_hermes_layout(self):
        root = self.make_tree(BULLET, {"alpha", "beta"})
        for rel in ("playbooks/feature.md", "references/r.md", "templates/t.md", "scripts/s.sh", "assets/a.png", "LICENSE"):
            (root / "skills" / "alpha" / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / "skills" / "alpha" / rel).write_text("x\n", encoding="utf-8")
        self.assertEqual(run_check(root), (1, [
            "skills/alpha/playbooks/: Hermes serves a skill's supporting files only from references/, templates/, "
            "scripts/ and assets/; move the folder under one of them and map its upstream path in upstream.json",
        ]))

    def test_a_playbooks_path_left_anywhere_the_port_ships(self):
        root = self.make_tree(BULLET, {"alpha", "beta"})
        files = {
            "skills/alpha/scripts/check.mjs": 'const MARKERS = ["playbooks/"];\n',
            "skills/alpha/scripts/node_modules/dep/x.js": "// playbooks/\n",
            "skills/alpha/references/r.md": "Run `playbooks/feature.md`.\n",
            "README.md": "Intro.\nSee `playbooks/feature.md`.\nUpstream keeps `playbooks/`. <!-- port: keep -->\n",
            "docs/UPSTREAM-README.md": "See `playbooks/feature.md`.\n",
            "docs/guide/a.md": "Twenty-three playbooks, all in `references/playbook-<title>.md`.\n",
        }
        for rel, text in files.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8")
        stale = "names a playbooks/ path; a playbook lives at references/playbook-<title>.md"
        self.assertEqual(run_check(root), (1, [
            f"README.md:2: {stale}",
            "skills/alpha/references/r.md:1: mechanical rule not applied: Run `playbooks/feature.md`. -> "
            "Run `references/playbook-feature.md`.",
            f"skills/alpha/references/r.md:1: {stale}",
            f"skills/alpha/scripts/check.mjs:1: {stale}",
        ]))


class SkillsFromOutsidePstack(TempTree):
    def docs_tree(self, text: str) -> Path:
        root = self.make_tree(BULLET, {"alpha", "beta"})
        (root / "docs").mkdir()
        (root / "docs" / "a.md").write_text(text, encoding="utf-8")
        return root

    def test_a_name_written_as_a_skill_needs_a_skill_directory(self):
        root = self.docs_tree(
            "Use `browser_exec` with the bundled **dogfood** skill.\n"
            "Code cleanup is Hermes's bundled `simplify-code` skill.\n"
            "Drive it through the **dogfood** and **computer-use** skills.\n"
            "Follow the optional Hermes skill **humanizer**.\n"
            'Call `skill_view(name="systematic-debugging")` first.\n'
            "Use the **create-skill** skill. <!-- port: keep -->\n")
        named = [(1, "dogfood"), (2, "simplify-code"), (3, "computer-use"), (3, "dogfood"), (4, "humanizer"),
                 (5, "systematic-debugging"), (6, "create-skill")]
        self.assertEqual(run_check(root), (1, [
            f"docs/a.md:{line}: names {name} as a skill, but skills/{name}/ does not exist; "
            f"name a Hermes tool or a pstack skill" for line, name in named]))

    def test_pstack_skills_hermes_tools_and_the_listed_exception_pass(self):
        root = self.docs_tree(
            "Run the **alpha** skill (`pstack:alpha`), then the **alpha** and **beta** skills.\n"
            "Use `browser_exec`, or `computer_use` for a native desktop app.\n"
            "Follow the optional **hermes-agent-skill-authoring** skill.\n"
            'Call `skill_view(name="hermes-agent-skill-authoring")`, then `skill_view(name="pstack:beta")`.\n'
            "A project `verify-*` skill wins. Use whatever simulator-driving skill the repo has.\n"
            "A step marked **blocked** waits. Dogfood the build before review.\n")
        self.assertEqual(run_check(root), (0, []))


class KeptUpstreamTerms(TempTree):
    def test_a_listed_file_keeps_only_its_listed_term(self):
        root = self.make_tree(BULLET, {"alpha", "beta"})
        ui = "- UI behavior: `control-ui`, screenshots, or browser traces."
        (root / "skills" / "verify-this").mkdir()
        (root / "skills" / "verify-this" / "SKILL.md").write_text(
            f'---\nname: verify-this\ndescription: "Use for testing."\n---\n{ui}\nSpawn it with the Task tool.\n', encoding="utf-8")
        (root / "skills" / "gamma" / "SKILL.md").write_text(
            f'---\nname: gamma\ndescription: "Use for /pstack:gamma."\n---\n{ui}\n', encoding="utf-8")
        self.assertEqual(run_check(root), (1, [
            f"skills/gamma/SKILL.md:5: Cursor team-kit skill; see mechanism map: {ui}",
            "skills/verify-this/SKILL.md:6: Cursor Task tool; use the Spawning procedure: Spawn it with the Task tool.",
        ]))


class UpstreamPin(TempTree):
    def pinned_tree(self, plugin_version: str) -> Path:
        root = self.make_tree(BULLET, {"alpha", "beta"})
        component = {"remote": "https://example.com/up", "subdir": "pstack", "sha": "abc1234" + "0" * 33,
                     "version": "1.2.0", "version_from": "plugin.json"}
        (root / "upstream.json").write_text(json.dumps({"components": {"pstack": component}}, indent=2) + "\n", encoding="utf-8")
        (root / "plugin.yaml").write_text(f'name: pstack\nversion: "{plugin_version}"\n', encoding="utf-8")
        return root

    def test_plugin_yaml_version_follows_upstream_json(self):
        finding = "plugin.yaml: version must be \"1.2.0+hermes.<N>\" with N >= 1, after upstream.json's pstack version"
        for version, expected in (("1.2.0+hermes.3", (0, [])), ("1.1.0+hermes.3", (1, [finding])), ("1.2.0+hermes.0", (1, [finding]))):
            with self.subTest(version=version):
                self.assertEqual(run_check(self.pinned_tree(version)), expected)

    def test_pin_restated_in_prose(self):
        root = self.pinned_tree("1.2.0+hermes.1")
        (root / "README.md").write_text("# Port\n\nTracks `cursor/plugins@abc1234`.\n", encoding="utf-8")
        (root / "skills" / "alpha" / "notes.md").write_text("Pinned at abc1234.\n", encoding="utf-8")
        (root / "docs").mkdir()
        (root / "docs" / "UPSTREAM-README.md").write_text("Upstream at abc1234.\n", encoding="utf-8")
        self.assertEqual(run_check(root), (1, [
            "README.md:3: restates the pstack pin abc1234; point at upstream.json instead",
            "skills/alpha/notes.md:1: restates the pstack pin abc1234; point at upstream.json instead",
        ]))

    def test_conflict_marker_labels_are_not_restated_pins(self):
        root = self.pinned_tree("1.2.0+hermes.1")
        label = "(chore(upstream): sync pstack 0000000 (1.1.0) -> abc1234 (1.2.0))"
        (root / "skills" / "alpha" / "notes.md").write_text(
            f"{OURS}\nport\n{'|' * 7} parent of 1111111 {label}\nbase\n{'=' * 7}\nupstream\n{'>' * 7} 1111111 {label}\n",
            encoding="utf-8")
        self.assertEqual(run_check(root), (1, [
            "skills/alpha/notes.md:1: unresolved merge conflict marker",
            "skills/alpha/notes.md:3: unresolved merge conflict marker",
            "skills/alpha/notes.md:7: unresolved merge conflict marker",
        ]))

    def test_missing_upstream_json(self):
        root = self.make_tree(BULLET, {"alpha", "beta"})
        (root / "upstream.json").unlink()
        self.assertEqual(run_check(root), (1, ["upstream.json: missing; restore it from git"]))


class VersionBump(TempTree):
    """Three past changes to files the plugin loads kept plugin.yaml's version, and a fourth got its bump only late."""

    def committed_tree(self) -> tuple[Path, Git]:
        root = self.make_tree(BULLET, {"alpha", "beta"})
        (root / "plugin.yaml").write_text('name: pstack\nversion: "1.0.0+hermes.1"\n', encoding="utf-8")
        for rel in ("__init__.py", "automations/benny/blueprints.json", "tests/test_x.py", "docs/guide/a.md"):
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text("one\n", encoding="utf-8")
        home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, home)
        git = Git(home)
        git(root, "init", "-q")
        git(root, "add", "-A")
        git(root, "commit", "-qm", "base")
        return root, git

    def check_after(self, *edits: str, bump: bool = False) -> tuple[int, list[str]]:
        root, git = self.committed_tree()
        for rel in edits:
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            with open(root / rel, "a", encoding="utf-8") as f:
                f.write("two\n")
        if bump:
            (root / "plugin.yaml").write_text('name: pstack\nversion: "1.0.0+hermes.2"\n', encoding="utf-8")
        git(root, "add", "-A")
        git(root, "commit", "-qm", "change")
        return run_check(root, "--base", "HEAD^", env=git.env)

    def test_a_change_the_plugin_loads_needs_a_bump(self):
        for rel in ("skills/alpha/SKILL.md", "skills/alpha/references/new.md", "__init__.py", "pstack_runner.py",
                    "automations/benny/blueprints.json", "assets/logo.png", "plugin.yaml"):
            with self.subTest(rel=rel):
                self.assertEqual(self.check_after(rel), (1, [
                    f"plugin.yaml: version 1.0.0+hermes.1 is unchanged since HEAD^, but {rel} changed; "
                    "bump the +hermes.<N> part and add its entry under \"Port changes\" in PORTING.md"]))

    def test_the_bump_clears_it(self):
        self.assertEqual(self.check_after("skills/alpha/SKILL.md", "__init__.py", bump=True), (0, []))

    def test_files_the_plugin_does_not_load_need_no_bump(self):
        self.assertEqual(self.check_after("README.md", "PORTING.md", "docs/guide/a.md", "tests/test_x.py",
                                          "scripts/upstream.py", ".github/workflows/ci.yml",
                                          ".agents/skills/verify/SKILL.md"), (0, []))

    def test_an_uncommitted_file_counts(self):
        root, git = self.committed_tree()
        (root / "skills" / "alpha" / "references").mkdir()
        (root / "skills" / "alpha" / "references" / "new.md").write_text("New.\n", encoding="utf-8")
        code, findings = run_check(root, "--base", "HEAD", env=git.env)
        self.assertEqual((code, [f.split(",")[0] for f in findings]),
                         (1, ["plugin.yaml: version 1.0.0+hermes.1 is unchanged since HEAD"]))
        self.assertIn("skills/alpha/references/new.md changed", findings[0])

    def test_a_base_git_cannot_read_is_a_finding(self):
        root, git = self.committed_tree()
        code, findings = run_check(root, "--base", "no-such-rev", env=git.env)
        self.assertEqual(code, 1)
        self.assertEqual(len(findings), 1)
        self.assertTrue(findings[0].startswith("--base no-such-rev: "), findings)

    def clone(self, source: Path, git: Git, depth: int) -> Path:
        clone = Path(tempfile.mkdtemp()) / "clone"
        self.addCleanup(shutil.rmtree, clone.parent)
        git(clone.parent, "clone", "-q", f"--depth={depth}", source.as_uri(), str(clone))
        return clone

    def test_the_first_commit_of_a_repository_has_no_base_to_compare(self):
        """A repository recreated as one parentless commit runs CI on its first push to main with --base HEAD^1."""
        root, git = self.committed_tree()
        for where, checkout in ((root, "full clone"), (self.clone(root, git, 2), "fetch-depth: 2")):
            for base in ("HEAD^1", "HEAD^", "HEAD~1"):
                with self.subTest(checkout=checkout, base=base):
                    self.assertEqual(run_check(where, "--base", base, env=git.env), (0, []))

    def test_a_shallow_clone_without_the_parent_is_a_finding(self):
        root, git = self.committed_tree()
        (root / "__init__.py").write_text("changed\n", encoding="utf-8")
        git(root, "commit", "-qam", "change")
        code, findings = run_check(self.clone(root, git, 1), "--base", "HEAD^1", env=git.env)
        self.assertEqual(code, 1)
        self.assertEqual(len(findings), 1)
        self.assertTrue(findings[0].startswith("--base HEAD^1: "), findings)

    def test_without_base_the_version_is_not_compared(self):
        root, git = self.committed_tree()
        (root / "__init__.py").write_text("changed\n", encoding="utf-8")
        self.assertEqual(run_check(root, env=git.env), (0, []))


if __name__ == "__main__":
    unittest.main()
