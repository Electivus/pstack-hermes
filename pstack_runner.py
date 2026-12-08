"""pstack role runner: resolve per-role model runners and fan briefs out to them.

Stdlib only, so it is importable from the plugin (``hermes pstack ...``) and from tests.
A *runner spec* names where one delegate runs:

    inherit                                  the session's own model
    hermes:<provider>/<model>[@<effort>]     hermes chat --provider <provider> -m <model>
    session[:<provider>/<model>][@<effort>]  one hermes chat turn, or a workstream that the agent starts with
                                             work_start when the optional workstreams plugin is enabled (code
                                             roles only, see CODE_ROLES)
    codex[:<model>][@<effort>]               codex exec
    claude[:<model>][@<effort>]              claude -p

A Hermes runner (hermes, session) spells ``<provider>/<model>[@<effort>]`` like a Hermes route id. The
provider ends at the first ``/``, so ``custom:<name>`` works. The model may hold ``/`` and an ``@`` suffix
with a digit, such as ``claude-opus-4@20250514``. A letters-only suffix after the last ``@`` is the effort
and must be one of HERMES_EFFORTS. codex and claude take CLI_EFFORTS. An effort is read in any case, and
``false`` and ``disabled`` are ``none``.

A *role* (upstream pstack's per-role model line) holds a list of specs. Panel roles run one
delegate per entry, so the list length is the fan-out.
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import re
import shlex
import shutil
import subprocess
import threading
import time
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Collection, Literal, Mapping, NamedTuple, Sequence
from uuid import uuid4

CLI_EFFORTS = ("low", "medium", "high", "xhigh", "max")
# hermes_constants.VALID_REASONING_EFFORTS plus "none" (reasoning off), weakest first as in Hermes's EFFORT_LADDER.
HERMES_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")
# hermes_constants.parse_reasoning_effort reads "false" and "disabled" as reasoning off, like "none". work_start
# refuses those two spellings.
EFFORT_ALIASES = {"false": "none", "disabled": "none"}
EFFORTS = {"hermes": HERMES_EFFORTS, "session": HERMES_EFFORTS, "codex": CLI_EFFORTS, "claude": CLI_EFFORTS}
HERMES_CHAT = ("inherit", "hermes", "session")  # the kinds that hermes pstack run starts as one hermes chat turn
BUDGETS = {"unlimited": "max", "large": "xhigh", "medium": "high", "small": "medium"}
PANEL_ROLES = ("arena runners", "arena cross-judge pool", "interrogate reviewers")
ROLES: tuple[str, ...] = (
    "feature, refactoring",
    "bug-fix",
    "perf-issue",
    "hillclimb",
    "judgment and prose",
    "hardest tasks",
    "arena runners",
    "arena cross-judge pool",
    "swarm workers",
    "interrogate reviewers",
)
# Roles that no skill spawns on. Upstream retired the how and why roles in 0.15.42 and the others in 0.15.43. A
# profile can still hold a value saved for one, and resolve_roles skips it. Only unset accepts the name, to clear
# that value.
RETIRED_ROLES: tuple[str, ...] = (
    "how explorer", "how explainer", "why investigators", "why synthesizer", "architect runners",
    "reflect tooling", "reflect judgment, divergent, synthesizer",
)
CODE_ROLES: tuple[str, ...] = ("feature, refactoring", "bug-fix", "perf-issue", "hillclimb", "hardest tasks")
DEFAULT_ROLES: dict[str, list[str]] = {
    role: ["session"] if role in CODE_ROLES else ["inherit", "inherit"] if role in PANEL_ROLES else ["inherit"]
    for role in ROLES
}
DELEGATE_SKILL = "pstack:poteto-agent"
DELEGATE_PREAMBLE = f"Load the {DELEGATE_SKILL} skill with skill_view and follow it before any work."
GOAL_PREAMBLE = "start the goal with the poteto-agent preamble"
_WORKER_LINE_RE = re.compile(r"^Read \S+/worker\.md before anything else\.$", re.MULTILINE)

_PROVIDER = r"[A-Za-z0-9_.:-]+"
_ROUTE_MODEL = r"\S*[^@\s]"
_SPEC_RE = re.compile(
    r"^(?:(?P<inherit>inherit|auto|inherit-parent)"
    rf"|hermes:(?P<provider>{_PROVIDER})/(?P<hmodel>{_ROUTE_MODEL})"
    rf"|(?P<session>session)(?::(?P<sprovider>{_PROVIDER})/(?P<smodel>{_ROUTE_MODEL}))?"
    r"|(?P<cli>codex|claude)(?::(?P<cmodel>[^@\s]+))?)$"
)
_EFFORT_RE = re.compile(r"[A-Za-z]+")
_SESSION_RE = re.compile(r"^session_id:\s*(\S+)\s*$", re.MULTILINE)
_CODEX_SESSION_RE = re.compile(r"^session id:\s*(\S+)\s*$", re.MULTILINE)
PLUGIN_ROOT = Path(__file__).resolve().parent


class SpecError(ValueError):
    """A runner spec or role name that cannot be used."""


@dataclass(frozen=True)
class Spec:
    kind: Literal["inherit", "hermes", "session", "codex", "claude"]
    provider: str = ""
    model: str = ""
    effort: str = ""

    def __str__(self) -> str:
        if self.kind == "inherit":
            base = "inherit"
        elif self.kind == "hermes":
            base = f"hermes:{self.provider}/{self.model}"
        elif self.kind == "session":
            base = "session" + (f":{self.provider}/{self.model}" if self.model else "")
        else:
            base = self.kind + (f":{self.model}" if self.model else "")
        return base + (f"@{self.effort}" if self.effort else "")

    @property
    def label(self) -> str:
        raw = {"inherit": "inherit", "hermes": f"{self.provider}-{self.model}",
               "session": "session" + (f"-{self.provider}-{self.model}" if self.model else "")}.get(
            self.kind, self.kind + (f"-{self.model}" if self.model else ""))
        return _slug(raw)


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-").lower()


def _option_slug(text: str) -> str:
    return re.sub(r"-{2,}", "-", _slug(text))


def _effort_name(text: str) -> str:
    effort = text.strip().lower()
    return EFFORT_ALIASES.get(effort, effort)


def parse_spec(text: str) -> Spec:
    text = text.strip()
    base, at, written = text.rpartition("@")
    if not (at and _EFFORT_RE.fullmatch(written)):
        base, written = text, ""
    effort = _effort_name(written)
    m = _SPEC_RE.match(base)
    if not m:
        raise SpecError(
            f"invalid runner spec {text!r}; use inherit, hermes:<provider>/<model>[@effort], "
            "session[:<provider>/<model>][@effort], codex[:<model>][@effort] or claude[:<model>][@effort]")
    if m.group("inherit"):
        if effort:
            raise SpecError("inherit runs on the session model; it takes no @effort")
        return Spec("inherit")
    if m.group("provider"):
        spec = Spec("hermes", m.group("provider"), m.group("hmodel"), effort)
    elif m.group("session"):
        spec = Spec("session", m.group("sprovider") or "", m.group("smodel") or "", effort)
    else:
        spec = Spec(m.group("cli"), model=m.group("cmodel") or "", effort=effort)
    if effort and effort not in EFFORTS[spec.kind]:
        raise SpecError(f"invalid effort {written!r} in {text!r}; use one of {', '.join(EFFORTS[spec.kind])}")
    return spec


def check_role(role: str) -> str:
    if role in RETIRED_ROLES:
        raise SpecError(f"{role!r} is a retired role: no pstack skill spawns on it. "
                        f"hermes pstack unset '{role}' clears a value saved for it.")
    if role not in ROLES:
        raise SpecError(f"unknown role {role!r}; roles: {'; '.join(ROLES)}")
    return role


def check_role_specs(role: str, specs: list[Spec]) -> list[Spec]:
    if role not in CODE_ROLES and any(s.kind == "session" for s in specs):
        raise SpecError(f"session runners are only for {'; '.join(CODE_ROLES)}. {role} stays disposable.")
    return specs


def retired_saved(settings: Mapping[str, Any] | None) -> list[str]:
    """The retired roles that still have a saved value, in RETIRED_ROLES order."""
    overrides = (settings or {}).get("models") or {}
    return [role for role in RETIRED_ROLES if overrides.get(role)]


def role_skills(role: str) -> tuple[str, ...]:
    return (DELEGATE_SKILL,) if role in CODE_ROLES else ()


def resolve_roles(settings: Mapping[str, Any] | None) -> dict[str, list[Spec]]:
    """Defaults overlaid with ``settings['models']``; ``settings['budget']`` fills missing efforts."""
    settings = settings or {}
    overrides = settings.get("models") or {}
    budget_effort = BUDGETS.get(str(settings.get("budget") or ""), "")
    resolved: dict[str, list[Spec]] = {}
    for role in ROLES:
        raw = overrides.get(role) or DEFAULT_ROLES[role]
        if isinstance(raw, str):
            raw = [s for s in re.split(r"\s*,\s*", raw) if s]
        specs = [parse_spec(s) for s in raw]
        try:
            check_role_specs(role, specs)
        except SpecError as exc:
            raise SpecError(f"{exc} Fix the saved setting with hermes pstack set '{role}' <spec>... "
                            f"or hermes pstack unset '{role}'.") from None
        resolved[role] = [
            Spec(s.kind, s.provider, s.model, s.effort or budget_effort) if s.kind != "inherit" else s
            for s in specs
        ]
    return resolved


def runners_to_probe(roles: Mapping[str, Sequence[Spec]], *, inherit: bool = False) -> dict[Spec, list[str]]:
    found: dict[Spec, list[str]] = {}
    for role, specs in roles.items():
        for spec in specs:
            if (inherit or spec.kind != "inherit") and role not in found.setdefault(spec, []):
                found[spec].append(role)
    return found


# ── dispatch: delegate_task, work_start or hermes pstack run ────────────────────────────────
# Under the official advanced-delegation plugin's Model routes (delegation.backend: model_map), each delegate_task
# task takes an `option` from delegation.backends.model_map.options. _offered keeps the entries that plugin's
# model_map.py keeps, so an option pstack prints is one the tool's enum lists.
# work_start is a tool of the optional workstreams plugin (Electivus/hermes-workstreams). Only the agent of a chat
# can call it, so `hermes pstack run` runs a session spec as one hermes chat turn.

VIA_DELEGATE = "delegate_task"
VIA_WORK = "work_start"
VIA_RUN = "hermes pstack run"
WORKSTREAMS = "workstreams"
WORKSTREAMS_SOURCE = "Electivus/hermes-workstreams/workstreams"
FOLLOW_UP_NOTE = "follow-up turns: work_send"
NO_WORKSTREAMS = f"the {WORKSTREAMS} plugin is not enabled"
NO_WORK_START = f"{VIA_RUN} starts no workstream (the agent of a chat starts one with {VIA_WORK})"
MODEL_MAP = "model_map"
PROFILE_ROUTES = "profile_routes"
OPTIONS_KEY = f"delegation.backends.{MODEL_MAP}.options"


def _text(value: Any) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _field(entry: Mapping[str, Any], key: str) -> str:
    value = entry.get(key)
    return value.strip() if isinstance(value, str) else ""


def _identity(spec: Spec) -> tuple[str, str, str]:
    return spec.provider.lower(), spec.model, spec.effort


@dataclass(frozen=True)
class Option:
    name: str
    provider: str
    model: str
    effort: str

    def serves(self, spec: Spec) -> bool:
        return spec.kind == "hermes" and (self.provider, self.model, self.effort) == _identity(spec)


def _backend_settings(section: Any, backend: str) -> Mapping[str, Any]:
    backends = section.get("backends") if isinstance(section, Mapping) else None
    settings = backends.get(backend) if isinstance(backends, Mapping) else None
    return settings if isinstance(settings, Mapping) else {}


def _offered(raw: Any) -> tuple[Option, ...]:
    options: dict[str, Option] = {}
    for entry in raw if isinstance(raw, list) else ():
        if not isinstance(entry, Mapping):
            continue
        name = _text(entry.get("name"))
        if (name and name not in options and _text(entry.get("description")) and _text(entry.get("model"))
                and (_text(entry.get("provider")) or _text(entry.get("base_url")))):
            options[name] = Option(name, _field(entry, "provider").lower(), _field(entry, "model"),
                                   _effort_name(_field(entry, "reasoning_effort")))
    return tuple(options.values())


@dataclass(frozen=True)
class Delegation:
    backend: str = "default"
    options: tuple[Option, ...] = ()
    default: str = ""
    # The options as config.yaml spells them, so a command that rewrites the list keeps ${VAR} references.
    written: tuple[Any, ...] = ()
    # Where Hermes runs a task that names no option or profile, when that is not the parent's own route, and the
    # route.label of its result. A backend pstack does not read leaves both "". The default backend labels no route
    # and reports no fallback. Its pinned child falls back only to delegation.fallback_providers, since a pinned child
    # never borrows the parent's chain (hermes_cli/fallback_config.py scoped_fallback_chain). inherit_fallback is
    # True when that setting lets a fallback answer in the pin's place.
    inherit_route: str = ""
    inherit_label: str = ""
    inherit_fallback: bool = False

    @property
    def inactive_reason(self) -> str:
        return "" if self.backend == MODEL_MAP else f"delegation.backend is {self.backend}, not {MODEL_MAP}"

    def option_for(self, spec: Spec) -> str:
        return next((o.name for o in self.options if o.serves(spec)), "")


def _inherit_route(section: Mapping[str, Any], backend: str, model_map_default: str) -> dict[str, Any]:
    if backend == "default":
        route = ", ".join(f"delegation.{key} {value}" for key in ("provider", "model", "base_url")
                          if (value := _field(section, key)))
        return {"inherit_route": route, "inherit_fallback": bool(route and section.get("fallback_providers"))}
    if backend == MODEL_MAP:
        label = model_map_default
    elif backend == PROFILE_ROUTES:
        settings = _backend_settings(section, PROFILE_ROUTES)
        profiles = settings.get("profiles")
        names = {_field(p, "name") for p in profiles if isinstance(p, Mapping)} if isinstance(profiles, list) else set()
        label = _field(settings, "default") if _field(settings, "default") in names else ""
    else:
        return {}
    return {"inherit_route": f"{backend} default {label}", "inherit_label": label} if label else {}


def parse_delegation(section: Any, written_section: Any = None) -> Delegation:
    section = section if isinstance(section, Mapping) else {}
    backend = _field(section, "backend").lower() or "default"
    settings = _backend_settings(section, MODEL_MAP)
    options = _offered(settings.get("options"))
    default = _field(settings, "default")
    default = default if any(o.name == default for o in options) else ""
    written = _backend_settings(written_section, MODEL_MAP).get("options")
    return Delegation(backend=backend, options=options, default=default,
                      written=tuple(written) if isinstance(written, list) else (),
                      **_inherit_route(section, backend, default))


@dataclass(frozen=True)
class Dispatch:
    spec: Spec
    via: str
    option: str = ""
    reason: str = ""
    skills: tuple[str, ...] = ()

    @property
    def args(self) -> dict[str, str]:
        """The work_start arguments that the spec sets. A missing one is left to the profile."""
        if self.via != VIA_WORK:
            return {}
        named = {"provider": self.spec.provider, "model": self.spec.model, "reasoning": self.spec.effort}
        return {name: value for name, value in named.items() if value}

    def __str__(self) -> str:
        line = f"{self.spec}  {self.via}"
        if self.option:
            line += f" option={self.option}"
        line += "".join(f" {name}={value}" for name, value in self.args.items())
        if self.skills:
            line += f" skills={json.dumps(list(self.skills), separators=(',', ':'))}"
        if self.reason:
            line += f" ({self.reason})"
        return line

    def as_json(self) -> dict[str, Any]:
        return {"spec": str(self.spec), "via": self.via, "option": self.option, "reason": self.reason,
                "args": self.args, "skills": list(self.skills)}


def plan_dispatch(role: str, specs: Sequence[Spec], delegation: Delegation, *, workstreams: bool) -> list[Dispatch]:
    return [_load(_dispatch(s, delegation, workstreams), role_skills(role)) for s in specs]


def _load(dispatch: Dispatch, skills: tuple[str, ...]) -> Dispatch:
    """work_start and hermes pstack run preload the skills. A delegate_task task cannot, so its goal names them."""
    if not skills:
        return dispatch
    if dispatch.via == VIA_DELEGATE:
        return replace(dispatch, reason=GOAL_PREAMBLE)
    return replace(dispatch, skills=skills)


def _dispatch(spec: Spec, delegation: Delegation, workstreams: bool) -> Dispatch:
    if spec.kind == "inherit":
        return Dispatch(spec, VIA_DELEGATE)
    if spec.kind == "session":
        if workstreams:
            return Dispatch(spec, VIA_WORK, reason=FOLLOW_UP_NOTE)
        return Dispatch(spec, VIA_RUN, reason=f"one-shot: {NO_WORKSTREAMS}")
    if spec.kind != "hermes":
        return Dispatch(spec, VIA_RUN)
    return _route(spec, delegation)


def _route(spec: Spec, delegation: Delegation) -> Dispatch:
    """How a Hermes runner spawns under the delegation backend."""
    if delegation.inactive_reason:
        return Dispatch(spec, VIA_RUN, reason=delegation.inactive_reason)
    if option := delegation.option_for(spec):
        return Dispatch(spec, VIA_DELEGATE, option=option)
    return Dispatch(spec, VIA_RUN, reason=f"no {MODEL_MAP} option for {spec}")


def unserved(roles: Mapping[str, Sequence[Spec]], delegation: Delegation) -> list[Spec]:
    first: dict[tuple[str, str, str], Spec] = {}
    for spec in (s for specs in roles.values() for s in specs if s.kind == "hermes"):
        first.setdefault(_identity(spec), spec)
    return [s for s in first.values() if _route(s, delegation).via == VIA_RUN]


def one_shot_sessions(roles: Mapping[str, Sequence[Spec]]) -> list[Spec]:
    return list(dict.fromkeys(s for specs in roles.values() for s in specs if s.kind == "session"))


def workstreams_fix() -> str:
    return (f"hermes plugins install {WORKSTREAMS_SOURCE} --enable "
            f"(or hermes plugins enable {WORKSTREAMS} if it is installed)")


def _new_options(specs: Sequence[Spec], taken: Collection[str]) -> list[dict[str, str]]:
    names = set(taken)
    entries = []
    for spec in specs:
        base = name = _option_slug(spec.model + (f"-{spec.effort}" if spec.effort else ""))
        suffix = 1
        while name in names:
            suffix += 1
            name = f"{base}-{suffix}"
        names.add(name)
        effort = ", reasoning off" if spec.effort == "none" else f", {spec.effort} reasoning" if spec.effort else ""
        entries.append({"name": name, "description": f"{spec.model} on {spec.provider}{effort}. Added by pstack.",
                        "provider": spec.provider, "model": spec.model,
                        **({"reasoning_effort": spec.effort} if spec.effort else {})})
    return entries


def dispatch_fix(delegation: Delegation, specs: Sequence[Spec]) -> str:
    """The hermes config set command after which every spec in `specs` spawns through delegate_task. When an
    existing option holds an api_key, that command would print it, so the text says where to add the options."""
    lacking = [s for s in specs if not delegation.option_for(s)]
    commands = []
    if lacking:
        if any(isinstance(e, Mapping) and "api_key" in e for e in delegation.written):
            return ("add an option for each with `hermes delegation config`, since a command here would print the "
                    "api_key an existing option holds")
        taken = {o.name for o in delegation.options} | {_text(e.get("name")) for e in delegation.written
                                                        if isinstance(e, Mapping)}
        options = [*delegation.written, *_new_options(lacking, taken)]
        commands.append(f"hermes config set {OPTIONS_KEY} {shlex.quote(json.dumps(options))}")
    if delegation.inactive_reason:
        commands.append(f"hermes config set delegation.backend {MODEL_MAP}")
    return " && ".join(commands)


# ── command building ────────────────────────────────────────────────────────────────────────

READ_ONLY_NOTE = (
    "READ-ONLY TASK. Do not modify, create, or delete files in the repository. "
    "Do not commit, push, or change git state. Report findings only."
)


def foreign_preamble() -> str:
    """Brief note for codex/claude runners, which cannot load Hermes skills by name."""
    return (
        f"pstack skills referenced as `pstack:<name>` are plain files at "
        f"{PLUGIN_ROOT}/skills/<name>/SKILL.md (files a skill mentions are relative to its "
        f"directory). Read any pstack skill your brief names from there before acting.")


def worker_line(skill_dir: Path) -> str:
    return f"Read {skill_dir}/worker.md before anything else."


def frame_brief(brief: str, *, preamble: bool, worker: str, notes: Sequence[str]) -> str:
    """The poteto-agent preamble, then the worker.md line, then `notes`, then the brief. A preamble or worker.md line
    that opens the brief moves to its place in that order instead of being repeated. A worker.md line further down
    keeps its place, and no second one is added."""
    head, body = {}, brief
    while True:
        first, _, rest = body.lstrip("\n").partition("\n")
        if first == DELEGATE_PREAMBLE and "preamble" not in head:
            head["preamble"] = first
        elif _WORKER_LINE_RE.fullmatch(first) and "worker" not in head:
            head["worker"] = first
        else:
            break
        body = rest.lstrip("\n")
    added = False
    if preamble and DELEGATE_PREAMBLE not in brief:
        head["preamble"], added = DELEGATE_PREAMBLE, True
    if worker and "worker" not in head and not _WORKER_LINE_RE.search(body):
        head["worker"], added = worker, True
    if not added and not notes:
        return brief
    lead = [line for key in ("preamble", "worker") if (line := head.get(key))]
    return "\n\n".join([*lead, *notes, body])


def build_command(spec: Spec, brief_file: Path, *, skills: Sequence[str], last_message_file: Path, session_id: str = "", hermes_bin: str = "hermes") -> list[str]:
    if spec.kind in HERMES_CHAT:
        cmd = [hermes_bin, "chat", "--oneshot", "-Q", "--source", "tool", "--query-file", str(brief_file)]
        if spec.model:
            cmd += ["--provider", spec.provider, "-m", spec.model]
        if spec.effort:
            cmd += ["--reasoning", spec.effort]
        for s in skills:
            cmd += ["-s", s]
        return cmd
    if spec.kind == "codex":
        # The read-only sandbox blocks every write, temp files included, so tests that make one fail. Reviews
        # run in workspace-write too, and a read-only run relies on the read-only note in its brief.
        cmd = ["codex", "exec", "--skip-git-repo-check", "--sandbox", "workspace-write", "-o", str(last_message_file)]
        if spec.model:
            cmd += ["-m", spec.model]
        if spec.effort:
            cmd += ["-c", f"model_reasoning_effort={'xhigh' if spec.effort == 'max' else spec.effort}"]
        return cmd + ["-"]  # prompt on stdin
    if spec.kind == "claude":
        # In print mode, acceptEdits denies Bash commands such as test runs and plan mode blocks edits, so every run
        # uses auto. A read-only run relies on the read-only note in its brief.
        cmd = ["claude", "-p", "--output-format", "json", "--permission-mode", "auto"]
        if session_id:
            cmd += ["--session-id", session_id]
        if spec.model:
            cmd += ["--model", spec.model]
        if spec.effort:
            cmd += ["--effort", spec.effort]
        return cmd
    raise SpecError(f"unsupported runner kind {spec.kind}")


@dataclass
class RunResult:
    label: str
    spec: str
    ok: bool
    exit_code: int | None
    seconds: float
    output: str
    log: str
    session_id: str = ""
    cwd: str = ""
    error: str = ""
    note: str = ""


@dataclass
class RunPlan:
    role: str
    specs: list[Spec]
    brief: str
    out_dir: Path
    read_only: bool = False
    worktree: bool = False
    skills: list[str] = field(default_factory=list)
    cwd: Path = field(default_factory=Path.cwd)
    timeout: int = 1800
    workstreams: bool = False
    worker_line: str = ""
    organic: bool = False


def _labels(specs: Sequence[Spec]) -> list[str]:
    letters = "abcdefghijklmnopqrstuvwxyz"
    return [f"{letters[i % 26]}-{spec.label}" for i, spec in enumerate(specs)]


# `git rev-parse --local-env-vars` as of git 2.54: the variables that tie git to one repository. A hook,
# or `git rebase -x` in a linked worktree, exports GIT_DIR, which overrides the repository `git -C` names.
_REPO_LOCAL_GIT_ENV = frozenset({
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_CONFIG", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT",
    "GIT_OBJECT_DIRECTORY", "GIT_DIR", "GIT_WORK_TREE", "GIT_IMPLICIT_WORK_TREE", "GIT_GRAFT_FILE",
    "GIT_INDEX_FILE", "GIT_NO_REPLACE_OBJECTS", "GIT_REPLACE_REF_BASE", "GIT_PREFIX", "GIT_SHALLOW_FILE",
    "GIT_COMMON_DIR",
})


def _git(repo: Path | str, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if k not in _REPO_LOCAL_GIT_ENV}
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True,
                          env=env).stdout.strip()


def _make_worktree(repo: Path, out_dir: Path, label: str) -> Path:
    top = _git(repo, "rev-parse", "--show-toplevel")
    stamp = out_dir.name
    path = out_dir / "worktrees" / label
    branch = f"pstack/{stamp}-{label}"
    _git(top, "worktree", "add", "-b", branch, str(path), "HEAD")
    return path


Executor = Callable[[list[str], str, Path, int], "tuple[int | None, str, str]"]


# Per-session variables a parent Hermes session exports to its terminal. A runner is its own
# top-level session, so it must not inherit them (they would bind it to the parent's gateway
# session and workspace).
_PARENT_SESSION_ENV = re.compile(r"^_?HERMES_(SESSION_|GATEWAY|UI_SESSION|PARENT_|TURN_|MAX_ITERATIONS|QUIET)")


def child_env(cwd: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items()
           if not _PARENT_SESSION_ENV.match(k) and k not in _REPO_LOCAL_GIT_ENV}
    env.update({"NO_COLOR": "1", "TERMINAL_CWD": str(cwd)})
    return env


STOP_GRACE_SECONDS = 5.0
_POLL_SECONDS = 0.5
_running: dict[subprocess.Popen, float] = {}  # runner -> monotonic time a stop was asked, 0 before
_running_lock = threading.Lock()
_stop_asked = 0.0  # one `hermes pstack` command per process, so a stop holds for the rest of the process


def stop_subprocess_runners() -> None:
    global _stop_asked
    with _running_lock:
        _stop_asked = _stop_asked or time.monotonic()
        procs = [proc for proc, asked in _running.items() if not asked]
        for proc in procs:
            _running[proc] = _stop_asked
    for proc in procs:
        proc.terminate()


def _default_executor(cmd: list[str], stdin: str, cwd: Path, timeout: int) -> tuple[int | None, str, str]:
    if _stop_asked:
        return None, "", "stopped before the runner started"
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, cwd=str(cwd), env=child_env(cwd))
    except FileNotFoundError as exc:
        return 127, "", f"runner binary not found: {exc.filename}"
    deadline = time.monotonic() + timeout
    pending_input: str | None = stdin
    with proc:
        with _running_lock:
            asked = _running[proc] = time.monotonic() if _stop_asked else 0.0
        if asked:
            proc.terminate()
        try:
            while True:
                try:
                    out, err = proc.communicate(pending_input, timeout=max(0.0, min(_POLL_SECONDS,
                                                                                  deadline - time.monotonic())))
                    return proc.returncode, out, err
                except subprocess.TimeoutExpired as exc:
                    pending_input = None
                    now = time.monotonic()
                    with _running_lock:
                        asked = _running[proc]
                    if now >= deadline:
                        reason = f"timeout after {timeout}s"
                    elif asked and (proc.poll() is not None or now - asked >= STOP_GRACE_SECONDS):
                        reason = "stopped"
                    else:
                        continue
                    # Wait for the runner only, like subprocess.run. A child it started can hold the pipes open.
                    proc.kill()
                    proc.wait()
                    out = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
                    err = exc.stderr.decode() if isinstance(exc.stderr, bytes) else (exc.stderr or "")
                    code = None if reason.startswith("timeout") else proc.returncode
                    return code, out, err + ("\n" if err and not err.endswith("\n") else "") + reason
        finally:
            with _running_lock:
                _running.pop(proc, None)


class Reply(NamedTuple):
    text: str
    session_id: str
    error: str


def _read_reply(spec: Spec, stdout: str, stderr: str, last_message_file: Path, *,
                read_only: bool, session_id: str) -> Reply:
    if spec.kind in HERMES_CHAT:
        match = _SESSION_RE.search(stdout) or _SESSION_RE.search(stderr)
        text = _SESSION_RE.sub("", stdout).rstrip() + "\n" if match else stdout
        return Reply(text, match.group(1) if match else "", "")
    if spec.kind == "codex":
        text = last_message_file.read_text(encoding="utf-8") if last_message_file.exists() else stdout
        match = _CODEX_SESSION_RE.search(stderr)
        return Reply(text, match.group(1) if match else "", "")
    try:
        reply = json.loads(stdout)
    except json.JSONDecodeError:
        reply = None
    if isinstance(reply, list):
        reply = next((item for item in reversed(reply)
                      if isinstance(item, dict) and item.get("type") == "result"), None)
    if not isinstance(reply, dict):
        return Reply("", session_id, "claude printed no JSON result")
    problems = [f"claude error: {reply.get('subtype') or 'unknown'}"] if reply.get("is_error") else []
    if not read_only:
        for denial in reply.get("permission_denials") or ():
            if not isinstance(denial, dict):
                continue
            tool_input = denial.get("tool_input")
            detail = (tool_input.get("command") or tool_input.get("file_path")) if isinstance(tool_input, dict) else None
            problems.append(f"permission denied: {denial.get('tool_name')} {detail or json.dumps(tool_input)[:80]}")
    return Reply(str(reply.get("result") or ""), str(reply.get("session_id") or session_id), "; ".join(problems)[:300])


def run_plan(plan: RunPlan, executor: Executor = _default_executor) -> list[RunResult]:
    plan.out_dir.mkdir(parents=True, exist_ok=True)
    labels = _labels(plan.specs)
    delegate = DELEGATE_SKILL in role_skills(plan.role)
    skills = list(dict.fromkeys([*role_skills(plan.role), *plan.skills]))

    def one(spec: Spec, label: str) -> RunResult:
        started = time.monotonic()
        out_md = plan.out_dir / f"{label}.md"
        log = plan.out_dir / f"{label}.log"
        brief_file = plan.out_dir / f"{label}.brief.md"
        last_msg = plan.out_dir / f"{label}.last.md"
        cwd = plan.cwd
        try:
            if plan.worktree:
                cwd = _make_worktree(plan.cwd, plan.out_dir, label)
        except subprocess.CalledProcessError as exc:
            msg = (exc.stderr or str(exc)).strip()
            log.write_text(msg, encoding="utf-8")
            return RunResult(label, str(spec), False, None, 0.0, str(out_md), str(log), error=f"worktree: {msg}")
        foreign = spec.kind in ("codex", "claude")
        notes = [*([foreign_preamble()] if foreign else []), *([READ_ONLY_NOTE] if plan.read_only else [])]
        brief = frame_brief(plan.brief, preamble=foreign and delegate and not plan.organic,
                            worker=plan.worker_line, notes=notes)
        brief_file.write_text(brief, encoding="utf-8")
        note = ""
        if spec.kind == "session":
            note = f"ran one-shot: {NO_WORK_START if plan.workstreams else NO_WORKSTREAMS}"
        session_id = str(uuid4()) if spec.kind == "claude" else ""
        cmd = build_command(spec, brief_file, skills=skills, last_message_file=last_msg, session_id=session_id)
        stdin = brief if foreign else ""
        code, stdout, stderr = executor(cmd, stdin, cwd, plan.timeout)
        reply = _read_reply(spec, stdout, stderr, last_msg, read_only=plan.read_only, session_id=session_id)
        out_md.write_text(reply.text, encoding="utf-8")
        log.write_text(f"$ {' '.join(cmd)}\n(cwd {cwd})\n\n{stderr}\n--- stdout\n{stdout}", encoding="utf-8")
        ok = code == 0 and bool(reply.text.strip()) and not reply.error
        error = ""
        if not ok:
            # Hermes prints its session_id line last, after the real error.
            reasons = [line for line in stderr.strip().splitlines() if line.strip() and not _SESSION_RE.match(line)]
            last = reasons[-1] if reasons else ""
            # Hermes prints some failures, such as an unknown model, on stdout.
            said = next((line.strip() for line in reply.text.splitlines() if line.strip()), "") if code else ""
            error = ((last if code != 0 else "") or reply.error or last or said or f"exit {code}, empty output")[:300]
        return RunResult(label, str(spec), ok, code, round(time.monotonic() - started, 1), str(out_md),
                         str(log), reply.session_id, str(cwd), error, note)

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(plan.specs))) as pool:
        results = list(pool.map(one, plan.specs, labels))
    summary = {"role": plan.role, "read_only": plan.read_only, "results": [asdict(r) for r in results]}
    (plan.out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return results


# ── detection and probing ───────────────────────────────────────────────────────────────────

def detect(hermes_bin: str = "hermes") -> dict[str, Any]:
    """Credentialed Hermes providers plus external CLIs that can act as runners."""
    providers: list[str] = []
    try:
        out = subprocess.run([hermes_bin, "auth", "list"], capture_output=True, text=True, timeout=60).stdout
        providers = re.findall(rf"^({_PROVIDER}) \(\d+ credentials?\):", out, re.MULTILINE)
    except (OSError, subprocess.TimeoutExpired):
        pass
    session_model = ""
    try:
        session_model = subprocess.run([hermes_bin, "config", "get", "model.default"], capture_output=True,
                                       text=True, timeout=60).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return {
        "session_model": session_model,
        "hermes_providers": providers,
        "clis": {name: bool(shutil.which(name)) for name in ("codex", "claude")},
    }


def probe(spec: Spec, executor: Executor = _default_executor, workdir: Path | None = None) -> RunResult:
    """One-turn liveness check: the runner must answer PONG. A session spec is checked as one hermes chat turn on
    its provider, model and effort, and no workstream starts."""
    import tempfile
    with tempfile.TemporaryDirectory(prefix="pstack-probe-") as tmp:
        plan = RunPlan(role="probe", specs=[spec], brief="Reply with exactly: PONG", out_dir=Path(tmp),
                       read_only=True, cwd=workdir or Path(tmp), timeout=300)
        result = run_plan(plan, executor)[0]
        text = Path(result.output).read_text(encoding="utf-8") if Path(result.output).exists() else ""
    if result.ok and "PONG" not in text:
        result.ok, result.error = False, f"unexpected reply: {text.strip()[:120]!r}"
    return result


ROUTE_PROBE_BRIEF = ('Call the delegate_task tool exactly once, with exactly one task whose goal is "Reply with exactly: '
                     'PONG" and {option}. Do not call any other tool. After the tool returns, reply with exactly: DONE')


def probe_route(spec: Spec, label: str, executor: Executor = _default_executor) -> RunResult:
    """An inherit task names no option, as a session sends it, and a result counts only for a call without one. The
    result must carry route.label `label`, and an empty `label` matches the default backend, which labels no route."""
    import tempfile
    started = time.monotonic()
    option = "no other field" if spec.kind == "inherit" else f'whose option is "{label}"'
    with tempfile.TemporaryDirectory(prefix="pstack-probe-") as tmp:
        brief = Path(tmp) / "route.brief.md"
        brief.write_text(ROUTE_PROBE_BRIEF.format(option=option), encoding="utf-8")
        cmd = ["hermes", "chat", "--oneshot", "--source", "tool", "--format", "stream-json", "-t", "delegation",
               "--query-file", str(brief)]
        code, stdout, stderr = executor(cmd, "", Path(tmp), 300)
    error = _route_probe_error(stdout, stderr if code != 0 else "", label, inherit=spec.kind == "inherit")
    return RunResult(f"{spec.label}-route", str(spec), not error, code, round(time.monotonic() - started, 1),
                     "", "", error=error[:300])


def _route_probe_error(stdout: str, stderr: str, label: str, *, inherit: bool = False) -> str:
    events = []
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            events.append(event)
    calls = [e for e in events if e.get("name") == VIA_DELEGATE]
    sent: dict[Any, Any] = {}
    problems = []
    for call in calls:
        key = call.get("tool_call_id") or VIA_DELEGATE
        if call.get("type") == "tool_use":
            sent[key] = call.get("input")
        elif call.get("type") == "tool_result":
            problems.append(f"the task named option {option}, and an inherit task names none"
                            if inherit and (option := _named_option(sent.get(key)))
                            else _route_problem(call.get("output"), label))
    if "" in problems:
        return ""
    if problems:
        return problems[0]
    end = next((e for e in reversed(events) if e.get("type") == "result"), {})
    reasons = [line.strip() for line in stderr.splitlines() if line.strip() and not _SESSION_RE.match(line)]
    said = _text(end.get("error")) or (reasons[-1] if reasons else "") or _text(end.get("text"))
    head = f"{VIA_DELEGATE} did not return" if calls else f"the probe session made no {VIA_DELEGATE} call"
    return head + (f": {said[:200]}" if said else "")


def _named_option(call_input: Any) -> str:
    tasks = call_input.get("tasks") if isinstance(call_input, Mapping) else None
    return next((str(t["option"]) for t in tasks if isinstance(t, Mapping) and t.get("option")), "") \
        if isinstance(tasks, list) else ""


def _route_problem(output: Any, label: str) -> str:
    try:
        reply = json.loads(output) if isinstance(output, str) else None
    except ValueError:
        reply = None
    if not isinstance(reply, dict):
        return f"unreadable {VIA_DELEGATE} result: {str(output)[:160]!r}"
    entries = [r for r in reply.get("results") or () if isinstance(r, dict)]
    if not entries:
        return f"{VIA_DELEGATE} refused: {_text(reply.get('error')) or str(output)[:200]}"
    routes = [r["route"] if isinstance(r.get("route"), dict) else {} for r in entries]
    found = next(((e, r) for e, r in zip(entries, routes) if (r.get("label") or "") == label), None)
    route_name = f"option {label}" if label else "the delegation section's route"
    if found is None:
        labels = ", ".join(str(r.get("label") or "none") for r in routes)
        return f"the task ran on route.label {labels}, not {route_name}"
    entry, route = found
    if entry.get("status") != "completed":
        return f"{entry.get('status')}: {_text(entry.get('error')) or _text(entry.get('summary'))}"
    if route.get("fallback_activated") is True:
        return f"a fallback answered on {route.get('provider')}/{route.get('model')}, not {route_name}"
    if "PONG" not in str(entry.get("summary") or ""):
        return f"unexpected reply: {_text(entry.get('summary'))[:120]!r}"
    return ""
