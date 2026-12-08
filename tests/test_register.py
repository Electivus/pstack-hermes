from __future__ import annotations

import unittest

from support import ROOT, FakeCtx, load_plugin

SKILL_DIRS = sorted(p.name for p in (ROOT / "skills").iterdir() if (p / "SKILL.md").is_file())


def required_tools(frontmatter: dict) -> list:
    return ((frontmatter.get("metadata") or {}).get("hermes") or {}).get("requires_tools", [])


def register(config: dict) -> FakeCtx:
    ctx = FakeCtx(config)
    load_plugin().register(ctx)
    return ctx


class RegisterTest(unittest.TestCase):
    def test_entry_index_lists_only_poteto_mode_and_setup_pstack(self):
        ctx = register({})
        listed = {name for name, fm in ctx.skills.items() if "pstack_unlisted_skill" not in required_tools(fm)}
        self.assertEqual(listed, {"poteto-mode", "setup-pstack"})
        self.assertEqual(sorted(ctx.skills), SKILL_DIRS)

    def test_all_index_lists_every_skill(self):
        ctx = register({"index": "all"})
        hidden = [name for name, fm in ctx.skills.items() if "pstack_unlisted_skill" in required_tools(fm)]
        self.assertEqual(hidden, [])
        self.assertEqual(sorted(ctx.skills), SKILL_DIRS)

    def test_routing_section_follows_the_setting(self):
        self.assertEqual(list(register({}).sections), ["pstack.routing"])
        self.assertEqual(register({"routing": False}).sections, {})

    def test_cli_command_and_blueprints(self):
        ctx = register({})
        self.assertEqual(ctx.cli, ["pstack"])
        self.assertEqual(ctx.commands, ["pstack"])
        self.assertEqual(ctx.blueprints, ["benny-triage", "benny-reproduce"])


if __name__ == "__main__":
    unittest.main()
