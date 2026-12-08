"""Unit tests for pstack_runner (stdlib unittest; run: python3 -m unittest discover -s tests)."""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import pstack_runner as r  # noqa: E402
from support import Git  # noqa: E402


class ParseSpec(unittest.TestCase):
    def test_round_trips(self):
        for text in ("inherit", "hermes:copilot/gpt-5.5", "hermes:anthropic/claude-opus-5-5@max",
                     "codex", "codex:gpt-5.5@high", "claude:opus@low",
                     "session", "session@high", "session:xai-oauth/grok-4.7@xhigh"):
            self.assertEqual(str(r.parse_spec(text)), text)

    def test_session_spec_fields(self):
        self.assertEqual(r.parse_spec("session"), r.Spec("session"))
        self.assertEqual(r.parse_spec("session:xai-oauth/grok-4.7@xhigh"),
                         r.Spec("session", "xai-oauth", "grok-4.7", "xhigh"))

    def test_aliases_mean_inherit(self):
        self.assertEqual(r.parse_spec("auto"), r.Spec("inherit"))
        self.assertEqual(r.parse_spec("inherit-parent"), r.Spec("inherit"))

    def test_rejects_bad_specs(self):
        for text in ("gpt-5", "hermes:copilot", "codex@ultra", "inherit@high", "claude:",
                     "session:xai-oauth", "session:", "sessions"):
            with self.assertRaises(r.SpecError, msg=text):
                r.parse_spec(text)

    def test_hermes_runners_read_provider_model_and_effort_the_way_hermes_names_a_route(self):
        cases = {
            "hermes:custom:lab/qwen3": r.Spec("hermes", "custom:lab", "qwen3"),
            "hermes:vertex/claude-opus-4@20250514": r.Spec("hermes", "vertex", "claude-opus-4@20250514"),
            "hermes:vertex/claude-opus-4@20250514@high": r.Spec("hermes", "vertex", "claude-opus-4@20250514", "high"),
            "hermes:openrouter/anthropic/claude-sonnet-4": r.Spec("hermes", "openrouter", "anthropic/claude-sonnet-4"),
            "hermes:openai-codex/gpt-6.1-sol@ultra": r.Spec("hermes", "openai-codex", "gpt-6.1-sol", "ultra"),
            "hermes:anthropic/claude-opus-5-5@minimal": r.Spec("hermes", "anthropic", "claude-opus-5-5", "minimal"),
            "hermes:custom:lab/qwen3@none": r.Spec("hermes", "custom:lab", "qwen3", "none"),
            "session:custom:lab/qwen3@none": r.Spec("session", "custom:lab", "qwen3", "none"),
            "session:vertex/claude-opus-4@20250514": r.Spec("session", "vertex", "claude-opus-4@20250514"),
            "session@ultra": r.Spec("session", effort="ultra"),
        }
        for text, spec in cases.items():
            with self.subTest(text=text):
                self.assertEqual(r.parse_spec(text), spec)
                self.assertEqual(str(spec), text)

    def test_a_letters_only_suffix_must_be_an_effort_that_runner_takes(self):
        for text, effort in (("hermes:anthropic/claude-opus-5-5@hgih", "hgih"), ("session@hgih", "hgih"),
                             ("session:custom:lab/qwen3@off", "off"), ("codex@none", "none"),
                             ("codex:gpt-5.5@minimal", "minimal"), ("claude:opus@ultra", "ultra"),
                             ("codex@false", "false"), ("claude:opus@Disabled", "Disabled")):
            with self.subTest(text=text), self.assertRaisesRegex(r.SpecError, f"invalid effort '{effort}'"):
                r.parse_spec(text)
        for text in ("hermes:a/m@", "hermes:/m", "hermes:a/@high", "hermes:a b/m", "codex:gpt-5.5@20250514",
                     "inherit@High"):
            with self.subTest(text=text), self.assertRaises(r.SpecError):
                r.parse_spec(text)

    def test_an_effort_reads_in_any_case_and_saves_as_the_name_hermes_and_work_start_take(self):
        cases = {
            "hermes:anthropic/claude-opus-5-5@High": r.Spec("hermes", "anthropic", "claude-opus-5-5", "high"),
            "hermes:xai-oauth/grok-4.7@ULTRA": r.Spec("hermes", "xai-oauth", "grok-4.7", "ultra"),
            "hermes:vertex/claude-opus-4@20250514@XHigh": r.Spec("hermes", "vertex", "claude-opus-4@20250514", "xhigh"),
            "session@False": r.Spec("session", effort="none"),
            "session:custom:lab/qwen3@disabled": r.Spec("session", "custom:lab", "qwen3", "none"),
            "hermes:custom:lab/qwen3@FALSE": r.Spec("hermes", "custom:lab", "qwen3", "none"),
            "codex:gpt-5.5@High": r.Spec("codex", model="gpt-5.5", effort="high"),
            "claude:opus@Max": r.Spec("claude", model="opus", effort="max"),
        }
        for text, spec in cases.items():
            with self.subTest(text=text):
                self.assertEqual(r.parse_spec(text), spec)
                self.assertEqual(r.parse_spec(str(spec)), spec)

    def test_labels_are_filesystem_safe(self):
        self.assertEqual(r.parse_spec("hermes:copilot/gpt-5.5@high").label, "copilot-gpt-5.5")
        self.assertEqual(r._labels([r.Spec("inherit"), r.Spec("inherit")]), ["a-inherit", "b-inherit"])
        self.assertEqual(r.parse_spec("session@high").label, "session")
        self.assertEqual(r.parse_spec("session:xai-oauth/grok-4.7@high").label, "session-xai-oauth-grok-4.7")
        self.assertEqual(r.parse_spec("hermes:custom:lab/qwen3@none").label, "custom-lab-qwen3")
        self.assertEqual(r.parse_spec("hermes:vertex/claude-opus-4@20250514").label, "vertex-claude-opus-4-20250514")


class ResolveRoles(unittest.TestCase):
    def test_defaults(self):
        roles = r.resolve_roles({})
        self.assertEqual(set(roles), set(r.ROLES))
        self.assertEqual([str(s) for s in roles["interrogate reviewers"]], ["inherit", "inherit"])
        self.assertEqual([str(s) for s in roles["judgment and prose"]], ["inherit"])
        for role in ("feature, refactoring", "bug-fix", "perf-issue", "hillclimb", "hardest tasks"):
            with self.subTest(role=role):
                self.assertEqual(roles[role], [r.Spec("session")])
                self.assertEqual(r.resolve_roles({"budget": "large"})[role], [r.Spec("session", effort="xhigh")])

    def test_overrides_and_budget(self):
        roles = r.resolve_roles({
            "budget": "large",
            "models": {"interrogate reviewers": ["inherit", "hermes:copilot/gpt-5.5", "codex@medium"],
                       "swarm workers": "codex, inherit",
                       "bug-fix": ["session", "session:xai-oauth/grok-4.7@low"]},
        })
        self.assertEqual([str(s) for s in roles["interrogate reviewers"]],
                         ["inherit", "hermes:copilot/gpt-5.5@xhigh", "codex@medium"])
        self.assertEqual([str(s) for s in roles["swarm workers"]], ["codex@xhigh", "inherit"])
        self.assertEqual([str(s) for s in roles["bug-fix"]], ["session@xhigh", "session:xai-oauth/grok-4.7@low"])

    def test_unknown_role(self):
        with self.assertRaises(r.SpecError):
            r.check_role("how critics")


class SessionRoles(unittest.TestCase):
    def test_only_the_code_roles_take_session_specs(self):
        for role in r.ROLES:
            with self.subTest(role=role):
                if role in r.CODE_ROLES:
                    self.assertEqual(r.check_role_specs(role, specs("session")), specs("session"))
                else:
                    with self.assertRaisesRegex(r.SpecError, re.escape(f"{role} stays disposable")):
                        r.check_role_specs(role, specs("inherit", "session"))
                    self.assertEqual(r.check_role_specs(role, specs("inherit")), specs("inherit"))

    def test_a_saved_session_spec_on_a_panel_role_fails_and_names_the_fix(self):
        with self.assertRaisesRegex(r.SpecError, r"stays disposable\. .*hermes pstack unset 'arena runners'"):
            r.resolve_roles({"models": {"arena runners": ["session", "inherit"]}})

    def test_a_runner_writes_the_preamble_that_spawning_tells_the_parent_to_write(self):
        spawning = (r.PLUGIN_ROOT / "skills" / "poteto-mode" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn(f"`{r.DELEGATE_PREAMBLE}`", spawning)

    def test_eval_candidates_run_organic_so_the_runner_adds_no_worker_line(self):
        eval_playbook = r.PLUGIN_ROOT / "skills" / "poteto-mode" / "references" / "playbook-eval.md"
        runs = re.findall(r"`(hermes pstack run [^`]*)`", eval_playbook.read_text(encoding="utf-8"))
        self.assertTrue(runs)
        for run in runs:
            self.assertIn("--organic", run.split())


OPUS = "anthropic/claude-opus-5-5"
SOL = "openai-codex/gpt-6.1-sol"
MODEL_MAP = {"backend": "model_map", "backends": {"model_map": {"options": [
    {"name": "opus", "description": "Hard work.", "provider": "anthropic", "model": "claude-opus-5-5"},
    {"name": "opus-high", "description": "Hard work.", "provider": "Anthropic", "model": "claude-opus-5-5",
     "reasoning_effort": "High"},
]}}}


def specs(*texts):
    return [r.parse_spec(t) for t in texts]


def new_repo(git: Git, path: Path) -> Path:
    git(path.parent, "init", "-q", path.name)
    (path / "f.txt").write_text("x")
    git(path, "add", ".")
    git(path, "commit", "-qm", "init")
    return path


def paths(dispatches):
    return [(d.via, d.option) for d in dispatches]


def plan(runners, section, workstreams=False, role="swarm workers"):
    return r.plan_dispatch(role, runners, r.parse_delegation(section), workstreams=workstreams)


DELEGATE = 'skills=["pstack:poteto-agent"]'


class PlanDispatch(unittest.TestCase):
    def test_each_runner_takes_its_own_path(self):
        planned = plan(specs("inherit", f"hermes:{OPUS}", f"hermes:{SOL}", "codex@high", "claude"), MODEL_MAP)
        self.assertEqual(paths(planned), [(r.VIA_DELEGATE, ""), (r.VIA_DELEGATE, "opus"), (r.VIA_RUN, ""),
                                          (r.VIA_RUN, ""), (r.VIA_RUN, "")])
        self.assertEqual([d.reason for d in planned],
                         ["", "", f"no model_map option for hermes:{SOL}", "", ""])

    def test_provider_and_effort_match_as_hermes_reads_them(self):
        planned = plan(specs(f"hermes:{OPUS}@high", f"hermes:{OPUS}@low"), MODEL_MAP)
        self.assertEqual(paths(planned), [(r.VIA_DELEGATE, "opus-high"), (r.VIA_RUN, "")])

    def test_hermes_runners_need_model_map_to_be_the_backend(self):
        for section in ({**MODEL_MAP, "backend": "default"}, {**MODEL_MAP, "backend": None}, None):
            planned = plan(specs("inherit", f"hermes:{OPUS}"), section)
            self.assertEqual(paths(planned), [(r.VIA_DELEGATE, ""), (r.VIA_RUN, "")], msg=section)
            self.assertEqual(planned[1].reason, "delegation.backend is default, not model_map")
        spelled = {**MODEL_MAP, "backend": " Model_Map "}
        self.assertEqual(paths(plan(specs(f"hermes:{OPUS}"), spelled)), [(r.VIA_DELEGATE, "opus")])

    def test_dispatch_line_starts_with_the_spec(self):
        delegate, run, plain = plan(specs(f"hermes:{OPUS}", f"hermes:{SOL}@xhigh", "codex@high"), MODEL_MAP)
        self.assertEqual(str(delegate), f"hermes:{OPUS}  delegate_task option=opus")
        self.assertEqual(str(run),
                         f"hermes:{SOL}@xhigh  hermes pstack run (no model_map option for hermes:{SOL}@xhigh)")
        self.assertEqual(str(plain), "codex@high  hermes pstack run")

    def test_a_session_runner_is_a_work_start_call_with_the_route_of_its_spec(self):
        runners = specs("session", "session@xhigh", f"session:{OPUS}", "session:custom:lab/qwen3@none")
        for section in (MODEL_MAP, None):
            planned = plan(runners, section, workstreams=True, role="bug-fix")
            self.assertEqual([str(d) for d in planned], [
                f"session  work_start {DELEGATE} (follow-up turns: work_send)",
                f"session@xhigh  work_start reasoning=xhigh {DELEGATE} (follow-up turns: work_send)",
                f"session:{OPUS}  work_start provider=anthropic model=claude-opus-5-5 {DELEGATE} "
                "(follow-up turns: work_send)",
                f"session:custom:lab/qwen3@none  work_start provider=custom:lab model=qwen3 reasoning=none {DELEGATE} "
                "(follow-up turns: work_send)"])
            self.assertEqual([d.as_json()["args"] for d in planned], [
                {}, {"reasoning": "xhigh"}, {"provider": "anthropic", "model": "claude-opus-5-5"},
                {"provider": "custom:lab", "model": "qwen3", "reasoning": "none"}])
            self.assertEqual({d.via for d in planned}, {r.VIA_WORK})

    def test_a_session_runner_runs_one_shot_without_the_workstreams_plugin(self):
        for section in (MODEL_MAP, None):
            [planned] = plan(specs(f"session:{OPUS}@high"), section, workstreams=False, role="bug-fix")
            self.assertEqual(str(planned), f"session:{OPUS}@high  hermes pstack run {DELEGATE} "
                                           "(one-shot: the workstreams plugin is not enabled)")
            self.assertEqual(planned.as_json()["args"], {})

    def test_only_a_session_runner_follows_the_workstreams_plugin(self):
        runners = specs("inherit", f"hermes:{OPUS}", f"hermes:{SOL}", "codex@high", "claude")
        self.assertEqual(plan(runners, MODEL_MAP, workstreams=True), plan(runners, MODEL_MAP, workstreams=False))
        self.assertEqual(r.unserved({"bug-fix": specs("session", f"session:{OPUS}")}, r.parse_delegation(None)), [])


class BuildCommand(unittest.TestCase):
    def setUp(self):
        self.brief = Path("/tmp/brief.md")
        self.last = Path("/tmp/last.md")

    def test_inherit_uses_session_model(self):
        cmd = r.build_command(r.Spec("inherit"), self.brief, skills=["pstack:poteto-agent"],
                              last_message_file=self.last)
        self.assertEqual(cmd[:4], ["hermes", "chat", "--oneshot", "-Q"])
        self.assertNotIn("-m", cmd)
        self.assertIn("--query-file", cmd)
        self.assertEqual(cmd[-2:], ["-s", "pstack:poteto-agent"])

    def test_hermes_provider_model_effort(self):
        cmd = r.build_command(r.parse_spec("hermes:copilot/gpt-5.5@high"), self.brief, skills=[],
                              last_message_file=self.last)
        self.assertIn("--provider", cmd)
        self.assertEqual(cmd[cmd.index("--provider") + 1], "copilot")
        self.assertEqual(cmd[cmd.index("-m") + 1], "gpt-5.5")
        self.assertEqual(cmd[cmd.index("--reasoning") + 1], "high")

    def test_a_session_spec_builds_the_one_shot_command_of_its_route(self):
        cmd = r.build_command(r.parse_spec("session:custom:lab/qwen3@none"), self.brief, skills=[],
                              last_message_file=self.last)
        self.assertEqual(cmd[:4], ["hermes", "chat", "--oneshot", "-Q"])
        self.assertEqual(cmd[cmd.index("--provider") + 1], "custom:lab")
        self.assertEqual(cmd[cmd.index("-m") + 1], "qwen3")
        self.assertEqual(cmd[cmd.index("--reasoning") + 1], "none")
        default = r.build_command(r.parse_spec("session@xhigh"), self.brief, skills=["pstack:poteto-agent"],
                                  last_message_file=self.last)
        self.assertNotIn("--provider", default)
        self.assertNotIn("-m", default)
        self.assertEqual(default[default.index("--reasoning") + 1], "xhigh")
        self.assertEqual(default[-2:], ["-s", "pstack:poteto-agent"])
        self.assertNotIn("--reasoning", r.build_command(r.Spec("session"), self.brief, skills=[],
                                                        last_message_file=self.last))

    def test_codex_sandbox_and_effort(self):
        cmd = r.build_command(r.parse_spec("codex@max"), self.brief, skills=[], last_message_file=self.last)
        self.assertEqual(cmd[cmd.index("--sandbox") + 1], "workspace-write")
        self.assertIn("model_reasoning_effort=xhigh", cmd)
        self.assertEqual(cmd[-1], "-")

    def test_claude_runs_in_auto_mode(self):
        cmd = r.build_command(r.parse_spec("claude:opus"), self.brief, skills=[], last_message_file=self.last)
        self.assertEqual(cmd[cmd.index("--permission-mode") + 1], "auto")
        self.assertEqual(cmd[cmd.index("--model") + 1], "opus")

    def test_claude_json_output_and_effort(self):
        cmd = r.build_command(r.parse_spec("claude@xhigh"), self.brief, skills=[],
                              last_message_file=self.last)
        self.assertEqual(cmd[cmd.index("--output-format") + 1], "json")
        self.assertEqual(cmd[cmd.index("--effort") + 1], "xhigh")
        plain = r.build_command(r.parse_spec("claude"), self.brief, skills=[],
                                last_message_file=self.last)
        self.assertNotIn("--effort", plain)

    def test_claude_session_id(self):
        session_id = "00000000-0000-4000-8000-000000000001"
        cmd = r.build_command(r.parse_spec("claude"), self.brief, skills=[],
                              last_message_file=self.last, session_id=session_id)
        self.assertEqual(cmd[cmd.index("--session-id") + 1], session_id)
        self.assertNotIn("--resume", cmd)


class ChildEnv(unittest.TestCase):
    def test_scrubs_parent_session_and_pins_cwd(self):
        import os
        from unittest import mock
        parent = {"HERMES_HOME": "/h", "HERMES_SESSION_KEY": "k", "_HERMES_GATEWAY": "1",
                  "HERMES_GATEWAY_SESSION": "1", "HERMES_UI_SESSION_ID": "u", "PATH": "/bin"}
        with mock.patch.dict(os.environ, parent, clear=True):
            env = r.child_env(Path("/repo"))
        self.assertEqual(env["HERMES_HOME"], "/h")
        self.assertEqual(env["TERMINAL_CWD"], "/repo")
        for k in ("HERMES_SESSION_KEY", "_HERMES_GATEWAY", "HERMES_GATEWAY_SESSION", "HERMES_UI_SESSION_ID"):
            self.assertNotIn(k, env)

    def test_drops_every_variable_git_calls_repo_local(self):
        names = subprocess.run(["git", "rev-parse", "--local-env-vars"], capture_output=True, text=True,
                               check=True).stdout.split()
        self.assertIn("GIT_DIR", names)
        with mock.patch.dict(os.environ, {name: "/elsewhere" for name in names}):
            env = r.child_env(Path("/repo"))
        self.assertEqual([name for name in names if name in env], [])


class DefaultExecutor(unittest.TestCase):
    def test_timeout_keeps_stderr(self):
        cmd = [sys.executable, "-c", "import sys, time; "
               "print('session id: abc', file=sys.stderr, flush=True); time.sleep(5)"]
        with tempfile.TemporaryDirectory() as tmp:
            code, stdout, stderr = r._default_executor(cmd, "", Path(tmp), 1)
        self.assertIsNone(code)
        self.assertEqual(stdout, "")
        self.assertEqual(stderr, "session id: abc\ntimeout after 1s")

    def test_timeout_does_not_wait_for_a_child_that_holds_the_pipes(self):
        cmd = [sys.executable, "-c", "import subprocess, sys, time; "
               "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(6)']); time.sleep(30)"]
        started = time.monotonic()
        with tempfile.TemporaryDirectory() as tmp:
            code, _, stderr = r._default_executor(cmd, "", Path(tmp), 1)
        self.assertIsNone(code)
        self.assertTrue(stderr.endswith("timeout after 1s"), stderr)
        self.assertLess(time.monotonic() - started, 4)

    def setUp(self):
        patcher = mock.patch.object(r, "_stop_asked", 0.0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def stop_soon(self, cmd, settle=0.0):
        done = []
        with tempfile.TemporaryDirectory() as tmp:
            thread = threading.Thread(target=lambda: done.append(r._default_executor(cmd, "", Path(tmp), 60)))
            started = time.monotonic()
            thread.start()
            while not r._running and time.monotonic() - started < 5:
                time.sleep(0.01)
            time.sleep(settle)
            stopped = time.monotonic()
            r.stop_subprocess_runners()
            thread.join(15)
        return done[0], time.monotonic() - stopped

    def test_stop_terminates_a_running_runner(self):
        (code, _, _), took = self.stop_soon([sys.executable, "-c", "import time; time.sleep(30)"])
        self.assertEqual(code, -signal.SIGTERM)
        self.assertLess(took, 3)

    def test_stop_does_not_wait_for_a_child_that_holds_the_pipes(self):
        (code, _, stderr), took = self.stop_soon([sys.executable, "-c", "import subprocess, sys, time; "
                                                  "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(6)']); "
                                                  "time.sleep(30)"], settle=0.5)
        self.assertEqual(code, -signal.SIGTERM)
        self.assertTrue(stderr.endswith("stopped"), stderr)
        self.assertLess(took, 3)

    def test_a_runner_launched_after_a_stop_never_runs(self):
        r.stop_subprocess_runners()
        with tempfile.TemporaryDirectory() as tmp:
            code, _, stderr = r._default_executor([sys.executable, "-c", "open('ran', 'w')"], "", Path(tmp), 60)
            self.assertFalse((Path(tmp) / "ran").exists())
        self.assertIsNone(code)
        self.assertEqual(stderr, "stopped before the runner started")

    def test_a_stop_during_launch_terminates_the_new_runner(self):
        launch = subprocess.Popen

        def launch_then_stop(*args, **kwargs):
            proc = launch(*args, **kwargs)
            r.stop_subprocess_runners()
            return proc

        started = time.monotonic()
        with mock.patch.object(r.subprocess, "Popen", launch_then_stop), tempfile.TemporaryDirectory() as tmp:
            code, _, _ = r._default_executor([sys.executable, "-c", "import time; time.sleep(30)"], "", Path(tmp), 60)
        self.assertEqual(code, -signal.SIGTERM)
        self.assertLess(time.monotonic() - started, 3)

    @mock.patch.object(r, "STOP_GRACE_SECONDS", 0.5)
    def test_stop_kills_a_runner_that_ignores_sigterm(self):
        (code, _, stderr), took = self.stop_soon([sys.executable, "-c", "import signal, time; "
                                                  "signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(30)"],
                                                 settle=1.0)
        self.assertEqual(code, -signal.SIGKILL)
        self.assertTrue(stderr.endswith("stopped"), stderr)
        self.assertLess(took, 3)



class RunPlanTests(unittest.TestCase):
    def test_fan_out_writes_outputs_and_summary(self):
        calls = []

        def fake(cmd, stdin, cwd, timeout):
            calls.append((cmd, stdin))
            if cmd[0] == "codex":
                Path(cmd[cmd.index("-o") + 1]).write_text("codex says hi\n")
                return 0, "noise", ""
            return 0, "hermes says hi\n", "\nsession_id: 20261014_000000_abcdef\n"

        with tempfile.TemporaryDirectory() as tmp:
            plan = r.RunPlan(role="interrogate reviewers", specs=[r.Spec("inherit"), r.parse_spec("codex")],
                             brief="review this", out_dir=Path(tmp) / "run", read_only=True, cwd=Path(tmp))
            results = r.run_plan(plan, fake)
            self.assertTrue(all(x.ok for x in results))
            a, b = results
            self.assertEqual(a.session_id, "20261014_000000_abcdef")
            self.assertEqual(Path(a.output).read_text().strip(), "hermes says hi")
            self.assertEqual(Path(b.output).read_text().strip(), "codex says hi")
            brief_a = (plan.out_dir / f"{a.label}.brief.md").read_text()
            self.assertTrue(brief_a.startswith("READ-ONLY TASK."))
            codex_stdin = [s for c, s in calls if c[0] == "codex"][0]
            self.assertIn("SKILL.md", codex_stdin)  # foreign runners get skill file paths
            summary = json.loads((plan.out_dir / "summary.json").read_text())
            self.assertEqual([x["ok"] for x in summary["results"]], [True, True])

    def test_a_claude_runner_reads_the_preamble_and_worker_line_before_anything_else(self):
        sent = []

        def fake(cmd, stdin, cwd, timeout):
            sent.append(stdin)
            return 0, json.dumps({"result": "done"}), ""

        worker = "Read /plugin/skills/poteto-mode/worker.md before anything else."
        with tempfile.TemporaryDirectory() as tmp:
            plan = r.RunPlan(role="bug-fix", specs=[r.parse_spec("claude")], brief="fix it", out_dir=Path(tmp) / "o",
                             read_only=True, cwd=Path(tmp), worker_line=worker)
            [result] = r.run_plan(plan, fake)
            self.assertTrue(result.ok, result)
        first, second, skills, rest = sent[0].split("\n\n", 3)
        self.assertEqual([first, second, rest], [r.DELEGATE_PREAMBLE, worker, f"{r.READ_ONLY_NOTE}\n\nfix it"])
        self.assertTrue(skills.startswith("pstack skills referenced as `pstack:<name>`"), sent[0])

    def test_failure_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan = r.RunPlan(role="bug-fix", specs=[r.Spec("inherit")], brief="x", out_dir=Path(tmp) / "o",
                             cwd=Path(tmp))
            res = r.run_plan(plan, lambda *a: (1, "", "boom\nprovider exploded"))[0]
            self.assertFalse(res.ok)
            self.assertEqual(res.error, "provider exploded")

    def test_failure_reason_is_not_the_session_id_line(self):
        for code, stdout in ((1, ""), (0, "")):
            with self.subTest(code=code), tempfile.TemporaryDirectory() as tmp:
                plan = r.RunPlan(role="bug-fix", specs=[r.Spec("inherit")], brief="x", out_dir=Path(tmp) / "o",
                                 cwd=Path(tmp))
                stderr = "HTTP 404: model not found\n\nsession_id: 20261031_000000_abcdef\n"
                res = r.run_plan(plan, lambda *a: (code, stdout, stderr))[0]
                self.assertFalse(res.ok)
                self.assertEqual(res.error, "HTTP 404: model not found")
                self.assertEqual(res.session_id, "20261031_000000_abcdef")

    def test_failure_reason_printed_on_stdout(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan = r.RunPlan(role="bug-fix", specs=[r.Spec("inherit")], brief="x", out_dir=Path(tmp) / "o",
                             cwd=Path(tmp))
            stdout = "\nModel 'no-such-model' isn't available on xAI Grok OAuth.\nPick another model.\n"
            res = r.run_plan(plan, lambda *a: (1, stdout, "session_id: 20261031_000000_abcdef\n"))[0]
            self.assertFalse(res.ok)
            self.assertEqual(res.error, "Model 'no-such-model' isn't available on xAI Grok OAuth.")

    def run_claude(self, reply: object, *, read_only=False, code=0, stderr=""):
        with tempfile.TemporaryDirectory() as tmp:
            plan = r.RunPlan(role="bug-fix", specs=[r.parse_spec("claude")], brief="x", out_dir=Path(tmp) / "o",
                             cwd=Path(tmp), read_only=read_only)
            stdout = reply if isinstance(reply, str) else json.dumps(reply)
            res = r.run_plan(plan, lambda *a: (code, stdout, stderr))[0]
            return res, Path(res.output).read_text()

    def test_claude_reply_and_session(self):
        res, text = self.run_claude({"type": "result", "subtype": "success", "is_error": False,
                                     "result": "The final line was OK.\n", "session_id": "f8fb6c65",
                                     "permission_denials": []})
        self.assertTrue(res.ok)
        self.assertEqual(res.session_id, "f8fb6c65")
        self.assertEqual(text.strip(), "The final line was OK.")

    def test_claude_permission_denial_fails_the_run(self):
        res, text = self.run_claude({"type": "result", "subtype": "success", "is_error": False,
                                     "result": "I couldn't run it. The Bash tool refused the command.",
                                     "session_id": "cdc76321", "permission_denials": [
                                         {"tool_name": "Bash", "tool_input": {"command": "python3 -m unittest"}}]})
        self.assertFalse(res.ok)
        self.assertIn("Bash", res.error)
        self.assertIn("python3 -m unittest", res.error)
        self.assertEqual(res.session_id, "cdc76321")
        self.assertIn("couldn't run it", text)

    def test_claude_error_result_fails_the_run(self):
        res, _ = self.run_claude({"type": "result", "subtype": "error_max_turns", "is_error": True,
                                  "result": "", "session_id": "s1"})
        self.assertFalse(res.ok)
        self.assertIn("error_max_turns", res.error)

    def test_claude_reply_accepts_result_object(self):
        res, text = self.run_claude({"result": "done", "session_id": "s2", "permission_denials": None})
        self.assertTrue(res.ok)
        self.assertEqual(text, "done")

    def test_claude_requires_json_result(self):
        for stdout in ("plain text reply\n", "", "[]", "null", "42", '"text"',
                       '[{"type": "assistant", "result": "not a result"}]'):
            with self.subTest(stdout=stdout):
                res, text = self.run_claude(stdout)
                self.assertFalse(res.ok)
                self.assertEqual(res.error, "claude printed no JSON result")
                self.assertEqual(text, "")

    def test_claude_verbose_array_uses_last_result(self):
        res, text = self.run_claude([
            {"type": "result", "result": "earlier", "session_id": "old"},
            None,
            {"type": "result", "result": "done", "session_id": "s2", "permission_denials": []},
            {"type": "assistant", "result": "ignore this"},
        ])
        self.assertTrue(res.ok)
        self.assertEqual(text, "done")
        self.assertEqual(res.session_id, "s2")

    def test_claude_verbose_array_denial_fails_writable_run(self):
        res, text = self.run_claude([
            {"type": "assistant", "message": "working"},
            {"type": "result", "result": "could not test", "permission_denials": [
                {"tool_name": "Bash", "tool_input": {"command": "python3 -m unittest"}}]},
        ])
        self.assertFalse(res.ok)
        self.assertEqual(res.error, "permission denied: Bash python3 -m unittest")
        self.assertEqual(text, "could not test")

    def test_claude_read_only_denial_is_ok(self):
        res, text = self.run_claude({"type": "result", "result": "review complete", "permission_denials": [
            {"tool_name": "Write", "tool_input": {"file_path": "app.py", "content": "replacement"}}]},
            read_only=True)
        self.assertTrue(res.ok)
        self.assertEqual(res.error, "")
        self.assertEqual(text, "review complete")

    def test_claude_write_denial_names_path(self):
        res, _ = self.run_claude({"type": "result", "result": "could not write", "permission_denials": [
            {"tool_name": "Write", "tool_input": {"content": "file contents " * 100, "file_path": "app.py"}}]})
        self.assertFalse(res.ok)
        self.assertEqual(res.error, "permission denied: Write app.py")

    def test_claude_denial_falls_back_to_short_json_input(self):
        tool_input = {"query": "x" * 100}
        res, _ = self.run_claude({"result": "blocked", "permission_denials": [
            {"tool_name": "Search", "tool_input": tool_input}]})
        self.assertFalse(res.ok)
        self.assertEqual(res.error, f"permission denied: Search {json.dumps(tool_input)[:80]}")

    def test_claude_error_is_capped(self):
        res, _ = self.run_claude({"result": "blocked", "permission_denials": [
            {"tool_name": "Bash", "tool_input": {"command": "x" * 400}}]})
        self.assertFalse(res.ok)
        self.assertEqual(len(res.error), 300)

    def test_claude_nonzero_exit_uses_stderr_over_reply_error(self):
        res, _ = self.run_claude({"is_error": True, "subtype": "error_max_turns", "result": "partial"},
                                 code=1, stderr="diagnostic\nrunner failed\n")
        self.assertFalse(res.ok)
        self.assertEqual(res.error, "runner failed")

    def test_claude_nonzero_exit_without_stderr(self):
        res, _ = self.run_claude({"is_error": True, "subtype": "error_max_turns", "result": "partial"}, code=1)
        self.assertFalse(res.ok)
        self.assertEqual(res.error, "claude error: error_max_turns")

    def test_claude_timeout_keeps_assigned_session_id(self):
        commands = []

        def fake(cmd, stdin, cwd, timeout):
            commands.append(cmd)
            return None, "", f"timeout after {timeout}s"

        with tempfile.TemporaryDirectory() as tmp:
            plan = r.RunPlan(role="bug-fix", specs=specs("claude", "claude"), brief="x",
                             out_dir=Path(tmp) / "o", cwd=Path(tmp), timeout=1)
            results = r.run_plan(plan, fake)
            session_ids = {cmd[cmd.index("--session-id") + 1] for cmd in commands}
            self.assertEqual(len(session_ids), 2)
            self.assertTrue(all(UUID(session_id).version == 4 for session_id in session_ids))
            self.assertEqual({res.session_id for res in results}, session_ids)
            for res in results:
                self.assertFalse(res.ok)
                self.assertEqual(res.error, "timeout after 1s")
                self.assertEqual(Path(res.output).read_text(), "")
                self.assertIn(f"--session-id {res.session_id}", Path(res.log).read_text())
            summary = json.loads((plan.out_dir / "summary.json").read_text())
            self.assertEqual({res["session_id"] for res in summary["results"]}, session_ids)

    def test_codex_session_id_from_stderr(self):
        def fake(cmd, stdin, cwd, timeout):
            Path(cmd[cmd.index("-o") + 1]).write_text("OK\n")
            return 0, "", "OpenAI Codex v0.164.0\n--------\nsession id: 01a173bc-b092-7711\n--------\n"

        with tempfile.TemporaryDirectory() as tmp:
            plan = r.RunPlan(role="bug-fix", specs=[r.parse_spec("codex")], brief="x", out_dir=Path(tmp) / "o",
                             cwd=Path(tmp))
            res = r.run_plan(plan, fake)[0]
            self.assertTrue(res.ok)
            self.assertEqual(res.session_id, "01a173bc-b092-7711")
            self.assertEqual(Path(res.output).read_text().strip(), "OK")

    def test_codex_model_text_is_not_session_metadata(self):
        text = "model reply\nsession id: x\nsession_id: y\n"
        for use_file in (True, False):
            with self.subTest(use_file=use_file), tempfile.TemporaryDirectory() as tmp:
                def fake(cmd, stdin, cwd, timeout):
                    if use_file:
                        Path(cmd[cmd.index("-o") + 1]).write_text(text)
                    return 0, "stdout noise" if use_file else text, ""

                plan = r.RunPlan(role="bug-fix", specs=specs("codex"), brief="x",
                                 out_dir=Path(tmp) / "o", cwd=Path(tmp))
                res = r.run_plan(plan, fake)[0]
                self.assertTrue(res.ok)
                self.assertEqual(res.session_id, "")
                self.assertEqual(Path(res.output).read_text(), text)

    def test_codex_timeout_keeps_session_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            plan = r.RunPlan(role="bug-fix", specs=specs("codex"), brief="x",
                             out_dir=Path(tmp) / "o", cwd=Path(tmp))
            res = r.run_plan(plan, lambda *a: (None, "", "session id: abc\ntimeout after 1s"))[0]
            self.assertFalse(res.ok)
            self.assertEqual(res.session_id, "abc")
            self.assertEqual(res.error, "timeout after 1s")

    def test_hermes_session_metadata(self):
        for stdout, stderr, session_id, text in (
            ("done\nsession_id: from-stdout\n", "session_id: from-stderr\n", "from-stdout", "done\n"),
            ("done", "session_id: from-stderr\n", "from-stderr", "done\n"),
            ("done\nsession id: model-text\n", "session id: ignored\n", "", "done\nsession id: model-text\n"),
        ):
            with self.subTest(stdout=stdout), tempfile.TemporaryDirectory() as tmp:
                plan = r.RunPlan(role="bug-fix", specs=specs("inherit"), brief="x",
                                 out_dir=Path(tmp) / "o", cwd=Path(tmp))
                res = r.run_plan(plan, lambda *a: (0, stdout, stderr))[0]
                self.assertTrue(res.ok)
                self.assertEqual(res.session_id, session_id)
                self.assertEqual(Path(res.output).read_text(), text)

    def test_logs_keep_raw_stdout_after_stderr(self):
        for spec in specs("inherit", "hermes:copilot/gpt-5.5", "codex", "claude"):
            with self.subTest(spec=spec), tempfile.TemporaryDirectory() as tmp:
                stdout = json.dumps({"result": "done"}) if spec.kind == "claude" else "raw stdout\n"
                stderr = "raw stderr\n"
                plan = r.RunPlan(role="bug-fix", specs=[spec], brief="x", out_dir=Path(tmp) / "o", cwd=Path(tmp))
                res = r.run_plan(plan, lambda *a: (0, stdout, stderr))[0]
                self.assertTrue(res.ok)
                self.assertTrue(Path(res.log).read_text().endswith(f"{stderr}\n--- stdout\n{stdout}"))

    def test_worktree_per_runner(self):
        with tempfile.TemporaryDirectory() as tmp:
            git = Git(Path(tmp))
            repo = new_repo(git, Path(tmp) / "repo")
            seen = []
            plan = r.RunPlan(role="arena runners", specs=[r.Spec("inherit"), r.Spec("inherit")], brief="b",
                             out_dir=Path(tmp) / "out" / "run1", worktree=True, cwd=repo)
            results = r.run_plan(plan, lambda cmd, stdin, cwd, t: (seen.append(cwd), (0, "ok", ""))[1])
            self.assertEqual(len({str(c) for c in seen}), 2)
            for res in results:
                self.assertTrue((Path(res.cwd) / "f.txt").exists())
            branches = git(repo, "branch", "--list", "pstack/*").stdout
            self.assertIn("pstack/run1-a-inherit", branches)
            self.assertIn("pstack/run1-b-inherit", branches)

    def test_worktrees_land_in_the_cwd_repo_when_git_dir_names_another(self):
        with tempfile.TemporaryDirectory() as tmp:
            git = Git(Path(tmp))
            repo, other = new_repo(git, Path(tmp) / "repo"), new_repo(git, Path(tmp) / "other")

            def state(where: Path) -> list[str]:
                return [git(where, *args).stdout for args in (("config", "--local", "--list"), ("branch", "--list"),
                                                              ("worktree", "list", "--porcelain"),
                                                              ("log", "--all", "--format=%H %s"))]

            before = state(other)
            plan = r.RunPlan(role="arena runners", specs=[r.Spec("inherit"), r.Spec("inherit")], brief="b",
                             out_dir=Path(tmp) / "out" / "run3", worktree=True, cwd=repo)
            with mock.patch.dict(os.environ, {"GIT_DIR": str(other / ".git")}):
                results = r.run_plan(plan, lambda *a: (0, "ok", ""))
            self.assertEqual([res.error for res in results], ["", ""])
            self.assertEqual(git(repo, "branch", "--list", "pstack/*", "--format=%(refname:short)").stdout.split(),
                             ["pstack/run3-a-inherit", "pstack/run3-b-inherit"])
            listed = git(repo, "worktree", "list", "--porcelain").stdout
            for res in results:
                self.assertIn(f"worktree {os.path.realpath(res.cwd)}\n", listed)
            self.assertEqual(state(other), before)

    def test_a_runner_works_in_its_worktree_when_git_dir_names_another_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            git = Git(Path(tmp))
            repo, other = new_repo(git, Path(tmp) / "repo"), new_repo(git, Path(tmp) / "other")
            bin_dir = Path(tmp) / "bin"
            bin_dir.mkdir()
            (bin_dir / "hermes").write_text("#!/bin/sh\nexec git branch --show-current\n")
            (bin_dir / "hermes").chmod(0o755)
            plan = r.RunPlan(role="bug-fix", specs=specs("inherit"), brief="b", out_dir=Path(tmp) / "out" / "run4",
                             worktree=True, cwd=repo)
            inherited = {"GIT_DIR": str(other / ".git"), "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}
            with mock.patch.dict(os.environ, inherited):
                [res] = r.run_plan(plan)
            self.assertTrue(res.ok, res.error)
            self.assertEqual(Path(res.output).read_text().strip(), "pstack/run4-a-inherit")


ONE_SHOT = "20261111_000000_abcdef"


class SessionSpecs(unittest.TestCase):
    def plan(self, tmp: str, *texts: str, **kwargs) -> r.RunPlan:
        return r.RunPlan(role="bug-fix", specs=specs(*texts), brief="fix it", out_dir=Path(tmp) / "run",
                         cwd=Path(tmp), **kwargs)

    def test_a_session_spec_runs_as_a_one_shot_runner_on_its_route_and_says_so(self):
        commands = {}

        def fake(cmd, stdin, cwd, timeout):
            commands[Path(cmd[cmd.index("--query-file") + 1]).name] = cmd
            return 0, "fixed\n", f"session_id: {ONE_SHOT}\n"

        with tempfile.TemporaryDirectory() as tmp:
            plan = self.plan(tmp, "session:xai-oauth/grok-4.7@xhigh", "session", "inherit",
                             skills=["pstack:poteto-agent"], read_only=True)
            a, b, c = r.run_plan(plan, fake)
            self.assertEqual([x.label for x in (a, b, c)], ["a-session-xai-oauth-grok-4.7", "b-session", "c-inherit"])
            self.assertEqual([x.ok for x in (a, b, c)], [True, True, True])
            self.assertEqual((a.session_id, Path(a.output).read_text()), (ONE_SHOT, "fixed\n"))
            routed = commands["a-session-xai-oauth-grok-4.7.brief.md"]
            self.assertEqual(routed[:4], ["hermes", "chat", "--oneshot", "-Q"])
            self.assertEqual(routed[routed.index("--provider") + 1:routed.index("--provider") + 4],
                             ["xai-oauth", "-m", "grok-4.7"])
            self.assertEqual(routed[routed.index("--reasoning") + 1], "xhigh")
            self.assertEqual(routed[-2:], ["-s", "pstack:poteto-agent"])
            self.assertNotIn("--provider", commands["b-session.brief.md"])
            self.assertTrue((plan.out_dir / "b-session.brief.md").read_text().startswith("READ-ONLY TASK."))
            self.assertEqual([x.note for x in (a, b, c)],
                             ["ran one-shot: the workstreams plugin is not enabled"] * 2 + [""])
            rows = json.loads((plan.out_dir / "summary.json").read_text())["results"]
            self.assertEqual([(x["session_id"], x["note"]) for x in rows],
                             [(ONE_SHOT, a.note), (ONE_SHOT, b.note), (ONE_SHOT, "")])
            self.assertEqual(sorted(path.name for path in plan.out_dir.glob("*session.json")), [])

    def test_the_note_says_why_when_the_workstreams_plugin_is_enabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            [res] = r.run_plan(self.plan(tmp, "session", workstreams=True), lambda *a: (0, "fixed\n", ""))
            self.assertTrue(res.ok)
            self.assertEqual(res.note, "ran one-shot: hermes pstack run starts no workstream "
                                       "(the agent of a chat starts one with work_start)")

    def test_a_failed_session_spec_fails_like_any_one_shot_runner(self):
        with tempfile.TemporaryDirectory() as tmp:
            [res] = r.run_plan(self.plan(tmp, "session:xai-oauth/no-such-model"),
                               lambda *a: (1, "unknown model no-such-model\n", f"session_id: {ONE_SHOT}\n"))
            self.assertEqual((res.ok, res.exit_code, res.error), (False, 1, "unknown model no-such-model"))
            self.assertEqual(res.note, "ran one-shot: the workstreams plugin is not enabled")

    def test_a_session_spec_works_in_its_worktree(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = new_repo(Git(Path(tmp)), Path(tmp) / "repo")
            seen = []
            plan = r.RunPlan(role="bug-fix", specs=specs("session"), brief="b", out_dir=Path(tmp) / "out" / "run2",
                             worktree=True, cwd=repo)
            [res] = r.run_plan(plan, lambda cmd, stdin, cwd, t: (seen.append(cwd), (0, "ok", ""))[1])
            self.assertEqual(seen, [plan.out_dir / "worktrees" / "a-session"])
            self.assertEqual(res.cwd, str(seen[0]))
            self.assertTrue((seen[0] / "f.txt").exists())

    def test_a_session_probe_is_the_one_shot_check_of_its_route(self):
        commands = []
        res = r.probe(r.parse_spec("session:xai-oauth/grok-4.7@low"),
                      lambda cmd, *a: (commands.append(cmd), (0, "PONG\n", ""))[1])
        self.assertTrue(res.ok, res.error)
        [cmd] = commands
        self.assertEqual(cmd[cmd.index("--provider") + 1:cmd.index("--provider") + 4], ["xai-oauth", "-m", "grok-4.7"])
        self.assertEqual(cmd[cmd.index("--reasoning") + 1], "low")
        wrong = r.probe(r.parse_spec("session"), lambda *a: (0, "PANG\n", ""))
        self.assertFalse(wrong.ok)
        self.assertIn("unexpected reply", wrong.error)


class RouteProbe(unittest.TestCase):
    def test_a_route_still_running_at_the_probe_limit_fails_with_what_the_stream_held_at_the_kill(self):
        # hermes_cli/stream_json.py writes init at start and tool_use when a tool starts. The tool_result, the result
        # event and the session_id line come only after the tool returns, and Hermes sets no wall-clock cap on a child.
        stream = "\n".join(json.dumps(event) for event in (
            {"type": "system", "subtype": "init", "model": "", "session_id": "", "timestamp": 1},
            {"type": "tool_use", "name": "delegate_task", "tool_call_id": "call-0", "timestamp": 2,
             "input": {"tasks": [{"goal": "Reply with exactly: PONG", "option": "grok"}]}}))
        child_still_running = [sys.executable, "-c", f"import time; print({stream!r}, flush=True); time.sleep(30)"]
        limits = []

        def executor(cmd, stdin, cwd, timeout):
            limits.append(timeout)
            return r._default_executor(child_still_running, stdin, cwd, 1)

        res = r.probe_route(r.parse_spec("hermes:xai-oauth/grok-4.7"), "grok", executor)
        self.assertEqual(limits, [300])
        self.assertEqual((res.ok, res.exit_code), (False, None))
        self.assertEqual(res.error, "delegate_task did not return: timeout after 1s")

    def test_an_inherit_line_counts_no_call_that_named_an_option(self):
        def call(n, task, status):
            result = {"results": [{"task_index": 0, "status": status, "summary": "PONG", "error": "HTTP 503",
                                   "route": {"backend": "model_map", "label": "grok"}}]}
            return [{"type": "tool_use", "name": "delegate_task", "tool_call_id": f"call-{n}",
                     "input": {"tasks": [task]}},
                    {"type": "tool_result", "name": "delegate_task", "tool_call_id": f"call-{n}",
                     "output": json.dumps(result)}]

        goal = {"goal": "Reply with exactly: PONG"}
        retried = call(0, goal, "failed") + call(1, {**goal, "option": "grok"}, "completed")
        stream = "\n".join(json.dumps(event) for event in retried)
        res = r.probe_route(r.parse_spec("inherit"), "grok", lambda *a: (0, stream, ""))
        self.assertEqual((res.ok, res.error), (False, "failed: HTTP 503"))
        stream = "\n".join(json.dumps(event) for event in call(1, {**goal, "option": "grok"}, "completed"))
        res = r.probe_route(r.parse_spec("inherit"), "grok", lambda *a: (0, stream, ""))
        self.assertEqual((res.ok, res.error), (False, "the task named option grok, and an inherit task names none"))


if __name__ == "__main__":
    unittest.main()
