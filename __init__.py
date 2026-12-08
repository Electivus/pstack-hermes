"""pstack for Hermes: poteto's engineering-rigor skills, ported from cursor/plugins.

register(ctx) wires five things:
  * the skills: every ``skills/<name>/SKILL.md`` as the read-only skill ``pstack:<name>``, or, in a profile where
    ``hermes pstack skills on`` made an editable copy (pstack_skills), no skill and a ``pstack.skills`` system-prompt
    section that says how to load and edit the copy
  * a short routing section in the system prompt (setting ``routing``)
  * the ``hermes pstack`` CLI (``hermes pstack -h`` lists its subcommands)
  * the ``/pstack`` slash command (role table and quick help)
  * Benny's automation blueprints (``/blueprint pstack:benny-triage``, ``pstack:benny-reproduce``)
"""

from __future__ import annotations

import argparse
import concurrent.futures
import contextlib
import json
import logging
import re
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterator

from . import pstack_runner as runner
from . import pstack_skills
from .pstack_skills import Mode

logger = logging.getLogger(__name__)

PLUGIN_DIR = Path(__file__).resolve().parent
SKILLS_DIR = PLUGIN_DIR / "skills"
# Upstream marks every skill but setup-pstack `disable-model-invocation`, so Cursor never offers
# them unprompted. The Hermes equivalent keeps them out of <available_skills> (they still load by
# name and as /pstack:<name>); the routing section and poteto-mode reach them explicitly.
INDEXED_SKILLS = ("poteto-mode", "setup-pstack")
UNLISTED_SENTINEL_TOOL = "pstack_unlisted_skill"

ROUTING = """\
pstack is installed: poteto's engineering-rigor skills (`pstack:<name>`, load with skill_view).
Load `pstack:poteto-mode` and follow it when a task meets any of these. It touches more than one file or changes a signature other files call. It involves a design or architecture choice. It is a bug whose cause is not yet known, or a performance issue. The user is stepping away and wants to trust the result later.
For a contained change to one file with an obvious test, a question, or a one-line edit, work directly and verify on the real artifact.
When the user's intent already names one, enter that skill directly: `pstack:how` (how a subsystem works), `pstack:why` (why it was built this way), `pstack:architect`, `pstack:interrogate` (multi-model review of a diff), `pstack:arena`, `pstack:swarm`, `pstack:tdd`, `pstack:blast-radius`, `pstack:teach`, `pstack:unslop`.
Per-role models come from `hermes pstack roles`; `pstack:setup-pstack` changes them.
User instructions (AGENTS.md, direct requests) take precedence over pstack."""

READ_ONLY_CONTRACT = ('load: skill_view("pstack:<name>")',
                      "edit: read-only (hermes pstack skills on makes an editable copy)", "slash: /pstack:<name>")
EDITABLE_CONTRACT = ('load: skill_view("pstack:<name>")', 'edit: skill_manage name "pstack/<name>"', "slash: /<name>")


def _plugin_version() -> str:
    try:
        text = (PLUGIN_DIR / "plugin.yaml").read_text(encoding="utf-8")
    except OSError:
        return ""
    match = re.search(r'^version:\s*"?([^"\s]+)"?\s*$', text, re.MULTILINE)
    return match.group(1) if match else ""


VERSION = _plugin_version()


def _frontmatter(skill_md: Path) -> dict[str, Any]:
    text = skill_md.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        return {}
    end = text.find("\n---\n", 4)
    if end == -1:
        return {}
    block = text[4:end]
    try:
        import yaml  # Hermes ships PyYAML
        data = yaml.safe_load(block)
        return data if isinstance(data, dict) else {}
    except Exception:
        out: dict[str, Any] = {}
        for line in block.splitlines():
            m = re.match(r"^([A-Za-z_-]+):\s*(.*)$", line)
            if m:
                out[m.group(1)] = m.group(2).strip().strip('"')
        return out


def _register_skills(ctx) -> int:
    index_all = str(ctx.get_config("index", "entry") or "entry") == "all"
    count = 0
    for child in sorted(SKILLS_DIR.iterdir()):
        skill_md = child / "SKILL.md"
        if not (child.is_dir() and skill_md.exists()):
            continue
        fm = _frontmatter(skill_md)
        if not (index_all or child.name in INDEXED_SKILLS):
            meta = dict(fm.get("metadata") or {})
            hermes_meta = dict(meta.get("hermes") or {})
            hermes_meta["requires_tools"] = [*hermes_meta.get("requires_tools", []), UNLISTED_SENTINEL_TOOL]
            meta["hermes"] = hermes_meta
            fm = {**fm, "metadata": meta}
        try:
            ctx.register_skill(child.name, skill_md, description=str(fm.get("description", "")), frontmatter=fm)
            count += 1
        except Exception as exc:  # one bad skill must not take the plugin down
            logger.warning("pstack: skipped skill %s: %s", child.name, exc)
    return count


# ── settings ────────────────────────────────────────────────────────────────────────────────

def _settings(ctx) -> dict[str, Any]:
    return {"models": ctx.get_config("models", {}) or {}, "budget": ctx.get_config("budget", "") or ""}


def _delegation() -> runner.Delegation:
    # No PluginContext call returns delegation.*. The plugin guide documents hermes_cli.config for plugins, and
    # delegate_task builds its option enum from load_config_readonly(). read_user_config_raw() is the read Hermes
    # sanctions for a write-back, which the printed hermes config set command is.
    from hermes_cli.config import load_config_readonly, read_user_config_raw
    return runner.parse_delegation(load_config_readonly().get("delegation"),
                                   read_user_config_raw().get("delegation"))


def _workstreams(ctx) -> bool:
    # ctx.has_plugin is the plugin guide's runtime probe for another plugin. Hermes gained it in 0.23.1, the
    # release the workstreams plugin needs, so a Hermes without it cannot have that plugin enabled.
    has_plugin = getattr(ctx, "has_plugin", None)
    return bool(has_plugin and has_plugin(runner.WORKSTREAMS))


def _dispatch_note(dispatches: list[runner.Dispatch]) -> str:
    vias = [d.via for d in dispatches]
    if len(set(vias)) == 1:
        return vias[0]
    return ", ".join(f"{vias.count(via)} {via}" for via in (runner.VIA_DELEGATE, runner.VIA_WORK, runner.VIA_RUN)
                     if via in vias)


def _delegation_line(delegation: runner.Delegation) -> str:
    count = f"{len(delegation.options)} option{'' if len(delegation.options) == 1 else 's'}"
    if delegation.inactive_reason:
        return f"# delegation.backend: {delegation.backend} ({runner.MODEL_MAP} has {count})"
    default = f"default {delegation.default}" if delegation.default else "no default"
    return f"# delegation.backend: {runner.MODEL_MAP} ({count}, {default})"


def _render_roles(settings: dict[str, Any], delegation: runner.Delegation, workstreams: bool) -> str:
    resolved = runner.resolve_roles(settings)
    overrides = settings.get("models") or {}
    budget = settings.get("budget") or ""
    lines = [f"# budget: {budget} ({runner.BUDGETS[budget]})" if budget in runner.BUDGETS
             else "# budget: default (session reasoning level)", _delegation_line(delegation)]
    for role, specs in resolved.items():
        note = []
        if role in runner.PANEL_ROLES:
            note.append(f"panel of {len(specs)}")
            if all(s.kind == "inherit" for s in specs):
                note.append("single-model")
        if any(s.kind != "inherit" for s in specs):
            note.append(_dispatch_note(runner.plan_dispatch(role, specs, delegation, workstreams=workstreams)))
        if not overrides.get(role):
            note.append("default")
        suffix = f"   ({', '.join(note)})" if note else ""
        lines.append(f"{role}: {', '.join(str(s) for s in specs)}{suffix}")
    if retired := runner.retired_saved(settings):
        lines.append(f"# these retired roles still have a saved value, which is ignored: {', '.join(retired)}. "
                     "Clear each one with hermes pstack unset '<role>'")
    if not workstreams and (sessions := runner.one_shot_sessions(resolved)):
        lines.append(f"# {runner.NO_WORKSTREAMS}, so these run one-shot through {runner.VIA_RUN}: "
                     + ", ".join(str(s) for s in sessions))
        lines.append(f"# optional, to run them as workstreams: {runner.workstreams_fix()}")
    if unserved := runner.unserved(resolved, delegation):
        why = delegation.inactive_reason or f"no {runner.MODEL_MAP} option"
        lines.append(f"# {why}, so these run through {runner.VIA_RUN}: " + ", ".join(str(s) for s in unserved))
        lines.append(f"# to dispatch them through {runner.VIA_DELEGATE}: {runner.dispatch_fix(delegation, unserved)}")
    return "\n".join(lines)


def _skill_store() -> pstack_skills.SkillStore:
    return pstack_skills.SkillStore(_profile_home().resolve(), SKILLS_DIR, VERSION)


def _poteto_mode_dir() -> Path:
    """The poteto-mode folder this profile loads, so a brief names the worker.md that ${HERMES_SKILL_DIR} names."""
    state = _skill_store().state()
    copy = state.live.path / "poteto-mode"
    return copy if state.serves_copy and (copy / "worker.md").is_file() else SKILLS_DIR / "poteto-mode"


def _stale_line(state: pstack_skills.State) -> str:
    return (f"# the plugin is at {state.plugin_version}, the copy last matched {state.base_version or 'unknown'}: "
            "hermes pstack skills sync brings the plugin's skill changes in")


def _skills_section(state: pstack_skills.State) -> str:
    load, edit, slash = EDITABLE_CONTRACT
    lines = [f"pstack skills are an editable copy in this profile at {state.live.path}.", load,
             f'{edit} (it rejects "pstack:<name>")', f"{slash} (not /pstack:<name>)",
             f"A ../../<path> link in a pstack skill points into the plugin: {SKILLS_DIR.parent}/<path>."]
    if state.stale:
        lines.append(f"The copy matches pstack {state.base_version or 'unknown'}; the plugin is at "
                     f"{state.plugin_version}. If a pstack skill looks out of date, tell the user that "
                     "`hermes pstack skills sync` brings the plugin's skill changes in.")
    return "\n".join(lines)


def _reload_gateway() -> dict[str, Any] | None:
    """Hermes runs register() once per process, so the long-lived gateway keeps its skills mode until this reload
    runs register() again there. reload_running_gateway() is a Hermes internal, not a plugin API, so any failure
    counts as no answer."""
    try:
        from hermes_cli.plugins_activation import reload_running_gateway
        answer = reload_running_gateway()
    except Exception:
        logger.debug("pstack: gateway reload failed", exc_info=True)
        return None
    return answer if isinstance(answer, dict) else None


def _gateway_lines(answer: dict[str, Any] | None, new_sessions: str, *, open_sessions: bool = True) -> list[str]:
    if answer is None:
        return ["# no running gateway answered; if one is running, hermes gateway restart applies this"]
    if not answer.get("reloaded"):
        return [f"# the running gateway did not reload plugins ({answer.get('error') or 'no reason given'}): "
                "hermes gateway restart applies this"]
    return [f"# the running gateway reloaded pstack: new sessions {new_sessions}",
            *(["# open sessions keep the skills they loaded at start"] if open_sessions else [])]


def _render_skills(ctx, store: pstack_skills.SkillStore, action: str, changed: bool,
                   reload_answer: dict[str, Any] | None = None) -> str:
    state = store.state()
    contract = [f"  {line}" for line in (EDITABLE_CONTRACT if state.serves_copy else READ_ONLY_CONTRACT)]
    if state.mode is Mode.CONFLICT:
        reason, fix = state.conflict
        return "\n".join([f"pstack skills: conflict, {reason}", *contract, f"# {fix}"])
    if state.mode is Mode.EDITABLE:
        drift = store.drift()
        lines = [f"pstack skills: editable copy at {state.live.path} ({state.live.skills} skills, "
                 f"from pstack {state.base_version or 'unknown'})", *contract]
        lines += [f"{label}: {', '.join(paths)}" for label, paths in
                  (("edited", drift.edited), ("added", drift.added), ("deleted", drift.deleted)) if paths]
        if drift:
            lines.append(f"# compare with the plugin tree the copy last matched: diff -ru {store.base} {store.live}")
        lines += [f'# name clash: {name} is also {path}; edit pstack\'s with skill_manage name "pstack/{name}"'
                  for name, path in store.collisions()]
        if str(ctx.get_config("index", "entry") or "entry") != "all":
            lines.append("# index: entry has no effect on the copy; every pstack skill is listed")
        if state.stale:
            lines.append(_stale_line(state))
        if action == "on":
            lines += _gateway_lines(reload_answer, "use the copy") if changed else ["# already on"]
        return "\n".join(lines)
    head = "pstack skills: plugin, read-only"
    if state.mode is Mode.PARKED:
        drift = store.drift()
        head += (f"; your copy is parked at {state.saved.path} ({len(drift.edited)} edited, "
                 f"{len(drift.added)} added, {len(drift.deleted)} deleted)")
    lines = [head, *contract]
    if action == "off" and changed:
        lines += ["# hermes pstack skills on brings it back", *_gateway_lines(reload_answer, "use the plugin skills")]
    elif action == "off":
        lines.append("# already off")
    elif state.mode is Mode.PARKED:
        lines.append("# hermes pstack skills on brings it back")
    return "\n".join(lines)


def _side(root: Path, rel: str, missing: str) -> str:
    where, kind = pstack_skills.entry_at(root, rel)
    if kind is None:
        return missing
    if kind == "file" and where == rel:
        return f"{root}/{rel}"
    what = {"dir": "a directory", "file": "a file", "symlink": "a symlink"}.get(kind, "a special file")
    at = "" if where == rel else f" at {where}"
    return f"{what}{at}, {'ls -lR' if kind == 'dir' else 'ls -l'} {root}/{where}"


def _kept_line(store: pstack_skills.SkillStore, path: str) -> str:
    copy, plugin = _side(store.live, path, "deleted"), _side(store.plugin_skills, path, "dropped")
    if (copy, plugin) == (f"{store.live}/{path}", f"{store.plugin_skills}/{path}"):
        return f"kept local: {path} (compare: diff {plugin} {copy})"
    return f"kept local: {path} (copy: {copy}; plugin: {plugin})"


def _render_sync(store: pstack_skills.SkillStore, synced: pstack_skills.Synced,
                 reload_answer: dict[str, Any] | None = None) -> str:
    if synced.up_to_date:
        return f"pstack skills: the copy already matches pstack {synced.new}"
    lines = [f"synced pstack {synced.old or 'unknown'} -> {synced.new}: {len(synced.updated)} updated, "
             f"{len(synced.merged)} merged, {len(synced.kept)} kept local"]
    lines += [_kept_line(store, path) for path in synced.kept]
    if synced.kept:
        lines.append("# sync reports a kept file again until it can apply the plugin's change; "
                     "hermes pstack skills sync --resolved <path> keeps the copy's version instead")
    lines += [f"resolved, the copy keeps its version: {path}" for path in synced.resolved]
    lines += [f"changed during sync, not applied: {path}" for path in synced.raced]
    if synced.raced:
        lines.append("# run hermes pstack skills sync again to bring them in")
    if synced.wrote:
        lines += _gateway_lines(reload_answer, "see this sync", open_sessions=False)
    return "\n".join(lines)


# ── CLI: hermes pstack ... ──────────────────────────────────────────────────────────────────

def _profile_home() -> Path:
    try:
        from hermes_constants import get_hermes_home
        return Path(get_hermes_home())
    except Exception:
        return Path.home() / ".hermes"


def _runs_root() -> Path:
    return _profile_home() / "pstack" / "runs"


def _setup_cli(subparser: argparse.ArgumentParser) -> None:
    subs = subparser.add_subparsers(dest="pstack_command")
    p = subs.add_parser("roles", help="Show each role's runners (defaults + your settings)")
    p.add_argument("--role", help="Print only this role, one line per runner with its spec and how it spawns")
    p.add_argument("--spec", action="append", default=[],
                   help="With --role, show how these specs spawn instead of the role's (repeatable)")
    p.add_argument("--json", action="store_true")
    p = subs.add_parser("set", help="Set a role's runner specs (overwrites that role)")
    p.add_argument("role")
    p.add_argument("specs", nargs="+", help="inherit | hermes:<provider>/<model>[@effort] | "
                   "session[:<provider>/<model>][@effort] | codex[:model][@effort] | claude[:model][@effort]")
    p = subs.add_parser("unset", help="Drop a role override (back to its default)")
    p.add_argument("role")
    p = subs.add_parser("budget", help="Default effort for specs without @effort")
    p.add_argument("level", choices=[*runner.BUDGETS, "default"])
    p = subs.add_parser("reset", help="Drop every role override and the budget")
    p = subs.add_parser("detect", help="List runners this machine can use")
    p.add_argument("--json", action="store_true")
    p = subs.add_parser("probe", help="One-turn PONG check per runner spec and its model_map route, "
                                      "or per runner of the active roles with --roles")
    p.add_argument("specs", nargs="*", help="Runner specs to check")
    p.add_argument("--roles", action="store_true",
                   help="Check every distinct runner the active roles use, once each, and name the roles that use it")
    p = subs.add_parser("run", help="Fan a brief out to every runner of a role")
    p.add_argument("--role", required=True)
    p.add_argument("--brief", required=True, help="File with the full brief (same brief for every runner)")
    p.add_argument("--out", help="Output dir (default: $HERMES_HOME/pstack/runs/<stamp>-<role>)")
    p.add_argument("--only", help="Comma-separated 1-based entries of the role to run (default: all)")
    p.add_argument("--spec", action="append", default=[], help="Run these specs instead of the role's (repeatable)")
    p.add_argument("--read-only", action="store_true")
    p.add_argument("--organic", action="store_true",
                   help="Send the brief as written, with no worker.md line and no poteto-agent preamble (Eval candidates)")
    p.add_argument("--worktree", action="store_true", help="Give each runner its own git worktree + branch")
    p.add_argument("--skill", action="append", default=[],
                   help=f"Preload a skill in Hermes runners (repeatable). Code roles always load {runner.DELEGATE_SKILL}")
    p.add_argument("--cwd", default=".", help="Repo / working directory for the runners")
    p.add_argument("--timeout", type=int, default=1800, help="Per-runner timeout in seconds")
    p.add_argument("--json", action="store_true")
    p = subs.add_parser("skills", help="Show the skills mode, make an editable copy of pstack's skills (on), "
                                       "bring plugin skill changes into it (sync), or park it (off)")
    p.add_argument("skills_action", nargs="?", default="status", choices=("status", "on", "off", "sync"))
    p.add_argument("--resolved", action="append", default=[], metavar="PATH",
                   help="With sync, keep the copy's version of a file that sync keeps local and stop reporting it "
                        "(repeatable)")


def _cli_handler(ctx):
    def handle(args: argparse.Namespace) -> int:
        cmd = getattr(args, "pstack_command", None)
        try:
            return _dispatch(ctx, cmd, args)
        except (runner.SpecError, pstack_skills.SkillsError) as exc:
            print(f"pstack: {exc}", file=sys.stderr)
            return 2
    return handle


def _dispatch(ctx, cmd: str | None, args: argparse.Namespace) -> int:
    settings = _settings(ctx)
    workstreams = _workstreams(ctx)
    if cmd == "roles":
        if args.role:
            role = runner.check_role(args.role)
            specs = (runner.check_role_specs(role, [runner.parse_spec(s) for s in args.spec])
                     or runner.resolve_roles(settings)[role])
            if args.json:
                print(json.dumps([str(s) for s in specs], indent=2))
            else:
                planned = runner.plan_dispatch(role, specs, _delegation(), workstreams=workstreams)
                print("\n".join(str(d) for d in planned))
        elif args.spec:
            raise runner.SpecError("--spec needs --role")
        elif not args.json:
            print(_render_roles(settings, _delegation(), workstreams))
        else:
            resolved = runner.resolve_roles(settings)
            delegation = _delegation()
            print(json.dumps({
                "budget": settings["budget"],
                "roles": {r: [str(s) for s in specs] for r, specs in resolved.items()},
                "dispatch": {r: [d.as_json()
                                 for d in runner.plan_dispatch(r, specs, delegation, workstreams=workstreams)]
                             for r, specs in resolved.items()},
            }, indent=2))
        return 0
    if cmd == "set":
        role = runner.check_role(args.role)
        parsed = [runner.parse_spec(s) for raw in args.specs for s in raw.split(",") if s.strip()]
        specs = [str(s) for s in runner.check_role_specs(role, parsed)]
        models = dict(settings["models"])
        models[role] = specs
        ctx.set_config("models", models)
        print(f"{role}: {', '.join(specs)}")
        return 0
    # Hermes deep-merges plugin settings, so a dropped key stays on disk.
    if cmd == "unset":
        if args.role in runner.RETIRED_ROLES:
            saved = args.role in runner.retired_saved(settings)
            if saved:
                ctx.set_config("models", {args.role: []})
            print(f"{args.role}: retired, " + ("saved value cleared" if saved else "nothing saved"))
            return 0
        role = runner.check_role(args.role)
        ctx.set_config("models", {role: []})
        print(f"{role}: back to default ({', '.join(runner.DEFAULT_ROLES[role])})")
        return 0
    if cmd == "budget":
        ctx.set_config("budget", "" if args.level == "default" else args.level)
        print(f"budget: {args.level}")
        return 0
    if cmd == "reset":
        ctx.set_config("models", {role: [] for role in settings["models"]})
        ctx.set_config("budget", "")
        print("pstack roles reset to defaults")
        return 0
    if cmd == "detect":
        found = {**runner.detect(), runner.WORKSTREAMS: workstreams}
        if args.json:
            print(json.dumps(found, indent=2))
        else:
            print(f"session model: {found['session_model'] or '(unknown)'}  -> spec: inherit")
            for p in found["hermes_providers"]:
                print(f"hermes provider with credentials: {p}  -> spec: hermes:{p}/<model>")
            print(f"{runner.WORKSTREAMS} plugin (optional): {'enabled' if workstreams else 'not enabled'}  "
                  f"-> spec: session[:<provider>/<model>]{'' if workstreams else ' runs one-shot'}")
            for name, present in found["clis"].items():
                print(f"{name} CLI: {'found' if present else 'not found'}" + (f"  -> spec: {name}[:<model>]" if present else ""))
            print("Probe a spec before saving it: hermes pstack probe <spec>")
        return 0
    if cmd == "probe":
        if bool(args.specs) == args.roles:
            raise runner.SpecError("probe takes runner specs or --roles: "
                                   "hermes pstack probe <spec>... or hermes pstack probe --roles")
        delegation = _delegation()
        if args.roles:
            targets = runner.runners_to_probe(runner.resolve_roles(settings), inherit=bool(delegation.inherit_route))
            if not targets:
                print("nothing to probe: every role is inherit, which runs on the session model")
                return 0
            pairs = list(targets.items())
        else:
            pairs = [(runner.parse_spec(raw), []) for raw in args.specs]
        lines = [(path, check, roles) for spec, roles in pairs
                 for path, check in _probe_paths(spec, delegation, workstreams)]
        with _stop_on_signals(), concurrent.futures.ThreadPoolExecutor(max_workers=len(lines)) as pool:
            results = list(pool.map(lambda line: line[1](), lines))
        for (path, _, roles), res in zip(lines, results):
            print(f"{'ok  ' if res.ok else 'FAIL'} {path}  {res.seconds}s" + ("" if res.ok else f"  {res.error}")
                  + (f"  roles: {'; '.join(roles)}" if roles else ""))
        if delegation.inherit_fallback and any(spec.kind == "inherit" for spec, _ in pairs):
            print("# the inherit delegate_task line shows that the delegation route answers, not which model answered. "
                  "delegation.fallback_providers is set, so a fallback model can answer in place of the pin")
        sessions = any(spec.kind == "session" for spec, _ in pairs)
        if sessions and workstreams:
            print(f"# the {runner.WORKSTREAMS} plugin is enabled, so a chat starts session runners with "
                  f"{runner.VIA_WORK}. This probe ran them one-shot and started no workstream")
        elif sessions:
            print(f"# {runner.NO_WORKSTREAMS}, so session runners run one-shot through {runner.VIA_RUN}, "
                  "as this probe ran them")
        return 1 if any(not res.ok for res in results) else 0
    if cmd == "run":
        role = runner.check_role(args.role)
        specs = (runner.check_role_specs(role, [runner.parse_spec(s) for s in args.spec])
                 or runner.resolve_roles(settings)[role])
        if args.only is not None:
            entries = {str(n): spec for n, spec in enumerate(specs, 1)}
            picks = [item.strip() for item in args.only.split(",")]
            bad = [item for item in picks if item not in entries]
            if bad:
                whose = "the --spec list" if args.spec else f"role {role!r}"
                span = "1" if len(specs) == 1 else f"1 to {len(specs)}"
                raise runner.SpecError(f"{whose} has no entry {bad[0]!r}; --only takes {span}")
            specs = [entries[item] for item in picks]
        brief = Path(args.brief).expanduser().read_text(encoding="utf-8")
        slug = re.sub(r"[^a-z0-9]+", "-", role.lower()).strip("-")
        out = Path(args.out).expanduser() if args.out else _runs_root() / f"{time.strftime('%Y%m%d-%H%M%S')}-{slug}"
        plan = runner.RunPlan(role=role, specs=specs, brief=brief, out_dir=out, read_only=args.read_only,
                              worktree=args.worktree, skills=args.skill, cwd=Path(args.cwd).expanduser().resolve(),
                              timeout=args.timeout, workstreams=workstreams, organic=args.organic,
                              worker_line="" if args.organic else runner.worker_line(_poteto_mode_dir()))
        with _stop_on_signals():
            results = runner.run_plan(plan)
        if args.json:
            print((out / "summary.json").read_text(encoding="utf-8"))
        else:
            print(f"pstack run: role={role} out={out}")
            for r in results:
                print(_result_line(r, cwd=args.worktree))
            for r in results:
                if r.note:
                    print(f"# {r.label} {r.note}")
        return 0 if all(r.ok for r in results) else 1
    if cmd == "skills":
        store = _skill_store()
        if args.resolved and args.skills_action != "sync":
            raise pstack_skills.SkillsError("--resolved goes with hermes pstack skills sync")
        if args.skills_action == "sync":
            synced = store.sync(resolved=args.resolved)
            print(_render_sync(store, synced, _reload_gateway() if synced.wrote else None))
            return 0
        changed = {"on": store.on, "off": store.off}.get(args.skills_action, lambda: False)()
        print(_render_skills(ctx, store, args.skills_action, changed, _reload_gateway() if changed else None))
        return 0
    print("usage: hermes pstack {roles,set,unset,budget,reset,detect,probe,run,skills} ...  (hermes pstack -h)")
    return 0


def _result_line(r: runner.RunResult, *, cwd: bool = False) -> str:
    extra = f" session={r.session_id}" if r.session_id else ""
    extra += f" cwd={r.cwd}" if cwd else ""
    return (f"{'ok  ' if r.ok else 'FAIL'} {r.label} [{r.spec}] {r.seconds}s"
            f" -> {r.output}{extra}" + ("" if r.ok else f"  ({r.error})"))


def _probe_paths(spec: runner.Spec, delegation: runner.Delegation,
                 workstreams: bool) -> list[tuple[str, Callable[[], runner.RunResult]]]:
    def as_process() -> runner.RunResult:
        return runner.probe(spec)

    if spec.kind == "session":
        return [(str(runner.Dispatch(spec, runner.VIA_RUN)), as_process)]
    if spec.kind == "inherit":
        route, label = delegation.inherit_route, delegation.inherit_label
        line = str(runner.Dispatch(spec, runner.VIA_DELEGATE, reason=route))
    else:
        route = label = runner.plan_dispatch("probe", [spec], delegation, workstreams=workstreams)[0].option
        line = str(runner.Dispatch(spec, runner.VIA_DELEGATE, label))
    if not route:
        return [(str(spec), as_process)]
    return [(str(runner.Dispatch(spec, runner.VIA_RUN)), as_process),
            (line, lambda: runner.probe_route(spec, label))]


@contextlib.contextmanager
def _stop_on_signals() -> Iterator[None]:
    previous = {}
    if threading.current_thread() is threading.main_thread():
        for name in ("SIGTERM", "SIGINT", "SIGHUP"):
            if hasattr(signal, name):
                sig = getattr(signal, name)
                previous[sig] = signal.signal(sig, lambda *_: runner.stop_subprocess_runners())
    try:
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, signal.SIG_DFL if handler is None else handler)


# ── /pstack slash command ───────────────────────────────────────────────────────────────────

def _slash(ctx, serves_copy_at_start: bool):
    def handle(raw_args: str) -> str:
        roles = _render_roles(_settings(ctx), _delegation(), _workstreams(ctx))
        if not serves_copy_at_start:
            return (
                "pstack skills load as `pstack:<name>`; start with `/pstack:poteto-mode <task>`.\n"
                "Configure roles with `/pstack:setup-pstack` or `hermes pstack set <role> <spec>...`.\n\n"
                f"```\n{roles}\n```")
        state = _skill_store().state()
        notes = [*EDITABLE_CONTRACT, *([_stale_line(state)] if state.serves_copy and state.stale else [])]
        return (
            "pstack skills are an editable copy (`hermes pstack skills`); start with `/poteto-mode <task>`.\n"
            "Configure roles with `/setup-pstack` or `hermes pstack set <role> <spec>...`.\n\n"
            "```\n" + "\n".join(notes) + f"\n\n{roles}\n```")
    return handle


def _register_blueprints(ctx) -> None:
    path = PLUGIN_DIR / "automations" / "benny" / "blueprints.json"
    try:
        blueprints = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("pstack: no automation blueprints (%s)", exc)
        return
    for bp in blueprints:
        bp = dict(bp)
        key = bp.pop("key")
        try:
            ctx.register_automation_blueprint(key, **bp)
        except Exception as exc:
            logger.warning("pstack: blueprint %s skipped: %s", key, exc)


def register(ctx) -> None:
    # Hermes falls back from pstack:<name> to the on-disk skills/pstack/<name> only while this plugin registers no
    # skill at all, so the copy and the plugin skills are never mixed.
    skills = _skill_store().state()
    if skills.mode is Mode.CONFLICT:
        logger.warning("pstack: skills %s; hermes pstack skills shows the fix", skills.conflict[0])
    if skills.serves_copy:
        ctx.register_system_prompt_section("pstack.skills", _skills_section(skills), max_chars=1200)
    else:
        logger.debug("pstack: registered %d skills", _register_skills(ctx))
    _register_blueprints(ctx)
    if ctx.get_config("routing", True) is not False:
        ctx.register_system_prompt_section("pstack.routing", ROUTING, max_chars=2000)
    ctx.register_cli_command(name="pstack", help="pstack roles, model runners and fan-out",
                             setup_fn=_setup_cli, handler_fn=_cli_handler(ctx),
                             description="Configure and run pstack's per-role model runners.")
    ctx.register_command("pstack", _slash(ctx, skills.serves_copy), description="Show pstack roles and how to start")
