#!/usr/bin/env python3
"""Port lint for pstack-hermes.

Usage: python3 scripts/check_port.py [--quiet] [--base REV]
Exit 0 when clean, 1 when any finding remains.

With --base, a change since the merge base with REV to a file the installed plugin loads must also change
plugin.yaml's version. CI passes --base HEAD^1, the base branch side of the pull request's merge commit.
When HEAD is the repository's first commit and the clone is not shallow, as on the first push to a new repository,
--base HEAD^1 has no version to compare and passes. A shallow clone that lacks HEAD's parent, a ref that does not
exist, or any other base git cannot read is still a finding.
An upstream sync keeps the version: when upstream.json moves a pin, the files upstream changed between the two pins
and their companions need no bump. Telling them apart fetches upstream through scripts/upstream.py.

A line can opt out of the Cursor-term check, the playbooks/ path check, and the slash, bold and playbook
rules of apply_contract with the marker `port: keep` anywhere on the line (e.g. `<!-- port: keep -->`),
for text that names Cursor or upstream's layout on purpose (attribution, Bugbot data). The marker does
not cover a skill named from outside pstack.
OUTSIDE_SKILLS lists those, each with its reason.
"""

from __future__ import annotations

import argparse
import difflib
import functools
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parent.parent
SKILLS = ROOT / "skills"
SCAN_TOPS = ("skills", "docs", "automations")
SCAN_DIRS = [ROOT / top for top in SCAN_TOPS]
KEEP_MARK = "port: keep"
CONFIG = "upstream.json"
PLUGIN_YAML = "plugin.yaml"
VERBATIM = {"docs/UPSTREAM-README.md"}

TEAM_KIT_SKILLS = re.compile(r"\bcontrol-(ui|cli)\b")

# (pattern, why) — each is a Cursor mechanism that has a Hermes replacement in PORTING.md.
FORBIDDEN: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"~?/?\.cursor/"), "Cursor path; see PORTING.md mechanism map"),
    (re.compile(r"\bTask tool\b|`Task`|\bTask call|\bTask spawn"), "Cursor Task tool; use the Spawning procedure"),
    (re.compile(r"subagent_type"), "Cursor subagent_type; use a role + Spawning"),
    (re.compile(r"run_in_background"), "Cursor Task flag"),
    (re.compile(r"readonly:\s*true"), "Cursor Task flag; say read-only / --read-only"),
    (re.compile(r"\bAskQuestion\b"), "use clarify"),
    (re.compile(r"generalPurpose"), "Cursor subagent type"),
    (re.compile(r"cloud_base_branch|environment:\s*\"(cloud|local)\""), "Cursor cloud agent flags"),
    (re.compile(r"agent-transcripts"), "use session_search"),
    (re.compile(r"\b(grok-\d|claude-opus-\d|composer-\d|cursor-grok)"), "concrete model slug; name a role"),
    (re.compile(r"cursor-team-kit"), "Cursor plugin; see mechanism map"),
    (re.compile(r"pstack-models"), "use hermes pstack roles"),
    (re.compile(r"\.mdc\b"), "Cursor rule file"),
    (TEAM_KIT_SKILLS, "Cursor team-kit skill; see mechanism map"),
    (re.compile(r"chat_history_lookup"), "use the canonical tool name session_search"),
    (re.compile(r"\bCursor\b"), "Cursor product mention; say Hermes or mark `port: keep`"),
]

KEPT_TERMS: dict[str, set[re.Pattern[str]]] = {
    "skills/verify-this/SKILL.md": {TEAM_KIT_SKILLS},
}

# A profile can lack a skill that ships with Hermes, or turn it off, and its advice can differ from
# pstack's. So a name that ported text writes as a skill must be a directory under skills/. That
# needs no list of Hermes skills, which a machine without Hermes could not read.
OUTSIDE_SKILLS = {
    # Optional Hermes skill that holds Hermes's SKILL.md conventions, which pstack does not restate.
    # /pstack:setup-pstack offers to install it.
    "hermes-agent-skill-authoring",
}
SKILL_NAME = r"[a-z0-9]+(?:-[a-z0-9]+)*"
MARKED = rf"(?:\*\*|`){SKILL_NAME}(?:\*\*|`)"
NAMED_AS_SKILL = (
    re.compile(rf"(?:\*\*|`)({SKILL_NAME})(?:\*\*|`)(?=(?:,? (?:and |or )?{MARKED})*,? skills?\b)"),
    re.compile(rf"\bskills? (?:\*\*|`)({SKILL_NAME})(?:\*\*|`)"),
    re.compile(rf"""skill_view\(\s*(?:name\s*=\s*)?["']({SKILL_NAME})["']"""),
)

FRONTMATTER_DROP = ("disable-model-invocation", "icon", "color", "is_background")
FENCE = re.compile(r"^```.*?^```", re.MULTILINE | re.DOTALL)
SKILL_REF = re.compile(r"\bpstack:([a-z0-9][a-z0-9-]*[a-z0-9])\b(?!-)")
USER_INVOKED = "Runs only when the user invokes it."
USER_COMMANDS = re.compile(r"the skill is a user-facing command \(([^)]*)\)")
REL_LINK = re.compile(r"(?<![\w/.$}])((?:references|scripts|templates)/[A-Za-z0-9_./-]+\.(?:md|sh|tsv|ts|mjs|yaml))")
PLAYBOOK_LINK = re.compile(r"(?<![\w-])playbooks/(?:(<[^<>\n]+>|[A-Za-z0-9_-]+)\.md|(?=\)))")
PLAYBOOK_PATH = re.compile(r"(?<![\w-])playbooks/")
UPSTREAM_PREFIX = re.compile(r"(?:pstack/skills/[\w-]+/|https?://\S*)$")
SUPPORT_DIRS = ("references", "templates", "scripts", "assets")
SKILL_MD = re.compile(r"^skills/([^/]+)/SKILL\.md$")
APPLY_WHEN = re.compile(r"""^(description:\s*["']?)Apply when""")
IMAGE_ALT = re.compile(r"(!\[[^\]]*\])")
MARKER = re.compile(r"^(<{7}|\|{7}|>{7})( |$)")  # a lone ======= is a Markdown setext underline
PORT_VERSION = re.compile(r'^version:\s*"([^"+]+)\+hermes\.([1-9][0-9]*)"\s*$', re.MULTILINE)
VERSION_LINE = re.compile(r'^version:\s*"?([^"\s]+)"?\s*$', re.MULTILINE)
# What the installed plugin loads. PORTING.md's "Port changes" bumps the version for any change to it.
SHIPPED = re.compile(r"^(?:plugin\.yaml|[^/]+\.py|(?:skills|automations|assets)/.+)$")
FIRST_PARENT = {"HEAD^", "HEAD^1", "HEAD~", "HEAD~1"}


def iter_md(dirs: list[Path]):
    for d in dirs:
        if d.exists():
            yield from sorted(p for p in d.rglob("*.md") if p.is_file())


def frontmatter_end(lines: list[str]) -> int:
    return lines.index("---", 1) if lines[0] == "---" and "---" in lines[1:] else 0


def parse_frontmatter(text: str) -> tuple[dict[str, str], str] | None:
    lines = text.split("\n")
    end = frontmatter_end(lines)
    if not end:
        return None
    fm: dict[str, str] = {}
    for line in lines[1:end]:
        m = re.match(r"^([A-Za-z_-]+):\s*(.*)$", line)
        if m:
            fm[m.group(1)] = m.group(2).strip()
    return fm, "\n".join(lines[end + 1:])


def in_contract_scope(rel: str) -> bool:
    return rel.endswith(".md") and rel.split("/", 1)[0] in SCAN_TOPS and rel not in VERBATIM


@functools.lru_cache(maxsize=None)
def skill_patterns(skills: frozenset[str]) -> tuple[re.Pattern[str], re.Pattern[str]]:
    names = "|".join(sorted(map(re.escape, skills), key=len, reverse=True))
    return re.compile(rf"(?<![\w./~:-])/({names})(?![\w/-])"), re.compile(rf"\(\*\*({names})\*\*\)")


def move_playbook_links(line: str) -> str:
    def moved(link: re.Match[str]) -> str:
        if UPSTREAM_PREFIX.search(line, 0, link.start()):
            return link.group(0)
        return f"references/playbook-{link.group(1)}.md" if link.group(1) else "references/"
    return PLAYBOOK_LINK.sub(moved, line)


def apply_contract(rel: str, text: str, skills: Iterable[str]) -> str:
    if not in_contract_scope(rel):
        return text
    lines = text.split("\n")
    fm_end = frontmatter_end(lines)
    skill_dir = SKILL_MD.match(rel)
    skills = frozenset(skills)
    slash, bold = skill_patterns(skills)
    out: list[str] = []
    for i, line in enumerate(lines):
        if 0 < i < fm_end:
            key = line.split(":", 1)[0]
            if key in FRONTMATTER_DROP:
                continue
            if key == "name" and skill_dir:
                line = "name: " + skill_dir.group(1)
            line = APPLY_WHEN.sub(r"\1Use when", line)
        if skills and KEEP_MARK not in line:
            if "/" in line:
                line = "".join(part if part.startswith("![") else slash.sub(lambda m: "/pstack:" + m.group(1), part)
                               for part in IMAGE_ALT.split(line))
            if "(**" in line:
                line = bold.sub(lambda m: "(`pstack:" + m.group(1) + "`)", line)
        if KEEP_MARK not in line:
            line = move_playbook_links(line)
        out.append(line)
    return "\n".join(out)


def first_change(rel: Path, old: str, new: str) -> str:
    a, b = old.split("\n"), new.split("\n")
    _, i, _, j, j_end = next(op for op in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
                             if op[0] != "equal")
    after = b[j].strip() if j < j_end else "(line removed)"
    return f"{rel}:{i + 1}: mechanical rule not applied: {a[i].strip()} -> {after}"


def conflict_markers() -> list[str]:
    findings: list[str] = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = sorted(d for d in dirnames if d not in (".git", "node_modules"))
        for name in sorted(filenames):
            path = Path(dirpath, name)
            try:
                data = path.read_bytes()
                if not any(marker in data for marker in (b"<<<<<<<", b"|||||||", b">>>>>>>")):
                    continue
                text = data.decode("utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            for lineno, line in enumerate(text.splitlines(), 1):
                if MARKER.match(line):
                    findings.append(f"{path.relative_to(ROOT)}:{lineno}: unresolved merge conflict marker")
    return findings


def match_port_version(yaml: str, upstream_version: str) -> re.Match[str] | None:
    m = PORT_VERSION.search(yaml)
    return m if m and m.group(1) == upstream_version else None


def pin_findings() -> list[str]:
    config = ROOT / CONFIG
    if not config.exists():
        return [f"{CONFIG}: missing; restore it from git"]
    try:
        components = json.loads(config.read_text(encoding="utf-8"))["components"]
        pins = {name: c["sha"][:7] for name, c in components.items()}
        versions = {name: c["version"] for name, c in components.items() if c.get("version_from")}
    except (ValueError, KeyError, TypeError, AttributeError) as err:
        return [f"{CONFIG}: unreadable ({err!r}); run python3 scripts/upstream.py check"]
    findings: list[str] = []
    yaml = (ROOT / PLUGIN_YAML).read_text(encoding="utf-8") if (ROOT / PLUGIN_YAML).exists() else ""
    for name, version in versions.items():
        if not match_port_version(yaml, version):
            findings.append(f'{PLUGIN_YAML}: version must be "{version}+hermes.<N>" with N >= 1, after {CONFIG}\'s {name} version')
    for path in [ROOT / "README.md", ROOT / "PORTING.md", *iter_md(SCAN_DIRS)]:
        rel = path.relative_to(ROOT)
        if rel.as_posix() in VERBATIM or not path.exists():
            continue
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            findings += [f"{rel}:{lineno}: restates the {name} pin {pin}; point at {CONFIG} instead"
                         for name, pin in pins.items() if pin in line and not MARKER.match(line)]
    return findings


def layout_findings() -> list[str]:
    return [f"{folder.relative_to(ROOT).as_posix()}/: Hermes serves a skill's supporting files only from references/, "
            "templates/, scripts/ and assets/; move the folder under one of them and map its upstream path in upstream.json"
            for folder in sorted(SKILLS.glob("*/*")) if folder.is_dir() and folder.name not in SUPPORT_DIRS]


def shipped_files():
    yield from (p for p in [ROOT / "README.md", ROOT / PLUGIN_YAML, *sorted(ROOT.glob("*.py"))] if p.is_file())
    for top in SCAN_DIRS:
        for dirpath, dirnames, filenames in os.walk(top):
            dirnames[:] = sorted(d for d in dirnames if d != "node_modules")
            yield from (Path(dirpath, name) for name in sorted(filenames))


def playbook_path_findings() -> list[str]:
    findings: list[str] = []
    for path in shipped_files():
        rel = path.relative_to(ROOT).as_posix()
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if rel in VERBATIM or "playbooks/" not in text:
            continue
        findings += [f"{rel}:{lineno}: names a playbooks/ path; a playbook lives at references/playbook-<title>.md"
                     for lineno, line in enumerate(text.splitlines(), 1) if KEEP_MARK not in line and PLAYBOOK_PATH.search(line)]
    return findings


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, check=check)


def version_of(yaml: str) -> str | None:
    m = VERSION_LINE.search(yaml)
    return m.group(1) if m else None


def pins(config: str) -> dict[str, str]:
    try:
        return {name: c["sha"] for name, c in json.loads(config)["components"].items()}
    except (ValueError, KeyError, TypeError, AttributeError):
        return {}


def first_commit(base: str) -> bool:
    """base names HEAD's parent and HEAD has none. A shallow clone also shows no parent, so it never counts."""
    return (base in FIRST_PARENT and git("rev-parse", "--is-shallow-repository", check=False).stdout.strip() == "false"
            and len(git("rev-list", "--parents", "-n", "1", "HEAD", check=False).stdout.split()) == 1)


def version_bump_findings(base: str) -> list[str]:
    try:
        fork = git("merge-base", base, "HEAD").stdout.strip()
        listed = git("diff", "--name-only", "--no-renames", "-z", fork).stdout + git(
            "ls-files", "--others", "--exclude-standard", "-z").stdout
    except subprocess.CalledProcessError as err:
        return [f"--base {base}: {err.stderr.strip() or 'git failed'}"]
    old = git("show", f"{fork}:{PLUGIN_YAML}", check=False)
    yaml = ROOT / PLUGIN_YAML
    version = version_of(yaml.read_text(encoding="utf-8")) if yaml.exists() else None
    shipped = sorted({path for path in listed.split("\0") if SHIPPED.match(path)})
    if not shipped or old.returncode or version != version_of(old.stdout):
        return []
    base_pins = pins(git("show", f"{fork}:{CONFIG}", check=False).stdout)
    config = (ROOT / CONFIG).read_bytes() if (ROOT / CONFIG).exists() else b""
    if any(base_pins.get(name, sha) != sha for name, sha in pins(config.decode("utf-8", "replace")).items()):
        sys.dont_write_bytecode = True
        import upstream
        try:
            synced = upstream.synced_paths(ROOT, base_pins, config)
        except upstream.Failure as err:
            return [f"--base {base}: {CONFIG} moves a pin, so the check reads upstream to tell the sync's files apart, "
                    f"and that failed: {err}"]
        shipped = [path for path in shipped if path not in synced]
        if not shipped:
            return []
    more = f" and {len(shipped) - 1} more file(s) the plugin loads" if len(shipped) > 1 else ""
    return [f"{PLUGIN_YAML}: version {version} is unchanged since {base}, but {shipped[0]}{more} changed; "
            f"bump the +hermes.<N> part and add its entry under \"Port changes\" in PORTING.md"]


def main() -> int:
    parser = argparse.ArgumentParser(description="Port lint for pstack-hermes.")
    parser.add_argument("--quiet", action="store_true", help="print only the summary line")
    parser.add_argument("--base", metavar="REV", help="also require a version bump for a shipped change since REV")
    args = parser.parse_args()
    quiet = args.quiet
    findings: list[str] = []
    skill_names = {p.parent.name for p in SKILLS.glob("*/SKILL.md")}
    user_invoked: set[str] = set()

    for path in iter_md(SCAN_DIRS):
        rel = path.relative_to(ROOT)
        if rel.as_posix() in VERBATIM:
            continue
        text = path.read_text(encoding="utf-8")
        fixed = apply_contract(rel.as_posix(), text, skill_names)
        if fixed != text:
            findings.append(first_change(rel, text, fixed))
        for lineno, line in enumerate(text.splitlines(), 1):
            for name in sorted({m.group(1) for pattern in NAMED_AS_SKILL for m in pattern.finditer(line)}
                               - skill_names - OUTSIDE_SKILLS):
                findings.append(f"{rel}:{lineno}: names {name} as a skill, but skills/{name}/ does not exist; "
                                f"name a Hermes tool or a pstack skill")
            if KEEP_MARK in line:
                continue
            for pattern, why in FORBIDDEN:
                if pattern not in KEPT_TERMS.get(rel.as_posix(), ()) and pattern.search(line):
                    findings.append(f"{rel}:{lineno}: {why}: {line.strip()[:140]}")
                    break
            for ref in SKILL_REF.findall(line):
                if ref not in skill_names:
                    findings.append(f"{rel}:{lineno}: unknown skill pstack:{ref}")

    for skill_md in sorted(SKILLS.glob("*/SKILL.md")):
        rel = skill_md.relative_to(ROOT)
        text = skill_md.read_text(encoding="utf-8")
        parsed = parse_frontmatter(text)
        if parsed is None:
            findings.append(f"{rel}: frontmatter must start at byte 0 and close with ---")
            continue
        fm, _ = parsed
        if "name" not in fm:
            findings.append(f"{rel}: frontmatter has no name; add name: {skill_md.parent.name}")
        desc = fm.get("description", "").strip().strip('"')
        if not desc:
            findings.append(f"{rel}: missing description")
        elif len(desc) > 320:
            findings.append(f"{rel}: description is {len(desc)} chars (keep it <= 320)")
        if desc.endswith(USER_INVOKED):
            user_invoked.add(skill_md.parent.name)
        # Relative links inside the skill dir must resolve.
        for md in [skill_md, *sorted(skill_md.parent.rglob("*.md"))]:
            body = FENCE.sub("", md.read_text(encoding="utf-8"))  # examples inside code fences are not links
            for link in REL_LINK.findall(body):
                link = link.rstrip(".")
                if not (skill_md.parent / link).exists() and not (md.parent / link).exists():
                    findings.append(f"{md.relative_to(ROOT)}: link {link} does not resolve inside {skill_md.parent.name}/")

    # PORTING.md's Frontmatter bullet is the source of truth for which skills are user-facing commands.
    porting = ROOT / "PORTING.md"
    m = USER_COMMANDS.search(porting.read_text(encoding="utf-8")) if porting.exists() else None
    listed = set(re.findall(r"`([a-z0-9-]+)`", m.group(1))) if m else set()
    if not listed:
        findings.append("PORTING.md: no user-facing command list found after 'the skill is a user-facing command'")
    else:
        for name in sorted(listed - user_invoked):
            findings.append(f"skills/{name}/SKILL.md: PORTING.md lists it as a user-facing command, but its description does not end with {USER_INVOKED!r}")
        for name in sorted(user_invoked - listed):
            findings.append(f"skills/{name}/SKILL.md: description ends with {USER_INVOKED!r}, but PORTING.md does not list it as a user-facing command")

    findings.extend(conflict_markers())
    findings.extend(pin_findings())
    findings.extend(layout_findings())
    findings.extend(playbook_path_findings())
    compared = f", plugin.yaml version compared with {args.base}" if args.base else ""
    if args.base and first_commit(args.base):
        compared = f", no {args.base} to compare plugin.yaml's version with: HEAD is the repository's first commit"
    elif args.base:
        findings.extend(version_bump_findings(args.base))
    findings = sorted(set(findings))
    if not quiet:
        for f in findings:
            print(f)
    print(f"check_port: {len(findings)} finding(s) across {len(skill_names)} skills{compared}")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
