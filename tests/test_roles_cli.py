from __future__ import annotations

import argparse
import contextlib
import copy
import io
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from typing import NamedTuple
from unittest import mock

from support import FakeCtx, hermes_config, hermes_home, load_plugin

PLUGIN = "pstack_plugin_under_test"
load_plugin()
WORKSTREAMS = ("workstreams",)

OPUS = "hermes:anthropic/claude-opus-5-5"
SOL = "hermes:openai-codex/gpt-6.1-sol"
GROK = "hermes:xai-oauth/grok-4.7"
PANEL = [OPUS, SOL, GROK]
MODELS = {"hardest tasks": [OPUS], "interrogate reviewers": PANEL,
          "arena cross-judge pool": PANEL, "arena runners": [OPUS, GROK]}
RETIRED_ROLES = ("how explorer", "how explainer", "why investigators", "why synthesizer", "architect runners")
RETIRED_SAVED = {**{role: [OPUS] for role in RETIRED_ROLES[:-1]}, "architect runners": [OPUS, SOL]}
OPTIONS = [
    {"name": "sonnet", "description": "Everyday work.", "provider": "anthropic", "model": "claude-sonnet-5-5"},
    {"name": "opus", "description": "Hard design work.", "provider": "anthropic", "model": "claude-opus-5-5"},
    {"name": "sol", "description": "Another family.", "provider": "openai-codex", "model": "gpt-6.1-sol"},
    {"name": "grok", "description": "A third family.", "provider": "xai-oauth", "model": "grok-4.7"},
]
FIX = "# to dispatch them through delegate_task: "
DELEGATE_SKILL = "pstack:poteto-agent"
DELEGATE = f'skills=["{DELEGATE_SKILL}"]'
PREAMBLE = f"Load the {DELEGATE_SKILL} skill with skill_view and follow it before any work."
GOAL = "start the goal with the poteto-agent preamble"
WORKER = f"Read {load_plugin().SKILLS_DIR}/poteto-mode/worker.md before anything else."
READ_ONLY_NOTE = ("READ-ONLY TASK. Do not modify, create, or delete files in the repository. "
                  "Do not commit, push, or change git state. Report findings only.")


def delegation(backend: str | None = None, options=OPTIONS, default: str | None = "sonnet") -> dict:
    model_map = {"options": copy.deepcopy(options), **({"default": default} if default else {})}
    return {"delegation": {**({"backend": backend} if backend else {}), "backends": {"model_map": model_map}}}


MODEL_MAP = delegation("model_map")


def plugin_ctx(models, budget, plugins=(), ctx_class=FakeCtx):
    ctx = ctx_class({"models": dict(models), "budget": budget}, plugins)
    load_plugin().register(ctx)
    return ctx


class Cli:
    def __init__(self, models=MODELS, budget="", plugins=(), ctx_class=FakeCtx):
        self.ctx = plugin_ctx(models, budget, plugins, ctx_class)
        self.parser = argparse.ArgumentParser()
        self.ctx.setup_fn(self.parser)

    def __call__(self, *argv, config=None, written=None) -> tuple[int, str]:
        out = io.StringIO()
        with hermes_config(config or {}, written), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = self.ctx.handler_fn(self.parser.parse_args(list(argv)))
        return code, out.getvalue()


def run(config, *argv, models=MODELS, budget="", written=None, plugins=()) -> tuple[int, str]:
    return Cli(models, budget, plugins)(*argv, config=config, written=written)


def pstack(config, *argv, **kwargs) -> str:
    code, out = run(config, *argv, **kwargs)
    assert code == 0, (argv, out)
    return out


def fixes(table: str) -> list[str]:
    return [line[len(FIX):] for line in table.splitlines() if line.startswith(FIX)]


def commands(fix: str) -> list[list[str]]:
    found: list[list[str]] = [[]]
    for token in shlex.split(fix):
        if token == "&&":
            found.append([])
        else:
            found[-1].append(token)
    return found


def apply(fix: str, config: dict) -> dict:
    """Writes each `hermes config set <key> <value>` of the fix the way Hermes does. A [...] or {...} value parses as
    YAML, which JSON is, and any other value stays text."""
    config = copy.deepcopy(config)
    for argv in commands(fix):
        assert argv[:3] == ["hermes", "config", "set"] and len(argv) == 5, argv
        *parents, leaf = argv[3].split(".")
        node = config
        for key in parents:
            node = node.setdefault(key, {})
        node[leaf] = json.loads(argv[4]) if argv[4].startswith(("[", "{")) else argv[4]
    return config


def role_line(table: str, role: str) -> str:
    return next(line for line in table.splitlines() if line.startswith(f"{role}:"))


class RoleLines(unittest.TestCase):
    def test_a_runner_with_a_matching_option_spawns_on_that_option(self):
        self.assertEqual(pstack(MODEL_MAP, "roles", "--role", "interrogate reviewers").splitlines(),
                         [f"{OPUS}  delegate_task option=opus", f"{SOL}  delegate_task option=sol",
                          f"{GROK}  delegate_task option=grok"])
        self.assertEqual(pstack(MODEL_MAP, "roles", "--role", "arena runners").splitlines(),
                         [f"{OPUS}  delegate_task option=opus", f"{GROK}  delegate_task option=grok"])

    def test_inherit_uses_delegate_task_and_cli_runners_use_hermes_pstack_run_on_any_backend(self):
        models = {"swarm workers": ["inherit", "codex@high", "claude"]}
        for config in (MODEL_MAP, delegation(), {}):
            with self.subTest(config=config):
                self.assertEqual(pstack(config, "roles", "--role", "swarm workers", models=models).splitlines(),
                                 ["inherit  delegate_task", "codex@high  hermes pstack run", "claude  hermes pstack run"])

    def test_the_reasoning_effort_is_part_of_the_match(self):
        opus_max = {"name": "opus-max", "description": "Hardest work.", "provider": "anthropic",
                    "model": "claude-opus-5-5", "reasoning_effort": "max"}
        config = delegation("model_map", [*OPTIONS, opus_max])
        models = {"interrogate reviewers": [f"{OPUS}@max", f"{OPUS}@high", OPUS]}
        self.assertEqual(pstack(config, "roles", "--role", "interrogate reviewers", models=models).splitlines(),
                         [f"{OPUS}@max  delegate_task option=opus-max",
                          f"{OPUS}@high  hermes pstack run (no model_map option for {OPUS}@high)",
                          f"{OPUS}  delegate_task option=opus"])
        self.assertEqual(pstack(config, "roles", "--role", "hardest tasks", budget="unlimited").splitlines(),
                         [f"{OPUS}@max  delegate_task option=opus-max ({GOAL})"])

    def test_a_backend_other_than_model_map_sends_hermes_runners_through_hermes_pstack_run(self):
        for backend, shown in ((None, "default"), ("profile_routes", "profile_routes")):
            with self.subTest(backend=backend):
                self.assertEqual(
                    pstack(delegation(backend), "roles", "--role", "interrogate reviewers").splitlines(),
                    [f"{spec}  hermes pstack run (delegation.backend is {shown}, not model_map)" for spec in PANEL])

    def test_only_options_the_backend_offers_can_match(self):
        options = [
            {"name": "opus", "provider": "anthropic", "model": "claude-opus-5-5"},
            {"name": "sol", "description": "Older model.", "provider": "openai-codex", "model": "gpt-6"},
            {"name": "sol", "description": "Repeated name.", "provider": "openai-codex", "model": "gpt-6.1-sol"},
            {"name": "grok", "description": "No provider or base_url.", "model": "grok-4.7"},
            "not a mapping",
        ]
        config = delegation("model_map", options, default=None)
        self.assertEqual(pstack(config, "roles", "--role", "interrogate reviewers").splitlines(),
                         [f"{spec}  hermes pstack run (no model_map option for {spec})" for spec in PANEL])
        self.assertIn("# delegation.backend: model_map (1 option, no default)", pstack(config, "roles"))

    def test_spec_shows_how_specs_other_than_the_roles_would_spawn(self):
        self.assertEqual(
            pstack(MODEL_MAP, "roles", "--role", "hardest tasks", "--spec", f"{OPUS}@max", "--spec", SOL).splitlines(),
            [f"{OPUS}@max  hermes pstack run {DELEGATE} (no model_map option for {OPUS}@max)",
             f"{SOL}  delegate_task option=sol ({GOAL})"])
        code, out = run(MODEL_MAP, "roles", "--spec", SOL)
        self.assertEqual(code, 2, out)


class RolesTable(unittest.TestCase):
    def test_header_names_the_backend_and_counts_its_options(self):
        cases = ((MODEL_MAP, "model_map (4 options, default sonnet)"),
                 (delegation("model_map", default=None), "model_map (4 options, no default)"),
                 (delegation("model_map", default="haiku"), "model_map (4 options, no default)"),
                 (delegation(), "default (model_map has 4 options)"),
                 ({}, "default (model_map has 0 options)"))
        for config, header in cases:
            with self.subTest(header=header):
                self.assertEqual(pstack(config, "roles").splitlines()[1], f"# delegation.backend: {header}")

    def test_no_fix_once_every_hermes_runner_has_an_option(self):
        table = pstack(MODEL_MAP, "roles")
        self.assertEqual(fixes(table), [])
        self.assertTrue(role_line(table, "interrogate reviewers").endswith("(panel of 3, delegate_task)"))

    def test_fix_adds_one_option_per_runner_and_switches_the_backend(self):
        table = pstack({}, "roles")
        self.assertIn(f"# delegation.backend is default, not model_map, so these run through hermes pstack run: "
                      f"{OPUS}, {GROK}, {SOL}", table.splitlines())
        [fix] = fixes(table)
        options, backend = commands(fix)
        self.assertEqual(options[:4], ["hermes", "config", "set", "delegation.backends.model_map.options"])
        self.assertEqual(json.loads(options[4]), [
            {"name": "claude-opus-5-5", "description": "claude-opus-5-5 on anthropic. Added by pstack.",
             "provider": "anthropic", "model": "claude-opus-5-5"},
            {"name": "grok-4.7", "description": "grok-4.7 on xai-oauth. Added by pstack.",
             "provider": "xai-oauth", "model": "grok-4.7"},
            {"name": "gpt-6.1-sol", "description": "gpt-6.1-sol on openai-codex. Added by pstack.",
             "provider": "openai-codex", "model": "gpt-6.1-sol"},
        ])
        self.assertEqual(backend, ["hermes", "config", "set", "delegation.backend", "model_map"])

        once = apply(fix, {})
        self.assertEqual(apply(fix, once), once)
        after = pstack(once, "roles")
        self.assertEqual(fixes(after), [])
        self.assertEqual(pstack(once, "roles", "--role", "arena runners").splitlines(),
                         [f"{OPUS}  delegate_task option=claude-opus-5-5", f"{GROK}  delegate_task option=grok-4.7"])

    def test_fix_keeps_the_written_options_and_picks_unused_names(self):
        local = {"name": "claude-opus-5-5-xhigh", "description": "Local proxy.", "base_url": "${LOCAL_URL}",
                 "model": "qwen3-coder"}
        written = delegation("model_map", [*OPTIONS, local])
        expanded = copy.deepcopy(written)
        expanded["delegation"]["backends"]["model_map"]["options"][-1]["base_url"] = "http://localhost:8080/v1"
        [fix] = fixes(pstack(expanded, "roles", budget="large", written=written))
        [options] = commands(fix)
        self.assertEqual(json.loads(options[4]), [*OPTIONS, local, *(
            {"name": name, "description": f"{model} on {provider}, xhigh reasoning. Added by pstack.",
             "provider": provider, "model": model, "reasoning_effort": "xhigh"}
            for name, provider, model in (("claude-opus-5-5-xhigh-2", "anthropic", "claude-opus-5-5"),
                                          ("grok-4.7-xhigh", "xai-oauth", "grok-4.7"),
                                          ("gpt-6.1-sol-xhigh", "openai-codex", "gpt-6.1-sol")))])
        once = apply(fix, written)
        self.assertEqual(fixes(pstack(once, "roles", budget="large")), [])
        self.assertEqual(apply(fix, once), once)

    def test_fix_only_switches_the_backend_when_every_runner_has_an_option(self):
        self.assertEqual(fixes(pstack(delegation(), "roles")), ["hermes config set delegation.backend model_map"])

    def test_fix_never_prints_an_api_key(self):
        keyed = {"name": "local", "description": "Local.", "base_url": "http://localhost:8080/v1", "model": "qwen",
                 "api_key": "sk-local-secret"}
        table = pstack(delegation("model_map", [*OPTIONS, keyed]), "roles", budget="large")
        self.assertNotIn("sk-local-secret", table)
        [fix] = fixes(table)
        self.assertNotIn("hermes config set", fix)
        self.assertIn("hermes delegation config", fix)

    def test_slash_command_shows_the_same_table(self):
        ctx = plugin_ctx(MODELS, "")
        with hermes_config({}):
            slash = ctx.slash("")
        self.assertEqual(fixes(slash), fixes(pstack({}, "roles")))

    def test_json_lists_how_each_runner_spawns(self):
        config = delegation("model_map", OPTIONS[:3])
        data = json.loads(pstack(config, "roles", "--json"))
        self.assertEqual(data["roles"]["arena runners"], [OPUS, GROK])
        self.assertEqual(data["dispatch"]["arena runners"], [
            {"spec": OPUS, "via": "delegate_task", "option": "opus", "reason": "", "args": {}, "skills": []},
            {"spec": GROK, "via": "hermes pstack run", "option": "", "reason": f"no model_map option for {GROK}",
             "args": {}, "skills": []},
        ])
        self.assertEqual(json.loads(pstack(config, "roles", "--role", "arena runners", "--json")), [OPUS, GROK])

    def test_option_names_collapse_repeated_hyphens(self):
        models = {"hardest tasks": ["hermes:anthropic/claude-sonnet-5-5[1m]@xhigh"]}
        [fix] = fixes(pstack({}, "roles", models=models))
        options, _backend = commands(fix)
        self.assertEqual([o["name"] for o in json.loads(options[4])], ["claude-sonnet-5-5-1m-xhigh"])


LAB = "hermes:custom:lab/qwen3"
VERTEX = "hermes:vertex/claude-opus-4@20250514"
ROUTES = [f"{LAB}@none", VERTEX, f"{SOL}@ultra", f"{OPUS}@minimal"]
ROUTE_ID_OPTIONS = [
    {"name": "lab", "description": "Local.", "provider": "custom:lab", "model": "qwen3", "reasoning_effort": "none"},
    {"name": "vertex", "description": "Pinned.", "provider": "vertex", "model": "claude-opus-4@20250514"},
    {"name": "sol-ultra", "description": "Codex tier.", "provider": "openai-codex", "model": "gpt-6.1-sol",
     "reasoning_effort": "ultra"},
]
AUTH_LIST = ("anthropic (1 credentials):\n  #1  claude  oauth  id=a priority=0 root\n\n"
             "custom:lab (1 credentials):\n  #1  lab  api_key  id=b priority=0 config\n\n"
             "xai-oauth (2 credentials):\n  #1  grok  oauth  id=c priority=0 root\n")


class RouteSpecs(unittest.TestCase):
    def test_set_saves_route_specs_and_roles_reads_them_back(self):
        cli = Cli()
        specs = [LAB, *ROUTES, f"{VERTEX}@high", "session:custom:lab/qwen3@none"]
        self.assertEqual(cli("set", "hardest tasks", *specs), (0, f"hardest tasks: {', '.join(specs)}\n"))
        self.assertEqual(cli.ctx.config["models"]["hardest tasks"], specs)
        self.assertEqual(json.loads(cli("roles", "--role", "hardest tasks", "--json")[1]), specs)

    def test_the_budget_fills_only_specs_without_their_own_effort(self):
        pinned = [f"{LAB}@none", f"{SOL}@ultra", f"{OPUS}@minimal"]
        cli = Cli({"interrogate reviewers": [LAB, VERTEX, *pinned]}, budget="large")
        self.assertEqual(json.loads(cli("roles", "--role", "interrogate reviewers", "--json")[1]),
                         [f"{LAB}@xhigh", f"{VERTEX}@xhigh", *pinned])

    def test_a_route_spec_spawns_on_the_option_with_its_provider_model_and_effort(self):
        config = delegation("model_map", [*OPTIONS, *ROUTE_ID_OPTIONS])
        models = {"interrogate reviewers": [*ROUTES[:3], LAB]}
        self.assertEqual(pstack(config, "roles", "--role", "interrogate reviewers", models=models).splitlines(), [
            f"{LAB}@none  delegate_task option=lab",
            f"{VERTEX}  delegate_task option=vertex",
            f"{SOL}@ultra  delegate_task option=sol-ultra",
            f"{LAB}  hermes pstack run (no model_map option for {LAB})",
        ])

    def test_the_fix_line_adds_options_that_serve_route_specs(self):
        models = {"interrogate reviewers": ROUTES[:3]}
        [fix] = fixes(pstack({}, "roles", models=models))
        options, _backend = commands(fix)
        self.assertEqual(json.loads(options[4]), [
            {"name": "qwen3-none", "description": "qwen3 on custom:lab, reasoning off. Added by pstack.",
             "provider": "custom:lab", "model": "qwen3", "reasoning_effort": "none"},
            {"name": "claude-opus-4-20250514", "description": "claude-opus-4@20250514 on vertex. Added by pstack.",
             "provider": "vertex", "model": "claude-opus-4@20250514"},
            {"name": "gpt-6.1-sol-ultra", "description": "gpt-6.1-sol on openai-codex, ultra reasoning. Added by pstack.",
             "provider": "openai-codex", "model": "gpt-6.1-sol", "reasoning_effort": "ultra"},
        ])
        once = apply(fix, {})
        self.assertEqual(pstack(once, "roles", "--role", "interrogate reviewers", models=models).splitlines(), [
            f"{LAB}@none  delegate_task option=qwen3-none",
            f"{VERTEX}  delegate_task option=claude-opus-4-20250514",
            f"{SOL}@ultra  delegate_task option=gpt-6.1-sol-ultra",
        ])

    def test_set_refuses_an_effort_the_runner_does_not_take(self):
        for spec, effort in ((f"{OPUS}@hgih", "hgih"), ("session@hgih", "hgih"), ("codex@ultra", "ultra"),
                             ("claude:opus@none", "none"), ("codex@minimal", "minimal"), (f"{OPUS}@off", "off"),
                             ("codex@false", "false")):
            with self.subTest(spec=spec):
                cli = Cli()
                code, out = cli("set", "hardest tasks", spec)
                self.assertEqual(code, 2, out)
                self.assertIn(repr(effort), out)
                self.assertEqual(cli.ctx.config["models"], MODELS)

    def test_set_saves_an_effort_in_any_case_or_alias_under_the_name_work_start_takes(self):
        cli = Cli(plugins=WORKSTREAMS)
        self.assertEqual(cli("set", "hardest tasks", f"{OPUS}@High", "session@False", f"{SESSION}@Disabled"),
                         (0, f"hardest tasks: {OPUS}@high, session@none, {SESSION}@none\n"))
        self.assertEqual(cli.ctx.config["models"]["hardest tasks"], [f"{OPUS}@high", "session@none", f"{SESSION}@none"])
        self.assertEqual(cli("roles", "--role", "hardest tasks")[1].splitlines()[1:], [
            f"session@none  work_start reasoning=none {DELEGATE} (follow-up turns: work_send)",
            f"{SESSION}@none  work_start provider=xai-oauth model=grok-4.7 reasoning=none {DELEGATE} "
            "(follow-up turns: work_send)",
        ])

    def test_an_option_serves_a_spec_whatever_case_or_alias_either_names_the_effort(self):
        config = delegation("model_map", [{**OPTIONS[1], "reasoning_effort": "High"},
                                          {**OPTIONS[2], "reasoning_effort": "disabled"}])
        models = {"interrogate reviewers": [f"{OPUS}@HIGH", f"{SOL}@none"]}
        self.assertEqual(pstack(config, "roles", "--role", "interrogate reviewers", models=models).splitlines(),
                         [f"{OPUS}@high  delegate_task option=opus", f"{SOL}@none  delegate_task option=sol"])

    def test_run_hands_the_route_to_hermes_chat_as_written(self):
        calls = fake_hermes_on_path(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        brief = Path(tmp.name) / "brief.md"
        brief.write_text("Reply with exactly: PONG")
        code, out = Cli()("run", "--role", "swarm workers", "--spec", f"{LAB}@none", "--spec", VERTEX,
                          "--brief", str(brief), "--out", str(Path(tmp.name) / "out"), "--cwd", tmp.name)
        self.assertEqual(code, 0, out)
        self.assertEqual(sorted(call.split(" --provider ", 1)[1] for call in calls.read_text().splitlines()),
                         ["custom:lab -m qwen3 --reasoning none", "vertex -m claude-opus-4@20250514"])

    def test_detect_offers_a_named_custom_provider_as_a_spec(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        hermes = Path(tmp.name) / "hermes"
        hermes.write_text(f"#!{sys.executable}\nimport sys\n"
                          f"print({AUTH_LIST!r} if sys.argv[1:3] == ['auth', 'list'] else 'grok-4.7')\n")
        hermes.chmod(0o755)
        with mock.patch.dict("os.environ", {"PATH": f"{tmp.name}:{os.environ['PATH']}"}):
            lines = pstack({}, "detect").splitlines()
        self.assertEqual([line for line in lines if line.startswith("hermes provider")], [
            "hermes provider with credentials: anthropic  -> spec: hermes:anthropic/<model>",
            "hermes provider with credentials: custom:lab  -> spec: hermes:custom:lab/<model>",
            "hermes provider with credentials: xai-oauth  -> spec: hermes:xai-oauth/<model>",
        ])


CODE_ROLES = ("feature, refactoring", "bug-fix", "perf-issue", "hillclimb", "hardest tasks")
FOLLOW_UP = "(follow-up turns: work_send)"
WORK_START_LINE = f"session  work_start {DELEGATE} {FOLLOW_UP}"
NO_PLUGIN = "the workstreams plugin is not enabled"
ONE_SHOT_LINE = f"session  hermes pstack run {DELEGATE} (one-shot: {NO_PLUGIN})"
TO_WORKSTREAMS = "# optional, to run them as workstreams: "


def default_table_line(role: str, via: str = "hermes pstack run") -> str:
    if role in CODE_ROLES:
        return f"{role}: session   ({via}, default)"
    if role in ("arena runners", "arena cross-judge pool", "interrogate reviewers"):
        return f"{role}: inherit, inherit   (panel of 2, single-model, default)"
    return f"{role}: inherit   (default)"


class Defaults(unittest.TestCase):
    def test_code_roles_default_to_a_session_runner_that_work_start_starts(self):
        for role in CODE_ROLES:
            with self.subTest(role=role):
                self.assertEqual(pstack(MODEL_MAP, "roles", "--role", role, models={}, plugins=WORKSTREAMS).splitlines(),
                                 [WORK_START_LINE])
                self.assertEqual(pstack(MODEL_MAP, "roles", "--role", role, models={}, budget="large",
                                        plugins=WORKSTREAMS).splitlines(),
                                 [f"session@xhigh  work_start reasoning=xhigh {DELEGATE} {FOLLOW_UP}"])

    def test_without_the_workstreams_plugin_the_default_session_runner_runs_one_shot(self):
        for role in CODE_ROLES:
            with self.subTest(role=role):
                self.assertEqual(pstack(MODEL_MAP, "roles", "--role", role, models={}).splitlines(), [ONE_SHOT_LINE])
                self.assertEqual(pstack(MODEL_MAP, "roles", "--role", role, models={}, budget="large").splitlines(),
                                 [f"session@xhigh  hermes pstack run {DELEGATE} (one-shot: {NO_PLUGIN})"])

    def test_other_roles_keep_inherit(self):
        for plugins in ((), WORKSTREAMS):
            with self.subTest(plugins=plugins):
                self.assertEqual(pstack(MODEL_MAP, "roles", "--role", "judgment and prose", models={},
                                        plugins=plugins).splitlines(), ["inherit  delegate_task"])
                self.assertEqual(pstack(MODEL_MAP, "roles", "--role", "interrogate reviewers", models={},
                                        plugins=plugins).splitlines(),
                                 ["inherit  delegate_task", "inherit  delegate_task"])

    def test_json_shows_how_the_default_session_runner_spawns(self):
        started = json.loads(pstack({}, "roles", "--json", models={}, plugins=WORKSTREAMS))
        one_shot = json.loads(pstack({}, "roles", "--json", models={}))
        for role in CODE_ROLES:
            with self.subTest(role=role):
                self.assertEqual(started["roles"][role], ["session"])
                self.assertEqual(started["dispatch"][role], [
                    {"spec": "session", "via": "work_start", "option": "", "reason": "follow-up turns: work_send",
                     "args": {}, "skills": [DELEGATE_SKILL]}])
                self.assertEqual(one_shot["dispatch"][role], [
                    {"spec": "session", "via": "hermes pstack run", "option": "", "reason": f"one-shot: {NO_PLUGIN}",
                     "args": {}, "skills": [DELEGATE_SKILL]}])
        self.assertEqual(started["roles"]["swarm workers"], ["inherit"])


class Settings(unittest.TestCase):
    def role_lines(self, cli: Cli) -> list[str]:
        code, table = cli("roles")
        self.assertEqual(code, 0, table)
        return [line for line in table.splitlines() if not line.startswith("#")]

    def test_unset_returns_one_role_to_its_default(self):
        cli = Cli()
        self.assertEqual(cli("unset", "hardest tasks"), (0, "hardest tasks: back to default (session)\n"))
        self.assertEqual(cli("roles", "--role", "hardest tasks")[1].splitlines(), [ONE_SHOT_LINE])
        lines = self.role_lines(cli)
        self.assertEqual(role_line("\n".join(lines), "hardest tasks"), default_table_line("hardest tasks"))
        self.assertIn(f"interrogate reviewers: {', '.join(PANEL)}", "\n".join(lines))

    def test_reset_drops_every_override_and_the_budget(self):
        cli = Cli(budget="large", plugins=WORKSTREAMS)
        self.assertEqual(cli("reset")[0], 0)
        self.assertEqual(cli("roles")[1].splitlines()[0], "# budget: default (session reasoning level)")
        self.assertEqual(self.role_lines(cli), [default_table_line(role, "work_start") for role in (
            "feature, refactoring", "bug-fix", "perf-issue", "hillclimb", "judgment and prose", "hardest tasks",
            "reflect tooling", "reflect judgment, divergent, synthesizer", "arena runners", "arena cross-judge pool",
            "swarm workers", "interrogate reviewers")])
        for role in CODE_ROLES:
            with self.subTest(role=role):
                self.assertEqual(cli("roles", "--role", role)[1].splitlines(), [WORK_START_LINE])


SESSION = "session:xai-oauth/grok-4.7"
SESSION_ARGS = "provider=xai-oauth model=grok-4.7"


RETIRED_LINE = ("# these retired roles still have a saved value, which is ignored: "
                "how explorer, how explainer, why investigators, why synthesizer, architect runners. "
                "Clear each one with hermes pstack unset '<role>'")


class RetiredRoles(unittest.TestCase):
    """No skill spawns on these five roles since the 0.15.49 sync, and a profile can still hold values saved for them."""

    def saved(self) -> dict:
        return copy.deepcopy({**MODELS, **RETIRED_SAVED})

    def test_no_listing_offers_a_retired_role(self):
        table = pstack({}, "roles", models={})
        data = json.loads(pstack({}, "roles", "--json", models={}))
        for role in RETIRED_ROLES:
            with self.subTest(role=role):
                self.assertNotIn(f"{role}:", table)
                self.assertNotIn(role, data["roles"])
                self.assertNotIn(role, data["dispatch"])
        self.assertNotIn("# these retired roles", table)
        for role in ("hardest tasks", "reflect tooling", "reflect judgment, divergent, synthesizer"):
            with self.subTest(kept=role):
                self.assertIn(role, data["roles"])
        self.assertEqual(len(data["roles"]), 12)

    def test_no_skill_or_automation_names_a_retired_role(self):
        root = load_plugin().SKILLS_DIR.parent
        named = []
        for folder in ("skills", "automations"):
            for path in sorted((root / folder).rglob("*")):
                if path.is_file() and "node_modules" not in path.parts:
                    text = path.read_text(encoding="utf-8", errors="ignore")
                    named += [f"{path.relative_to(root)}: {role}" for role in RETIRED_ROLES if role in text]
        self.assertEqual(named, [])

    def test_saved_values_are_ignored_and_roles_says_once_how_to_clear_them(self):
        quiet = pstack({}, "roles", models=MODELS).splitlines()
        table = pstack({}, "roles", models=self.saved()).splitlines()
        self.assertEqual([line for line in table if line != RETIRED_LINE], quiet)
        self.assertEqual(table.count(RETIRED_LINE), 1)
        self.assertEqual(pstack({}, "roles", "--json", models=self.saved()), pstack({}, "roles", "--json", models=MODELS))

    def test_a_value_that_no_longer_parses_is_ignored_too(self):
        models = {**MODELS, "architect runners": ["session", "inherit"], "how explorer": ["no such spec!"]}
        table = pstack({}, "roles", models=models)
        self.assertIn("ignored: how explorer, architect runners.", table)
        self.assertEqual(run({}, "probe", "--roles", models=models)[0], run({}, "probe", "--roles", models=MODELS)[0])

    def test_other_commands_stay_quiet_about_them(self):
        cli = Cli(self.saved())
        self.assertEqual(cli("roles", "--role", "bug-fix"), Cli(MODELS)("roles", "--role", "bug-fix"))
        self.assertEqual(cli("set", "swarm workers", "inherit"), (0, "swarm workers: inherit\n"))
        self.assertEqual(cli("budget", "large"), (0, "budget: large\n"))

    def test_set_and_roles_refuse_a_retired_role_and_say_how_to_clear_it(self):
        for role in RETIRED_ROLES:
            for argv in (("set", role, "inherit"), ("roles", "--role", role), ("roles", "--role", role, "--spec", "inherit")):
                with self.subTest(role=role, argv=argv[0]):
                    cli = Cli(self.saved())
                    code, out = cli(*argv)
                    self.assertEqual(code, 2, out)
                    self.assertIn(f"{role!r} is a retired role", out)
                    self.assertIn(f"hermes pstack unset '{role}'", out)
                    self.assertEqual(cli.ctx.config["models"], self.saved())

    def test_unset_clears_a_saved_retired_role(self):
        cli = Cli(self.saved())
        self.assertEqual(cli("unset", "how explorer"), (0, "how explorer: retired, saved value cleared\n"))
        self.assertEqual(cli.ctx.config["models"]["how explorer"], [])
        self.assertIn("ignored: how explainer, why investigators, why synthesizer, architect runners.", cli("roles")[1])
        for role in RETIRED_ROLES[1:]:
            self.assertEqual(cli("unset", role)[0], 0)
        self.assertNotIn("# these retired roles", cli("roles")[1])
        self.assertEqual(cli.ctx.config["models"]["hardest tasks"], [OPUS])

    def test_unset_of_a_retired_role_with_nothing_saved_writes_nothing(self):
        cli = Cli(MODELS)
        for _ in range(2):
            self.assertEqual(cli("unset", "why synthesizer"), (0, "why synthesizer: retired, nothing saved\n"))
        self.assertEqual(cli.ctx.config["models"], MODELS)

    def test_reset_clears_them_with_the_other_roles(self):
        cli = Cli(self.saved())
        self.assertEqual(cli("reset")[0], 0)
        self.assertNotIn("# these retired roles", cli("roles")[1])
        self.assertTrue(all(not value for value in cli.ctx.config["models"].values()), cli.ctx.config["models"])


class CtxBeforeHasPlugin(FakeCtx):
    def __getattribute__(self, name):
        if name == "has_plugin":
            raise AttributeError(name)
        return super().__getattribute__(name)


class SessionSpecs(unittest.TestCase):
    def test_a_code_role_takes_a_session_spec_and_says_how_work_start_starts_it(self):
        cli = Cli(plugins=WORKSTREAMS)
        self.assertEqual(cli("set", "bug-fix", f"{SESSION}@high"), (0, f"bug-fix: {SESSION}@high\n"))
        self.assertEqual(cli("roles", "--role", "bug-fix", config=MODEL_MAP)[1].splitlines(),
                         [f"{SESSION}@high  work_start {SESSION_ARGS} reasoning=high {DELEGATE} {FOLLOW_UP}"])
        self.assertEqual(cli("roles", "--role", "bug-fix", "--spec", "session@max", config=MODEL_MAP)[1].splitlines(),
                         [f"session@max  work_start reasoning=max {DELEGATE} {FOLLOW_UP}"])
        table = cli("roles", config=MODEL_MAP)[1]
        self.assertEqual(role_line(table, "bug-fix"), f"bug-fix: {SESSION}@high   (work_start)")
        self.assertEqual(fixes(table), [])
        self.assertNotIn("workstreams", table)
        data = json.loads(cli("roles", "--json", config=MODEL_MAP)[1])
        self.assertEqual(data["dispatch"]["bug-fix"], [
            {"spec": f"{SESSION}@high", "via": "work_start", "option": "", "reason": "follow-up turns: work_send",
             "args": {"provider": "xai-oauth", "model": "grok-4.7", "reasoning": "high"}, "skills": [DELEGATE_SKILL]}])

    def test_without_the_workstreams_plugin_a_saved_session_spec_stays_valid_and_runs_one_shot(self):
        cli = Cli({**MODELS, "bug-fix": [f"{SESSION}@high"]}, budget="large")
        self.assertEqual(cli("roles", "--role", "bug-fix", config=MODEL_MAP)[1].splitlines(),
                         [f"{SESSION}@high  hermes pstack run {DELEGATE} (one-shot: {NO_PLUGIN})"])
        table = cli("roles", config=MODEL_MAP)[1]
        self.assertEqual(role_line(table, "bug-fix"), f"bug-fix: {SESSION}@high   (hermes pstack run)")
        self.assertIn(f"# {NO_PLUGIN}, so these run one-shot through hermes pstack run: session@xhigh, {SESSION}@high",
                      table.splitlines())
        [install] = [line[len(TO_WORKSTREAMS):] for line in table.splitlines() if line.startswith(TO_WORKSTREAMS)]
        self.assertEqual(install, "hermes plugins install Electivus/hermes-workstreams/workstreams --enable "
                                  "(or hermes plugins enable workstreams if it is installed)")

    def test_the_table_still_ends_with_the_delegate_task_fix_line(self):
        table = pstack({}, "roles", models={"swarm workers": [GROK]}).splitlines()
        self.assertTrue(table[-4].startswith(f"# {NO_PLUGIN}, so these run one-shot"), table[-4:])
        self.assertTrue(table[-3].startswith(TO_WORKSTREAMS), table[-4:])
        self.assertTrue(table[-1].startswith("# to dispatch them through delegate_task: "), table[-4:])

    def test_a_table_without_session_runners_says_nothing_about_workstreams(self):
        table = pstack(MODEL_MAP, "roles", models={role: ["inherit"] for role in CODE_ROLES})
        self.assertNotIn("workstreams", table)

    def test_a_role_names_each_way_its_runners_spawn(self):
        models = {"hardest tasks": ["session", OPUS, "codex"]}
        table = pstack(MODEL_MAP, "roles", models=models, plugins=WORKSTREAMS)
        self.assertEqual(role_line(table, "hardest tasks"),
                         f"hardest tasks: session, {OPUS}, codex   (1 delegate_task, 1 work_start, 1 hermes pstack run)")

    def test_a_hermes_whose_plugin_context_has_no_has_plugin_runs_session_runners_one_shot(self):
        cli = Cli(models={}, plugins=WORKSTREAMS, ctx_class=CtxBeforeHasPlugin)
        self.assertEqual(cli("roles", "--role", "bug-fix")[1].splitlines(), [ONE_SHOT_LINE])

    def test_every_entry_point_refuses_a_session_spec_on_another_role(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        brief = Path(tmp.name) / "brief.md"
        brief.write_text("x")
        for argv in (("set", "interrogate reviewers", "inherit", "session"),
                     ("roles", "--role", "swarm workers", "--spec", SESSION),
                     ("run", "--role", "arena runners", "--spec", "session", "--brief", str(brief))):
            with self.subTest(argv=argv[0]):
                cli = Cli(plugins=WORKSTREAMS)
                code, out = cli(*argv)
                self.assertEqual(code, 2, out)
                self.assertIn("stays disposable.", out)
                self.assertEqual(cli.ctx.config["models"], MODELS)

    def test_a_saved_session_spec_on_a_panel_role_names_the_fix(self):
        code, out = run({}, "roles", models={**MODELS, "interrogate reviewers": ["session", "inherit"]})
        self.assertEqual(code, 2, out)
        self.assertIn("hermes pstack unset 'interrogate reviewers'", out)


FAKE_HERMES = f"#!{sys.executable}\n" + """\
import json, os, sys, time
with open(os.environ["FAKE_HERMES_CALLS"], "a") as calls:
    calls.write(" ".join(sys.argv[1:]) + "\\n")
together, deadline = int(os.environ.get("FAKE_HERMES_TOGETHER", "0")), time.monotonic() + 10
while len(open(os.environ["FAKE_HERMES_CALLS"]).read().splitlines()) < together:
    if time.monotonic() > deadline:
        print("ran alone")
        sys.exit(1)
    time.sleep(0.05)
if "stream-json" in sys.argv:
    query = open(sys.argv[sys.argv.index("--query-file") + 1]).read()
    routes = json.loads(os.environ.get("FAKE_HERMES_ROUTES", "{}"))
    option = next((name for name in routes if f'"{name}"' in query), "")
    reply = routes[option or "no option"]
    events = [{"type": "system", "subtype": "init", "model": "", "session_id": ""}]
    if reply is not None:
        tasks = [{"goal": "Reply with exactly: PONG", **({"option": option} if option else {})}]
        events += [{"type": "tool_use", "name": "delegate_task", "tool_call_id": "call-0", "input": {"tasks": tasks}},
                   {"type": "tool_result", "name": "delegate_task", "tool_call_id": "call-0", "output": reply,
                    "duration_ms": 900, "is_error": '"error"' in reply}]
    events.append({"type": "result", "session_id": "local-route", "exit_code": 0,
                   "text": "DONE" if reply is not None else "I have no tool for that."})
    print("\\n".join(json.dumps(event) for event in events))
    print("session_id: local-route", file=sys.stderr)
    sys.exit(0)
if "no-such-model-xyz" in sys.argv:
    print("unknown model no-such-model-xyz")
    sys.exit(1)
print("PONG")
"""
FAKE_CODEX = f"#!{sys.executable}\n" + """\
import sys
with open(sys.argv[sys.argv.index("-o") + 1], "w") as reply:
    reply.write(sys.stdin.read())
"""
NO_SUCH = "hermes:xai-oauth/no-such-model-xyz"
PROBE_LINE = re.compile(r"^(ok  |FAIL) (\S+)(?:  (hermes pstack run|delegate_task(?: option=\S+| \([^)]*\))))?  [0-9.]+s"
                        r"(?:  (?!roles: )(.*?))?(?:  roles: (.*))?$")


def fake_hermes_on_path(test: unittest.TestCase) -> Path:
    """Puts FAKE_HERMES first on PATH for the test, so no runner reaches the real hermes. Returns its call log."""
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    bin_dir = Path(tmp.name)
    hermes = bin_dir / "hermes"
    hermes.write_text(FAKE_HERMES)
    hermes.chmod(0o755)
    codex = bin_dir / "codex"
    codex.write_text(FAKE_CODEX)
    codex.chmod(0o755)
    calls = bin_dir / "calls.txt"
    calls.touch()
    patcher = mock.patch.dict("os.environ", {"PATH": f"{bin_dir}:{os.environ['PATH']}", "FAKE_HERMES_CALLS": str(calls)})
    patcher.start()
    test.addCleanup(patcher.stop)
    return calls


def routes(calls: Path) -> list[str]:
    """What each `hermes chat` call of the fake passed after its query file: the provider, model, effort and skills."""
    return sorted(call.split("--query-file ", 1)[1].partition(" ")[2] for call in calls.read_text().splitlines())


NO_TOOL = "hermes pstack run starts no workstream (the agent of a chat starts one with work_start)"


class CodeRoleDelegates(unittest.TestCase):
    def setUp(self):
        self.calls = fake_hermes_on_path(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.runs = 0

    def run_role(self, role: str, *argv: str, brief: str = "fix the bug", config=None) -> tuple[int, str, list[dict]]:
        self.runs += 1
        out = self.tmp / f"run{self.runs}"
        brief_file = self.tmp / f"brief{self.runs}.md"
        brief_file.write_text(brief)
        code, printed = Cli()("run", "--role", role, *argv, "--brief", str(brief_file), "--out", str(out),
                              "--cwd", str(self.tmp), **({"config": config} if config else {}))
        return code, printed, json.loads((out / "summary.json").read_text())["results"]

    def test_every_line_of_a_code_role_names_the_delegate_skill(self):
        models = {role: ["session", OPUS, "inherit", "codex@high"] for role in CODE_ROLES}
        for plugins, first in ((WORKSTREAMS, WORK_START_LINE), ((), ONE_SHOT_LINE)):
            for role in CODE_ROLES:
                with self.subTest(role=role, plugins=plugins):
                    lines = pstack(MODEL_MAP, "roles", "--role", role, models=models, plugins=plugins).splitlines()
                    self.assertEqual(lines, [first, f"{OPUS}  delegate_task option=opus ({GOAL})",
                                             f"inherit  delegate_task ({GOAL})",
                                             f"codex@high  hermes pstack run {DELEGATE}"])

    def test_json_says_what_each_code_role_runner_loads(self):
        models = {"bug-fix": ["session", OPUS, "codex"]}
        data = json.loads(pstack(MODEL_MAP, "roles", "--json", models=models, plugins=WORKSTREAMS))
        self.assertEqual([(d["via"], d["option"], d["reason"], d["skills"]) for d in data["dispatch"]["bug-fix"]], [
            ("work_start", "", "follow-up turns: work_send", [DELEGATE_SKILL]),
            ("delegate_task", "opus", GOAL, []),
            ("hermes pstack run", "", "", [DELEGATE_SKILL])])

    def test_panel_and_workflow_roles_name_no_skill(self):
        data = json.loads(pstack(MODEL_MAP, "roles", "--json"))
        others = [role for role in data["roles"] if role not in CODE_ROLES]
        models = {role: ["inherit", OPUS, "codex"] for role in others}
        data = json.loads(pstack(MODEL_MAP, "roles", "--json", models=models, plugins=WORKSTREAMS))
        for role in others:
            with self.subTest(role=role):
                printed = pstack(MODEL_MAP, "roles", "--role", role, models=models, plugins=WORKSTREAMS)
                self.assertNotIn("skills=", printed)
                self.assertNotIn("preamble", printed)
                self.assertEqual([d["skills"] for d in data["dispatch"][role]], [[], [], []])

    def test_a_code_role_run_preloads_the_delegate_skill_and_keeps_the_brief(self):
        code, printed, rows = self.run_role("bug-fix", "--spec", GROK, "--spec", "session")
        self.assertEqual(code, 0, printed)
        self.assertEqual(routes(self.calls), ["--provider xai-oauth -m grok-4.7 -s pstack:poteto-agent",
                                              "-s pstack:poteto-agent"])
        for row in rows:
            self.assertEqual(Path(row["output"]).with_suffix(".brief.md").read_text(), f"{WORKER}\n\nfix the bug")

    def test_a_skill_the_parent_also_names_loads_once(self):
        code, printed, _ = self.run_role("hardest tasks", "--spec", GROK, "--skill", DELEGATE_SKILL,
                                         "--skill", "pstack:tdd")
        self.assertEqual(code, 0, printed)
        self.assertEqual(routes(self.calls),
                         ["--provider xai-oauth -m grok-4.7 -s pstack:poteto-agent -s pstack:tdd"])

    def test_a_codex_runner_of_a_code_role_reads_the_preamble_once_before_the_brief(self):
        for brief in ("fix the bug", f"{PREAMBLE}\n\nfix the bug"):
            for read_only in (False, True):
                with self.subTest(brief=brief, read_only=read_only):
                    code, printed, [row] = self.run_role("perf-issue", "--spec", "codex",
                                                         *(["--read-only"] if read_only else []), brief=brief)
                    self.assertEqual(code, 0, printed)
                    received = Path(row["output"]).read_text()
                    self.assertEqual(received.count(PREAMBLE), 1, received)
                    note = [READ_ONLY_NOTE] if read_only else []
                    first, second, skills, rest = received.split("\n\n", 3)
                    self.assertEqual([first, second, rest], [PREAMBLE, WORKER, "\n\n".join([*note, "fix the bug"])],
                                     received)
                    self.assertTrue(skills.startswith("pstack skills referenced as `pstack:<name>`"), received)

    def test_every_runner_reads_worker_md_first(self):
        for role, argv in (("bug-fix", ()), ("interrogate reviewers", ("--read-only",)), ("swarm workers", ())):
            with self.subTest(role=role):
                code, printed, rows = self.run_role(role, "--spec", GROK, "--spec", "codex", *argv)
                self.assertEqual(code, 0, printed)
                note = [READ_ONLY_NOTE] if argv else []
                hermes = next(row for row in rows if row["spec"] == GROK)
                self.assertEqual(Path(hermes["output"]).with_suffix(".brief.md").read_text(),
                                 "\n\n".join([WORKER, *note, "fix the bug"]))
                codex = next(row for row in rows if row["spec"] == "codex")
                lead = [PREAMBLE] if role == "bug-fix" else []
                received = Path(codex["output"]).read_text()
                self.assertTrue(received.startswith("\n\n".join([*lead, WORKER, "pstack skills referenced"])), received)
                self.assertTrue(received.endswith("\n\n".join(["before acting.", *note, "fix the bug"])), received)

    def test_a_brief_that_opens_with_worker_md_keeps_it_on_top(self):
        own = "Read /elsewhere/poteto-mode/worker.md before anything else."
        for role, brief, lead in (("interrogate reviewers", f"{own}\n\nreview it", [own]),
                                  ("bug-fix", f"{own}\n\nreview it", [PREAMBLE, own]),
                                  ("bug-fix", f"{PREAMBLE}\n\n{own}\n\nreview it", [PREAMBLE, own])):
            with self.subTest(role=role, brief=brief):
                code, printed, rows = self.run_role(role, "--spec", GROK, "--spec", "codex", "--read-only", brief=brief)
                self.assertEqual(code, 0, printed)
                hermes = next(row for row in rows if row["spec"] == GROK)
                self.assertEqual(Path(hermes["output"]).with_suffix(".brief.md").read_text(),
                                 "\n\n".join([*([PREAMBLE] if PREAMBLE in brief else []), own, READ_ONLY_NOTE,
                                              "review it"]))
                codex = next(row for row in rows if row["spec"] == "codex")
                received = Path(codex["output"]).read_text()
                self.assertEqual(received.count("worker.md"), 1, received)
                self.assertTrue(received.startswith("\n\n".join([*lead, "pstack skills referenced"])), received)
                self.assertTrue(received.endswith("\n\n".join(["before acting.", READ_ONLY_NOTE, "review it"])),
                                received)

    def test_a_brief_that_names_worker_md_keeps_its_line(self):
        own = "Read /elsewhere/poteto-mode/worker.md before anything else."
        for brief in (f"{own}\n\nfix the bug", f"{PREAMBLE}\n{own}\n\nfix the bug"):
            with self.subTest(brief=brief):
                code, printed, [row] = self.run_role("bug-fix", "--spec", GROK, brief=brief)
                self.assertEqual(code, 0, printed)
                self.assertEqual(Path(row["output"]).with_suffix(".brief.md").read_text(), brief)

    def test_an_organic_run_sends_the_brief_as_written(self):
        code, printed, rows = self.run_role("bug-fix", "--spec", GROK, "--spec", "codex", "--organic")
        self.assertEqual(code, 0, printed)
        for row in rows:
            sent = Path(row["output"]).with_suffix(".brief.md").read_text()
            self.assertTrue(sent.endswith("\n\nfix the bug") or sent == "fix the bug", sent)
            self.assertNotIn("worker.md", sent)
            self.assertNotIn(PREAMBLE, sent)

    def test_a_profile_that_serves_an_editable_copy_points_at_its_worker_md(self):
        with tempfile.TemporaryDirectory() as tmp, hermes_home(Path(tmp).resolve()) as home:
            live = home / "skills" / "pstack"
            (live / "poteto-mode").mkdir(parents=True)
            (live / ".pstack-edition").write_text('{"schema": 1}')
            code, printed, [row] = self.run_role("bug-fix", "--spec", GROK)
            self.assertEqual(code, 0, printed)
            self.assertTrue(Path(row["output"]).with_suffix(".brief.md").read_text().startswith(WORKER), printed)
            (live / "poteto-mode" / "worker.md").write_text("rules")
            code, printed, [row] = self.run_role("bug-fix", "--spec", GROK)
            self.assertEqual(code, 0, printed)
            self.assertEqual(Path(row["output"]).with_suffix(".brief.md").read_text(),
                             f"Read {live}/poteto-mode/worker.md before anything else.\n\nfix the bug")

    def test_panel_and_workflow_runs_load_no_skill(self):
        for role in ("arena runners", "interrogate reviewers", "swarm workers", "judgment and prose"):
            with self.subTest(role=role):
                self.calls.write_text("")
                code, printed, rows = self.run_role(role, "--spec", GROK, "--spec", "codex", "--read-only")
                self.assertEqual(code, 0, printed)
                self.assertEqual(routes(self.calls), ["--provider xai-oauth -m grok-4.7"])
                codex = next(row for row in rows if row["spec"] == "codex")
                self.assertNotIn(DELEGATE_SKILL, Path(codex["output"]).read_text())

    def test_a_skill_the_parent_names_on_another_role_leaves_a_codex_brief_as_written(self):
        code, printed, [row] = self.run_role("interrogate reviewers", "--spec", "codex", "--skill", DELEGATE_SKILL)
        self.assertEqual(code, 0, printed)
        self.assertNotIn(PREAMBLE, Path(row["output"]).read_text())

    def test_a_code_role_names_the_delegate_skill_even_when_the_profile_disables_it(self):
        models = {"bug-fix": ["session", OPUS, "codex"]}
        disabled = {**MODEL_MAP, "skills": {"disabled": [DELEGATE_SKILL, "poteto-agent"],
                                            "platform_disabled": {"telegram": [DELEGATE_SKILL]}}}
        hermes_skill_utils = types.ModuleType("agent.skill_utils")
        hermes_skill_utils.get_disabled_skill_names = lambda platform=None: {DELEGATE_SKILL, "poteto-agent"}
        with mock.patch.dict(sys.modules, {"agent": types.ModuleType("agent"), "agent.skill_utils": hermes_skill_utils}):
            lines = pstack(disabled, "roles", "--role", "bug-fix", models=models, plugins=WORKSTREAMS).splitlines()
            code, printed, _ = self.run_role("bug-fix", "--spec", GROK, config=disabled)
        self.assertEqual(lines, [WORK_START_LINE, f"{OPUS}  delegate_task option=opus ({GOAL})",
                                 f"codex  hermes pstack run {DELEGATE}"])
        self.assertEqual((code, routes(self.calls)), (0, ["--provider xai-oauth -m grok-4.7 -s pstack:poteto-agent"]))


class SessionSpecCommands(unittest.TestCase):
    def setUp(self):
        self.calls = fake_hermes_on_path(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.brief = self.tmp / "brief.md"
        self.brief.write_text("fix the bug")

    def run_role(self, *argv, models=MODELS, budget="", plugins=()) -> tuple[int, list[str]]:
        code, out = Cli(models, budget, plugins)("run", "--role", "bug-fix", *argv, "--brief", str(self.brief),
                                                 "--out", str(self.tmp / "run"), "--cwd", str(self.tmp))
        return code, out.splitlines()

    def test_run_takes_a_session_spec_one_shot_on_its_provider_model_and_effort_and_says_so(self):
        code, lines = self.run_role("--spec", f"{SESSION}@high", "--skill", "pstack:poteto-agent")
        self.assertEqual(code, 0, lines)
        self.assertEqual(routes(self.calls), ["--provider xai-oauth -m grok-4.7 --reasoning high -s pstack:poteto-agent"])
        label = "a-session-xai-oauth-grok-4.7"
        self.assertRegex(lines[1], rf"^ok   {label} \[{re.escape(SESSION)}@high\] [0-9.]+s -> "
                                   rf"{re.escape(str(self.tmp))}/run/{label}\.md$")
        self.assertEqual(lines[2:], [f"# {label} ran one-shot: {NO_PLUGIN}"])
        self.assertEqual((self.tmp / "run" / f"{label}.md").read_text(), "PONG\n")
        [row] = json.loads((self.tmp / "run" / "summary.json").read_text())["results"]
        self.assertEqual((row["spec"], row["ok"], row["note"]), (f"{SESSION}@high", True, f"ran one-shot: {NO_PLUGIN}"))
        self.assertEqual(sorted(path.name for path in (self.tmp / "run").glob("*.session.json")), [])

    def test_the_default_session_runner_runs_one_shot_on_the_profile_model_with_the_budget_effort(self):
        code, lines = self.run_role(models={}, budget="large")
        self.assertEqual(code, 0, lines)
        self.assertEqual(routes(self.calls), ["--reasoning xhigh -s pstack:poteto-agent"])
        self.assertEqual(lines[2:], [f"# a-session ran one-shot: {NO_PLUGIN}"])

    def test_run_cannot_start_a_workstream_and_says_who_can(self):
        code, lines = self.run_role("--spec", "session", "--spec", GROK, plugins=WORKSTREAMS)
        self.assertEqual(code, 0, lines)
        self.assertEqual(routes(self.calls), ["--provider xai-oauth -m grok-4.7 -s pstack:poteto-agent",
                                              "-s pstack:poteto-agent"])
        self.assertEqual(lines[3:], [f"# a-session ran one-shot: {NO_TOOL}"])

    def test_json_carries_the_one_shot_note(self):
        code, lines = self.run_role("--spec", "session", "--json")
        self.assertEqual(code, 0, lines)
        [row] = json.loads("\n".join(lines))["results"]
        self.assertEqual(row["note"], f"ran one-shot: {NO_PLUGIN}")

    def test_a_failed_session_spec_fails_the_run_with_its_reason(self):
        code, lines = self.run_role("--spec", "session:xai-oauth/no-such-model-xyz")
        self.assertEqual(code, 1, lines)
        self.assertRegex(lines[1], r"^FAIL a-session-xai-oauth-no-such-model-xyz .*\(unknown model no-such-model-xyz\)$")

    def test_send_is_not_a_command(self):
        with self.assertRaises(SystemExit) as refused:
            Cli()("send", str(self.tmp / "a-session"), "--brief", str(self.brief))
        self.assertEqual(refused.exception.code, 2)
        self.assertEqual(routes(self.calls), [])

    def test_a_signal_during_a_run_stops_runners_that_have_not_started_and_the_run_still_reports(self):
        runner = sys.modules[f"{PLUGIN}.pstack_runner"]
        before = signal.getsignal(signal.SIGTERM)
        run_plan = runner.run_plan

        def signalled(*args, **kwargs):
            self.assertTrue(callable(signal.getsignal(signal.SIGTERM)), "the run handles no SIGTERM")
            signal.raise_signal(signal.SIGTERM)
            return run_plan(*args, **kwargs)

        with mock.patch.object(runner, "_stop_asked", 0.0), mock.patch.object(runner, "run_plan", signalled):
            code, out = Cli()("run", "--role", "swarm workers", "--spec", GROK, "--brief", str(self.brief),
                              "--out", str(self.tmp / "run"), "--cwd", str(self.tmp))
        self.assertEqual(code, 1, out)
        self.assertRegex(out, r"(?m)^FAIL a-xai-oauth-grok-4\.7 .*\(stopped before the runner started\)$")
        self.assertEqual(routes(self.calls), [])
        self.assertIs(signal.getsignal(signal.SIGTERM), before)

    def probe(self, *argv, plugins=()) -> tuple[int, list[str]]:
        code, out = Cli(plugins=plugins)("probe", *argv)
        return code, out.splitlines()

    def test_probe_checks_a_session_spec_one_shot_and_says_the_workstreams_plugin_is_missing(self):
        code, lines = self.probe(f"{SESSION}@high", "session")
        self.assertEqual(code, 0, lines)
        self.assertEqual(routes(self.calls), ["", "--provider xai-oauth -m grok-4.7 --reasoning high"])
        self.assertRegex(lines[0], rf"^ok   {re.escape(SESSION)}@high  hermes pstack run  [0-9.]+s$")
        self.assertRegex(lines[1], r"^ok   session  hermes pstack run  [0-9.]+s$")
        self.assertEqual(lines[2:], [f"# {NO_PLUGIN}, so session runners run one-shot through hermes pstack run, "
                                     "as this probe ran them"])

    def test_probe_says_when_a_chat_starts_session_runners_with_work_start(self):
        code, lines = self.probe("session", plugins=WORKSTREAMS)
        self.assertEqual(code, 0, lines)
        self.assertEqual(routes(self.calls), [""])
        self.assertEqual(lines[1:], ["# the workstreams plugin is enabled, so a chat starts session runners with "
                                     "work_start. This probe ran them one-shot and started no workstream"])

    def test_probe_fails_a_session_spec_whose_model_does_not_answer(self):
        for plugins in ((), WORKSTREAMS):
            with self.subTest(plugins=plugins):
                code, lines = self.probe("session:xai-oauth/no-such-model-xyz", plugins=plugins)
                self.assertEqual(code, 1, lines)
                self.assertRegex(lines[0], r"^FAIL session:xai-oauth/no-such-model-xyz  hermes pstack run  [0-9.]+s  "
                                           r"unknown model no-such-model-xyz$")

    def test_probe_of_other_runners_says_nothing_about_workstreams(self):
        code, lines = self.probe(GROK, plugins=WORKSTREAMS)
        self.assertEqual(code, 0, lines)
        self.assertEqual([line for line in lines if "workstreams" in line], [])

    def test_detect_says_whether_a_session_spec_starts_a_workstream(self):
        self.assertIn("workstreams plugin (optional): enabled  -> spec: session[:<provider>/<model>]",
                      pstack({}, "detect", plugins=WORKSTREAMS).splitlines())
        self.assertIn("workstreams plugin (optional): not enabled  -> spec: session[:<provider>/<model>] runs one-shot",
                      pstack({}, "detect").splitlines())
        self.assertEqual([json.loads(pstack({}, "detect", "--json", plugins=plugins))["workstreams"]
                          for plugins in (WORKSTREAMS, ())], [True, False])


class RunOnly(unittest.TestCase):
    def setUp(self):
        self.calls = fake_hermes_on_path(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.brief = self.tmp / "brief.md"
        self.brief.write_text("Reply with exactly: PONG")
        self.out = self.tmp / "run"

    def run_only(self, role, only, *argv) -> tuple[int, str]:
        return Cli()("run", "--role", role, *argv, "--only", only, "--brief", str(self.brief),
                     "--out", str(self.out), "--cwd", str(self.tmp))

    def test_only_runs_the_chosen_entries_in_the_order_given(self):
        code, out = self.run_only("interrogate reviewers", "3, 1")
        self.assertEqual(code, 0, out)
        summary = json.loads((self.out / "summary.json").read_text())
        self.assertEqual([row["spec"] for row in summary["results"]], [GROK, OPUS])
        self.assertEqual(routes(self.calls),
                         ["--provider anthropic -m claude-opus-5-5", "--provider xai-oauth -m grok-4.7"])

    def test_an_entry_that_is_not_a_line_of_the_role_is_refused_before_anything_runs(self):
        panel = "role 'interrogate reviewers' has no entry"
        cases = (("bug-fix", "2", (), "role 'bug-fix' has no entry '2'; --only takes 1"),
                 ("bug-fix", "x", (), "role 'bug-fix' has no entry 'x'; --only takes 1"),
                 ("interrogate reviewers", "1,4", (), f"{panel} '4'; --only takes 1 to 3"),
                 ("interrogate reviewers", "0", (), f"{panel} '0'; --only takes 1 to 3"),
                 ("interrogate reviewers", "-1", (), f"{panel} '-1'; --only takes 1 to 3"),
                 ("interrogate reviewers", "1.5", (), f"{panel} '1.5'; --only takes 1 to 3"),
                 ("interrogate reviewers", "", (), f"{panel} ''; --only takes 1 to 3"),
                 ("interrogate reviewers", "1,,2", (), f"{panel} ''; --only takes 1 to 3"),
                 ("interrogate reviewers", "\uff12", (), f"{panel} '\uff12'; --only takes 1 to 3"),
                 ("interrogate reviewers", "9" * 5000, (), f"{panel} '{'9' * 5000}'; --only takes 1 to 3"),
                 ("swarm workers", "3", ("--spec", GROK, "--spec", SOL),
                  "the --spec list has no entry '3'; --only takes 1 to 2"))
        for role, only, argv, refusal in cases:
            with self.subTest(only=only, role=role):
                code, out = self.run_only(role, only, *argv)
                self.assertEqual((code, out), (2, f"pstack: {refusal}\n"))
                self.assertFalse(self.out.exists())
        self.assertEqual(self.calls.read_text(), "")

    def test_a_bad_entry_is_refused_before_the_brief_is_read(self):
        self.brief.unlink()
        code, out = self.run_only("bug-fix", "2")
        self.assertEqual((code, out), (2, "pstack: role 'bug-fix' has no entry '2'; --only takes 1\n"))
        self.assertFalse(self.out.exists())


class ProbeLine(NamedTuple):
    status: str
    spec: str
    error: str | None
    roles: str | None


class ProbeRoles(unittest.TestCase):
    def setUp(self):
        self.calls = fake_hermes_on_path(self)

    def probe(self, *argv, models=MODELS, budget="") -> tuple[int, list[ProbeLine]]:
        code, out = Cli(models, budget)("probe", *argv)
        lines = []
        for line in out.splitlines():
            if line.startswith("# "):
                continue
            m = PROBE_LINE.match(line)
            assert m and bool(m.group(3)) == m.group(2).startswith("session"), out
            lines.append(ProbeLine(*m.group(1, 2, 4, 5)))
        return code, lines

    def model_calls(self) -> list[str]:
        return self.calls.read_text().splitlines()

    def test_a_saved_value_for_a_retired_role_is_not_probed(self):
        retired = {"how explorer": [f"{GROK}@low"], "why synthesizer": ["codex"], "architect runners": [SOL, OPUS]}
        code, lines = self.probe("--roles", models=MODELS)
        calls = routes(self.calls)
        self.calls.write_text("")
        self.assertEqual(self.probe("--roles", models={**MODELS, **retired}), (code, lines))
        self.assertEqual(routes(self.calls), calls)

    def test_each_saved_runner_is_probed_once_with_the_budget_effort_and_names_its_roles(self):
        models = {**MODELS, "bug-fix": [SESSION], "hardest tasks": [SESSION, OPUS], "swarm workers": [f"{GROK}@low"]}
        code, lines = self.probe("--roles", models=models, budget="large")
        self.assertEqual(code, 0, lines)
        self.assertEqual(lines, [
            ("ok  ", "session@xhigh", None, "feature, refactoring; perf-issue; hillclimb"),
            ("ok  ", f"{SESSION}@xhigh", None, "bug-fix; hardest tasks"),
            ("ok  ", f"{OPUS}@xhigh", None, "hardest tasks; arena runners; arena cross-judge pool; "
                                            "interrogate reviewers"),
            ("ok  ", f"{GROK}@xhigh", None, "arena runners; arena cross-judge pool; "
                                            "interrogate reviewers"),
            ("ok  ", f"{SOL}@xhigh", None, "arena cross-judge pool; interrogate reviewers"),
            ("ok  ", f"{GROK}@low", None, "swarm workers"),
        ])
        self.assertEqual(routes(self.calls), [
            "--provider anthropic -m claude-opus-5-5 --reasoning xhigh",
            "--provider openai-codex -m gpt-6.1-sol --reasoning xhigh",
            "--provider xai-oauth -m grok-4.7 --reasoning low",
            "--provider xai-oauth -m grok-4.7 --reasoning xhigh",
            "--provider xai-oauth -m grok-4.7 --reasoning xhigh",
            "--reasoning xhigh",
        ])

    def test_a_failing_saved_runner_names_its_roles_and_exits_1(self):
        code, lines = self.probe("--roles", models={"bug-fix": [NO_SUCH], "hardest tasks": [GROK, NO_SUCH],
                                                    "interrogate reviewers": [NO_SUCH, NO_SUCH]})
        self.assertEqual(code, 1, lines)
        self.assertEqual(lines, [("ok  ", "session", None, "feature, refactoring; perf-issue; hillclimb"),
                                 ("FAIL", NO_SUCH, "unknown model no-such-model-xyz",
                                  "bug-fix; hardest tasks; interrogate reviewers"),
                                 ("ok  ", GROK, None, "hardest tasks")])
        self.assertEqual(len(self.model_calls()), 3)

    def test_a_profile_without_settings_probes_the_default_session_runner_once(self):
        code, lines = self.probe("--roles", models={})
        self.assertEqual(code, 0, lines)
        self.assertEqual(lines, [("ok  ", "session", None, "; ".join(CODE_ROLES))])
        self.assertEqual(routes(self.calls), [""])

    def test_every_role_on_inherit_leaves_nothing_to_probe(self):
        code, out = Cli({role: ["inherit"] for role in CODE_ROLES}, "large")("probe", "--roles")
        self.assertEqual((code, out), (0, "nothing to probe: every role is inherit, "
                                          "which runs on the session model\n"))
        self.assertEqual(self.model_calls(), [])

    def test_probe_takes_specs_or_roles_but_not_both(self):
        for argv in ((), ("--roles", GROK)):
            with self.subTest(argv=argv):
                code, out = Cli()("probe", *argv)
                self.assertEqual(code, 2, out)
                self.assertTrue(out.startswith("pstack: "), out)
                self.assertIn("hermes pstack probe <spec>...", out)
                self.assertIn("hermes pstack probe --roles", out)
        self.assertEqual(self.model_calls(), [])

    def test_explicit_specs_still_probe_each_one_given_without_roles(self):
        code, lines = self.probe(GROK, GROK, NO_SUCH)
        self.assertEqual(code, 1, lines)
        self.assertEqual(lines, [("ok  ", GROK, None, None), ("ok  ", GROK, None, None),
                                 ("FAIL", NO_SUCH, "unknown model no-such-model-xyz", None)])
        self.assertEqual(len(self.model_calls()), 3)


ROUTE_OPTIONS = [
    {"name": "grok", "description": "A third family.", "provider": "xai-oauth", "model": "grok-4.7"},
    {"name": "sol", "description": "Another family.", "provider": "openai-codex", "model": "gpt-6.1-sol"},
]
ROUTED = delegation("model_map", ROUTE_OPTIONS, default=None)
VIA_RUN, VIA_GROK, VIA_SOL = "hermes pstack run", "delegate_task option=grok", "delegate_task option=sol"
TIER_REFUSED = ("service_tier 'ultrafast' is not available for model 'grok-4.7' on provider 'xai-oauth'. "
                "Omit service_tier or choose a model/provider that offers it.")
CHILD_TIMEOUT = ("Subagent timed out after 60.0s with 1 API call(s) completed — no progress in that window "
                 "(no completed call, tool change, or activity-clock tick): a stalled provider request or an "
                 "unresponsive network request.")
ON_DEFAULT = delegation("model_map", ROUTE_OPTIONS, default="grok")
VIA_DEFAULT = "delegate_task (model_map default grok)"


def task_result(label="grok", route=None, **entry) -> str:
    model = {"grok": "grok-4.7", "sol": "gpt-6.1-sol"}.get(label, "claude-sonnet-5-5")
    return json.dumps({"results": [{
        "task_index": 0, "status": "completed", "summary": "PONG", "api_calls": 1, "model": model, **entry,
        "route": {"backend": "model_map", "label": label, "provider": "xai-oauth", "model": model,
                  "reasoning_effort": None, "service_tier": "normal", **(route or {})}}],
        "total_duration_seconds": 1.0})


# The child Hermes's default backend builds from each kind of delegation pin, under an xai-oauth session: the
# provider it resolves and the model name the result reports. HermesPinBranches checks the table against Hermes.
PIN_SESSION = {"provider": "xai-oauth", "model": "grok-4.7", "base_url": "https://api.x.ai/v1"}
PIN_BRANCHES = {
    "provider written": ({"provider": "anthropic", "model": "claude-haiku-4.5"}, "anthropic", "claude-haiku-4-5"),
    "base_url on api.anthropic.com": ({"model": "claude-haiku-4.5", "base_url": "https://api.anthropic.com/v1",
                                       "api_key": "sk-ant-x"}, "anthropic", "claude-haiku-4-5"),
    "base_url on chatgpt.com codex": ({"model": "openai/gpt-6.1-sol", "api_key": "x",
                                       "base_url": "https://chatgpt.com/backend-api/codex"}, "openai-codex", "gpt-6.1-sol"),
    "base_url on another host": ({"model": "claude-haiku-4.5", "base_url": "http://127.0.0.1:4000/v1",
                                  "api_key": "local"}, "custom", "claude-haiku-4.5"),
    "provider and base_url on another host": ({"provider": "anthropic", "model": "claude-haiku-4.5",
                                               "base_url": "http://127.0.0.1:4000/v1", "api_key": "local"},
                                              "custom", "claude-haiku-4.5"),
    "model only": ({"model": "Grok-4.7"}, "xai-oauth", "Grok-4.7"),
}


def unlabelled(**entry) -> str:
    """A default-backend result: Hermes labels no route there and reports no fallback."""
    return json.dumps({"results": [{"task_index": 0, "status": "completed", "summary": "PONG",
                                    "model": "claude-sonnet-5-5", **entry}]})


FALLBACK_CAVEAT = ("the inherit delegate_task line shows that the delegation route answers, not which model answered. "
                   "delegation.fallback_providers is set, so a fallback model can answer in place of the pin")


@unittest.skipUnless(os.environ.get("PSTACK_HERMES_PYTHON"), "PSTACK_HERMES_PYTHON names no Python that hosts Hermes")
class HermesPinBranches(unittest.TestCase):
    def test_hermes_builds_each_pinned_child_as_the_table_says_with_no_fallback_chain(self):
        script = Path(__file__).with_name("hermes_branches.py")
        built = subprocess.run([os.environ["PSTACK_HERMES_PYTHON"], str(script), json.dumps(PIN_SESSION)],
                               input=json.dumps([b[0] for b in PIN_BRANCHES.values()]), capture_output=True, text=True)
        self.assertEqual(built.returncode, 0, built.stderr[-2000:])
        self.assertEqual(json.loads(built.stdout.splitlines()[-1]),
                         [{"provider": provider, "model": model, "fallback_chain": None}
                          for _, provider, model in PIN_BRANCHES.values()])


class RouteLine(NamedTuple):
    status: str
    spec: str
    path: str | None
    error: str | None
    roles: str | None


class ProbeRoutes(unittest.TestCase):
    def setUp(self):
        self.calls = fake_hermes_on_path(self)

    def probe(self, *argv, config=ROUTED, models=MODELS, **routes) -> tuple[int, list[RouteLine]]:
        with mock.patch.dict("os.environ", {"FAKE_HERMES_ROUTES": json.dumps(routes)}):
            code, out = Cli(models)("probe", *argv, config=config)
        lines = []
        for line in out.splitlines():
            if line.startswith("# "):
                continue
            m = PROBE_LINE.match(line)
            assert m, out
            lines.append(RouteLine(*m.groups()))
        return code, lines

    def route_sessions(self) -> list[str]:
        return [call for call in self.calls.read_text().splitlines() if "stream-json" in call]

    def test_a_runner_an_option_serves_is_probed_as_a_subprocess_and_on_its_delegate_task_route(self):
        code, lines = self.probe(GROK, grok=task_result())
        self.assertEqual(code, 0, lines)
        self.assertEqual(lines, [("ok  ", GROK, VIA_RUN, None, None), ("ok  ", GROK, VIA_GROK, None, None)])
        self.assertEqual(len(self.route_sessions()), 1)

    def test_a_route_hermes_refuses_fails_the_probe_while_the_subprocess_passes(self):
        code, lines = self.probe(GROK, grok=json.dumps({"error": TIER_REFUSED}))
        self.assertEqual(code, 1, lines)
        self.assertEqual(lines[0], ("ok  ", GROK, VIA_RUN, None, None))
        self.assertEqual(lines[1][:3], ("FAIL", GROK, VIA_GROK))
        self.assertIn(TIER_REFUSED, lines[1].error or "")

    def test_each_way_a_route_child_misses_fails_the_route_line(self):
        cases = {
            "child failed": (task_result(status="failed", summary="xai-oauth didn't respond in time",
                                         error="Connection error.", failure_reason="timeout"), "Connection error."),
            "a fallback answered": (task_result(route={"provider": "openrouter", "model": "x-ai/grok-4.7",
                                                       "fallback_activated": True}), "fallback"),
            "another option ran": (task_result(label="sonnet"), "sonnet"),
            "wrong reply": (task_result(summary="pong?"), "pong?"),
            "no delegate_task call": (None, "delegate_task"),
            "the child hit delegation.child_timeout_seconds": (
                task_result(status="timeout", summary=None, error=CHILD_TIMEOUT), f"timeout: {CHILD_TIMEOUT}"),
        }
        for case, (reply, reason) in cases.items():
            with self.subTest(case):
                code, lines = self.probe(GROK, grok=reply)
                self.assertEqual(code, 1, lines)
                self.assertEqual(lines[0], ("ok  ", GROK, VIA_RUN, None, None))
                self.assertEqual(lines[1][:3], ("FAIL", GROK, VIA_GROK))
                self.assertIn(reason, lines[1].error or "")

    def test_probe_roles_adds_a_route_line_only_for_runners_an_option_serves(self):
        code, lines = self.probe("--roles", models={"swarm workers": [GROK], "interrogate reviewers": [OPUS, SOL, GROK]},
                                 grok=task_result(status="failed", error="HTTP 401: invalid x-api-key"),
                                 sol=task_result(label="sol"))
        self.assertEqual(code, 1, lines)
        both = "swarm workers; interrogate reviewers"
        self.assertEqual([line._replace(error=None) for line in lines], [
            ("ok  ", "session", VIA_RUN, None, "; ".join(CODE_ROLES)),
            ("ok  ", GROK, VIA_RUN, None, both),
            ("FAIL", GROK, VIA_GROK, None, both),
            ("ok  ", OPUS, None, None, "interrogate reviewers"),
            ("ok  ", SOL, VIA_RUN, None, "interrogate reviewers"),
            ("ok  ", SOL, VIA_SOL, None, "interrogate reviewers"),
        ])
        self.assertIn("HTTP 401: invalid x-api-key", lines[2].error or "")
        self.assertEqual([line.error for line in lines if line.status == "ok  "], [None] * 5)

    def test_a_runner_no_option_serves_keeps_the_single_subprocess_probe(self):
        cases = {"no option for the spec": (OPUS, ROUTED),
                 "backend is not model_map": (GROK, delegation(None, ROUTE_OPTIONS, default=None))}
        for case, (spec, config) in cases.items():
            with self.subTest(case):
                code, lines = self.probe(spec, config=config, grok=task_result())
                self.assertEqual((code, lines), (0, [("ok  ", spec, None, None, None)]))
        self.assertEqual(self.route_sessions(), [])

    def test_inherit_runners_are_probed_on_the_model_map_default_a_task_without_an_option_takes(self):
        runner = sys.modules[f"{PLUGIN}.pstack_runner"]
        code, lines = self.probe("--roles", config=ON_DEFAULT, models={role: ["inherit"] for role in CODE_ROLES},
                                 **{"no option": task_result()})
        self.assertEqual(code, 0, lines)
        every_role = "; ".join(runner.ROLES)
        self.assertEqual(lines, [("ok  ", "inherit", VIA_RUN, None, every_role),
                                 ("ok  ", "inherit", VIA_DEFAULT, None, every_role)])
        self.assertEqual(len(self.route_sessions()), 1)

    def test_an_inherit_route_that_ran_elsewhere_or_failed_fails_its_line(self):
        pinned = {"delegation": {"backend": "default", "provider": "anthropic", "model": "claude-sonnet-5-5"}}
        on_pin = "delegate_task (delegation.provider anthropic, delegation.model claude-sonnet-5-5)"
        cases = {"another option answered": (ON_DEFAULT, task_result(label="sol"), VIA_DEFAULT,
                                             "route.label sol, not option grok"),
                 "the default option failed": (ON_DEFAULT, task_result(status="failed", error="HTTP 401: bad key"),
                                               VIA_DEFAULT, "HTTP 401: bad key"),
                 "the pin failed": (pinned, unlabelled(status="failed", error="HTTP 404: model: no-such-model"),
                                    on_pin, "HTTP 404: model: no-such-model"),
                 "the pin answered wrong": (pinned, unlabelled(summary="pong?"), on_pin, "pong?"),
                 "Hermes refused the pin": (pinned, json.dumps({"error": "Cannot resolve delegation provider"}),
                                            on_pin, "Cannot resolve delegation provider")}
        for case, (config, reply, path, reason) in cases.items():
            with self.subTest(case):
                code, lines = self.probe("inherit", config=config, **{"no option": reply})
                self.assertEqual(code, 1, lines)
                self.assertEqual(lines[0], ("ok  ", "inherit", VIA_RUN, None, None))
                self.assertEqual(lines[1][:3], ("FAIL", "inherit", path))
                self.assertIn(reason, lines[1].error or "")

    def test_a_healthy_pin_passes_in_every_branch_of_hermes_resolution_whatever_name_the_child_reports(self):
        for case, (section, _, model) in PIN_BRANCHES.items():
            with self.subTest(case):
                out = self.probe_out("inherit", config={"delegation": {"backend": "default", **section}},
                                     reply=unlabelled(model=model))
                self.assertEqual(out[0], 0, out)
                self.assertEqual([line.split()[0] for line in out[1]], ["ok", "ok"], out)

    def test_a_pin_with_a_fallback_chain_passes_and_says_a_fallback_can_answer_in_its_place(self):
        chain = [{"provider": "openrouter", "model": "anthropic/claude-haiku-4.5"}]
        pin = {"backend": "default", "provider": "anthropic", "model": "claude-haiku-4.5"}
        for model in ("claude-haiku-4-5", "anthropic/claude-haiku-4.5", "fallback-model"):
            with self.subTest(model):
                code, lines = self.probe_out("inherit", config={"delegation": {**pin, "fallback_providers": chain}},
                                             reply=unlabelled(model=model))
                self.assertEqual(code, 0, lines)
                self.assertEqual([line.split()[0] for line in lines], ["ok", "ok", "#"], lines)
                self.assertEqual(lines[2], f"# {FALLBACK_CAVEAT}")
        roles = {**MODELS, "swarm workers": ["inherit"]}
        code, lines = self.probe_out("--roles", models=roles, config={"delegation": {**pin, "fallback_providers": chain}},
                                     reply=unlabelled())
        self.assertIn(f"# {FALLBACK_CAVEAT}", lines)
        for empty in (None, [], {}):
            with self.subTest(fallback_providers=empty):
                code, lines = self.probe_out("inherit", config={"delegation": {**pin, "fallback_providers": empty}},
                                             reply=unlabelled())
                self.assertEqual((code, [line.split()[0] for line in lines]), (0, ["ok", "ok"]), lines)
        unpinned = {"delegation": {"backend": "default", "fallback_providers": chain}}
        code, lines = self.probe_out("inherit", config=unpinned, reply=unlabelled())
        self.assertEqual((code, [line.split()[0] for line in lines]), (0, ["ok"]), lines)

    def probe_out(self, *argv, config, reply, models=MODELS) -> tuple[int, list[str]]:
        with mock.patch.dict("os.environ", {"FAKE_HERMES_ROUTES": json.dumps({"no option": reply})}):
            code, out = Cli(models)("probe", *argv, config=config)
        return code, out.splitlines()

    def test_inherit_on_the_parents_own_route_keeps_one_line_and_leaves_nothing_to_probe_in_roles(self):
        all_inherit = {role: ["inherit"] for role in CODE_ROLES}
        for case, config in {"model_map without a default": ROUTED, "default backend unpinned": {}}.items():
            with self.subTest(case):
                self.assertEqual(self.probe("inherit", config=config), (0, [("ok  ", "inherit", None, None, None)]))
                code, out = Cli(all_inherit)("probe", "--roles", config=config)
                self.assertEqual((code, out), (0, "nothing to probe: every role is inherit, "
                                                  "which runs on the session model\n"))
        self.assertEqual(self.route_sessions(), [])

    def test_inherit_is_probed_on_the_route_each_backend_gives_a_task_that_names_no_option(self):
        profiles = {"profiles": [{"name": "coder", "description": "Writes code."}], "default": "coder"}
        cases = {
            "default backend pin": (
                {"delegation": {"backend": "default", "provider": "anthropic", "model": "claude-sonnet-5-5"}},
                unlabelled(), "delegate_task (delegation.provider anthropic, delegation.model claude-sonnet-5-5)"),
            "profile_routes default": (
                {"delegation": {"backend": "profile_routes", "backends": {"profile_routes": profiles}}},
                task_result(label="coder"), "delegate_task (profile_routes default coder)"),
        }
        for case, (config, reply, path) in cases.items():
            with self.subTest(case):
                code, lines = self.probe("inherit", config=config, **{"no option": reply})
                self.assertEqual((code, lines), (0, [("ok  ", "inherit", VIA_RUN, None, None),
                                                     ("ok  ", "inherit", path, None, None)]))
        unknown = {"delegation": {"backend": "profile_routes",
                                  "backends": {"profile_routes": {**profiles, "default": "writer"}}}}
        self.assertEqual(self.probe("inherit", config=unknown), (0, [("ok  ", "inherit", None, None, None)]))

    def test_every_line_runs_at_once_and_prints_in_the_order_of_the_specs(self):
        with mock.patch.dict("os.environ", {"FAKE_HERMES_TOGETHER": "5"}):
            code, lines = self.probe(GROK, OPUS, SOL, grok=task_result(), sol=task_result(label="sol"))
        self.assertEqual(code, 0, lines)
        self.assertEqual(lines, [("ok  ", GROK, VIA_RUN, None, None), ("ok  ", GROK, VIA_GROK, None, None),
                                 ("ok  ", OPUS, None, None, None),
                                 ("ok  ", SOL, VIA_RUN, None, None), ("ok  ", SOL, VIA_SOL, None, None)])

    def test_a_signal_during_a_probe_stops_its_runners_and_the_probe_still_reports(self):
        runner = sys.modules[f"{PLUGIN}.pstack_runner"]
        before = signal.getsignal(signal.SIGTERM)
        probe = runner.probe

        def signalled(*args, **kwargs):
            handler = signal.getsignal(signal.SIGTERM)
            self.assertTrue(callable(handler), "the probe handles no SIGTERM")
            handler(signal.SIGTERM, None)
            return probe(*args, **kwargs)

        with mock.patch.object(runner, "_stop_asked", 0.0), mock.patch.object(runner, "probe", signalled):
            code, lines = self.probe(OPUS)
        self.assertEqual((code, lines), (1, [("FAIL", OPUS, None, "stopped before the runner started", None)]))
        self.assertEqual(self.calls.read_text(), "")
        self.assertIs(signal.getsignal(signal.SIGTERM), before)


if __name__ == "__main__":
    unittest.main()
