#!/usr/bin/env python3
"""Keep the port in step with the upstream components pinned in upstream.json.

    python3 scripts/upstream.py sync  [--component NAME] [--to REV] [--dry-run]
    python3 scripts/upstream.py diff  [--component NAME] [GIT-DIFF-OPTIONS...] [-- PATHS...]
    python3 scripts/upstream.py check [--component NAME]

Exit status: 0 done, 1 hard error or check finding (nothing written), 2 usage, 3 sync staged with
conflicts to resolve. Needs git >= 2.40.
"""

from __future__ import annotations

import argparse
import enum
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path
from typing import AbstractSet, Dict, FrozenSet, Iterable, List, Mapping, NamedTuple, NoReturn, Optional, Sequence, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
# A scripts/__pycache__ written by this import would make the clean-tree check refuse the sync.
sys.dont_write_bytecode = True
import check_port  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
KEYS = ("remote", "subdir", "sha", "version", "version_from", "map", "exclude", "companions")
SHA = re.compile(r"[0-9a-f]{40}")
PLACEHOLDER = re.compile(r"\{([A-Za-z_]+)(\.\.\.)?\}")
GITHUB = re.compile(r"https://github\.com/([^/]+/[^/]+?)(?:\.git)?/?")
REGULAR = ("100644", "100755")
FORCED = ("-c", "merge.conflictStyle=zdiff3", "-c", "core.autocrlf=false")
FIXED_COMMIT_IDENTITY = {
    "GIT_AUTHOR_NAME": "upstream.py", "GIT_AUTHOR_EMAIL": "upstream.py@invalid", "GIT_AUTHOR_DATE": "1970-01-01T00:00:00Z",
    "GIT_COMMITTER_NAME": "upstream.py", "GIT_COMMITTER_EMAIL": "upstream.py@invalid", "GIT_COMMITTER_DATE": "1970-01-01T00:00:00Z",
}
NEXT_STEPS = """\
next: resolve each conflicted file (git status shows it unmerged) and git add it, then run
  python3 scripts/check_port.py
  python3 -m unittest discover -s tests
  python3 scripts/upstream.py check
  git commit --no-edit --cleanup=strip
The staged commit message is the report above. Discard the sync with git reset --hard."""


class TreeEntry(NamedTuple):
    mode: str
    oid: str


class PortFile(NamedTuple):
    mode: str
    data: bytes


EntryByUpstreamPath = Mapping[str, TreeEntry]
FileByPortPath = Mapping[str, PortFile]


class Failure(Exception):
    pass


def need(ok: bool, where: str, what: str) -> None:
    if not ok:
        raise Failure(f"{where}: {what}")


def is_repo_path(path: str) -> bool:
    # git refuses a .git segment in any case, since macOS and Windows fold case; update-index drops it without an error.
    return ("\\" not in path and "\0" not in path and not re.match(r"[A-Za-z]:", path)
            and all(part not in ("", ".", "..") and part.lower() != ".git" for part in path.split("/")))


@dataclass(frozen=True)
class Rule:
    where: str
    source: str
    targets: Tuple[str, ...]
    pattern: re.Pattern

    def apply(self, path: str) -> Tuple[str, ...]:
        m = self.pattern.fullmatch(path)
        if not m:
            return ()
        targets = tuple(PLACEHOLDER.sub(lambda p: m.group(p.group(1)), t) for t in self.targets)
        for target in targets:
            # A tree can carry an entry named "..", or a name with a backslash, that a placeholder captures.
            need(is_repo_path(target), self.where, f"upstream path {path!r} expands to target {target!r}, "
                                                   f"which must be a relative repository path with '/' separators")
        return targets


@dataclass(frozen=True)
class Component:
    name: str
    remote: str
    subdir: str
    sha: str
    version: Optional[str]
    version_from: Optional[str]
    rules: Tuple[Rule, ...]
    exclude: Tuple[str, ...]
    companions: Tuple[Tuple[str, Tuple[str, ...]], ...]

    def excludes(self, path: str) -> bool:
        return any(covers(entry, path) for entry in self.exclude)

    def port_paths(self, path: str) -> Tuple[str, ...]:
        if self.excludes(path):
            return ()
        hits = [(rule.source, targets) for rule in self.rules if (targets := rule.apply(path))]
        if len(hits) > 1:
            raise Failure(f"{check_port.CONFIG} {self.name}: map rules {hits[0][0]} and {hits[1][0]} both match {path}")
        if hits:
            return hits[0][1]
        need(is_repo_path(path), f"{check_port.CONFIG}: components.{self.name}",
             f"upstream path {path!r} matches no map rule, so it would land at the same path, which must be a relative "
             f"repository path with '/' separators; add it to exclude in {check_port.CONFIG}")
        return (path,)

    def to_json(self) -> dict:
        body = {"remote": self.remote, "subdir": self.subdir, "sha": self.sha, "version": self.version,
                "version_from": self.version_from,
                "map": {r.source: r.targets[0] if len(r.targets) == 1 else list(r.targets) for r in self.rules},
                "exclude": list(self.exclude), "companions": {k: list(v) for k, v in self.companions}}
        return {key: body[key] for key in KEYS if body[key] not in (None, {}, [])}


def covers(entry: str, path: str) -> bool:
    return path == entry or (entry.endswith("/") and path.startswith(entry))


def companions_of(c: Component, changed: AbstractSet[str]) -> Tuple[str, ...]:
    return tuple(sorted({p for key, paths in c.companions if any(covers(key, q) for q in changed) for p in paths}))


def parse_rule(where: str, source: str, target: str | List[str]) -> Rule:
    targets = (target,) if isinstance(target, str) else tuple(target)
    need(len(targets) > 0, where, "expected at least one target")
    need(len(set(targets)) == len(targets), where, "names a target twice")
    for path in targets:
        need(is_repo_path(path), where, f"target {path!r} must be a relative repository path with '/' separators")
    regex, groups, end = [], set(), 0
    for p in PLACEHOLDER.finditer(source):
        need(p.group(1) not in groups, where, f"placeholder {p.group(0)} appears twice in the source")
        regex += [re.escape(source[end:p.start()]), f"(?P<{p.group(1)}>{'.+' if p.group(2) else '[^/]+'})"]
        groups.add(p.group(1))
        end = p.end()
    for p in (p for t in targets for p in PLACEHOLDER.finditer(t)):
        need(p.group(0) in {q.group(0) for q in PLACEHOLDER.finditer(source)}, where,
             f"placeholder {p.group(0)} in the target is missing from the source")
    return Rule(where, source, targets, re.compile("".join(regex) + re.escape(source[end:])))


def parse_component(name: str, body: object) -> Component:
    at = f"{check_port.CONFIG}: components.{name}"
    need(isinstance(body, dict), at, "expected an object")
    for key in body:
        need(key in KEYS, f"{at}.{key}", "unknown key")
    for key in ("remote", "subdir", "sha"):
        need(isinstance(body.get(key), str), f"{at}.{key}", "expected a string")
    need(SHA.fullmatch(body["sha"]) is not None, f"{at}.sha", f"expected a full 40-hex SHA, got {body['sha']!r}")
    need(re.fullmatch(r"[^/]+(/[^/]+)*", body["subdir"]) is not None, f"{at}.subdir", "expected a relative directory")
    for key in ("version", "version_from"):
        need(isinstance(body.get(key, ""), str), f"{at}.{key}", "expected a string")
    need(("version" in body) == ("version_from" in body), at, "version and version_from go together")
    rules, exclude, companions = body.get("map", {}), body.get("exclude", []), body.get("companions", {})
    need(isinstance(rules, dict) and all(isinstance(v, str) or (isinstance(v, list) and all(isinstance(t, str) for t in v))
                                         for v in rules.values()),
         f"{at}.map", "expected an object of strings or string lists")
    need(isinstance(exclude, list) and all(isinstance(v, str) for v in exclude), f"{at}.exclude", "expected a list of strings")
    need(isinstance(companions, dict) and all(isinstance(v, list) and all(isinstance(s, str) for s in v)
                                              for v in companions.values()),
         f"{at}.companions", "expected an object of string lists")
    return Component(name, body["remote"], body["subdir"], body["sha"], body.get("version"), body.get("version_from"),
                     tuple(parse_rule(f"{at}.map[{s!r}]", s, t) for s, t in rules.items()), tuple(exclude),
                     tuple((k, tuple(v)) for k, v in companions.items()))


def dumps(components: Mapping[str, Component]) -> str:
    return json.dumps({"components": {n: c.to_json() for n, c in components.items()}}, indent=2) + "\n"


def parse_config(data: bytes) -> Dict[str, Component]:
    try:
        raw = json.loads(data.decode("utf-8"))
    except ValueError as err:
        raise Failure(f"{check_port.CONFIG}: not valid JSON ({err})") from None
    need(isinstance(raw, dict) and list(raw) == ["components"] and isinstance(raw["components"], dict)
         and len(raw["components"]) > 0, check_port.CONFIG, 'expected {"components": {"<name>": {...}}}')
    components = {name: parse_component(name, body) for name, body in raw["components"].items()}
    versioned = [c.name for c in components.values() if c.version_from]
    need(len(versioned) < 2, check_port.CONFIG, f"only one component may set version_from, found {', '.join(versioned)}")
    return components


@dataclass(frozen=True)
class DerivedUpstream:
    files: FileByPortPath
    upstream_path_by_port: Mapping[str, str]
    version: Optional[str]
    user_invoked_skill_dirs: FrozenSet[str]


def skill_dirs(paths: Iterable[str]) -> FrozenSet[str]:
    return frozenset(m.group(1) for p in paths if (m := check_port.SKILL_MD.match(p)))


def pinned_skill_dirs(git: Git, components: Mapping[str, Component]) -> Dict[str, FrozenSet[str]]:
    return {c.name: skill_dirs(p for path in git.upstream_tree(c, c.sha) for p in c.port_paths(path)) for c in components.values()}


def derive(c: Component, tree: EntryByUpstreamPath, blobs: Mapping[str, bytes], pinned_skills: Mapping[str, FrozenSet[str]]) -> DerivedUpstream:
    sources: Dict[str, str] = {}
    for path, entry in sorted(tree.items()):
        ports = c.port_paths(path)
        need(not ports or entry.mode in REGULAR, f"{c.subdir}/{path}", f"upstream has a symlink or submodule (mode {entry.mode}) "
                                                                       f"in a carried path; port it by hand and add it to exclude in {check_port.CONFIG}")
        for port in ports:
            need(port not in (check_port.CONFIG, check_port.PLUGIN_YAML), f"{c.subdir}/{path}", f"maps onto {port}, which the sync writes itself")
            need(port not in sources, f"{c.subdir}/{path}", f"maps onto {port}, as {c.subdir}/{sources.get(port)} does")
            sources[port] = path
    skills = skill_dirs(sources).union(*(dirs for name, dirs in pinned_skills.items() if name != c.name))
    files: Dict[str, PortFile] = {}
    user_invoked = set()
    for port, path in sources.items():
        entry = tree[path]
        data = blobs[entry.oid]
        if check_port.in_contract_scope(port):
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                raise Failure(f"{c.subdir}/{path}: not UTF-8, so the contract's rules cannot apply") from None
            frontmatter = check_port.parse_frontmatter(text)
            if (skill := check_port.SKILL_MD.match(port)) and frontmatter and frontmatter[0].get("disable-model-invocation") == "true":
                user_invoked.add(skill.group(1))
            data = check_port.apply_contract(port, text, skills).encode("utf-8")
        files[port] = PortFile(entry.mode, data)
    return DerivedUpstream(files, sources, manifest_version(c, tree, blobs), frozenset(user_invoked))


def manifest_version(c: Component, tree: EntryByUpstreamPath, blobs: Mapping[str, bytes]) -> Optional[str]:
    if c.version_from is None:
        return None
    try:
        version = json.loads(blobs[tree[c.version_from].oid])["version"]
    except (KeyError, ValueError, TypeError):
        version = None
    need(isinstance(version, str), f"{c.subdir}/{c.version_from}", 'needs a string "version" for version_from')
    return version


class Outcome(enum.Enum):
    UPDATED = "updated, the port had upstream's text"
    MERGED = "merged, port edits kept"
    ADDED = "added"
    RENAMED = "renamed"
    DELETED = "deleted"
    CONFLICT = "conflicts, resolve before committing"


class Conflict(enum.Enum):
    BOTH_EDITED = "both edited"
    DELETED_UPSTREAM = "deleted upstream, edited here"
    EDITED_UPSTREAM = "edited upstream, deleted here"
    ADDED_BOTH = "added upstream and here"
    OTHER = "see git status"


# Index stages: 1 base, 2 the port (HEAD), 3 upstream.
CONFLICT_STAGES = {
    frozenset({1, 2, 3}): Conflict.BOTH_EDITED,
    frozenset({1, 2}): Conflict.DELETED_UPSTREAM,
    frozenset({1, 3}): Conflict.EDITED_UPSTREAM,
    frozenset({2, 3}): Conflict.ADDED_BOTH,
}
STATUS_OUTCOME = {"A": Outcome.ADDED, "D": Outcome.DELETED, "R": Outcome.RENAMED}


@dataclass(frozen=True)
class Result:
    path: str
    outcome: Outcome
    old_path: Optional[str] = None
    conflict: Optional[Conflict] = None
    hunks: int = 0


class Change(NamedTuple):
    status: str
    path: str
    old_path: Optional[str]


def classify(changes: Sequence[Change], unmerged: Mapping[str, FrozenSet[int]], hunks: Mapping[str, int],
             head: Mapping[str, str], base: Mapping[str, str]) -> List[Result]:
    results = [Result(path, Outcome.CONFLICT, conflict=CONFLICT_STAGES.get(stages, Conflict.OTHER), hunks=hunks[path])
               for path, stages in sorted(unmerged.items())]
    for status, path, old in changes:
        if path in unmerged or old in unmerged or path in (check_port.CONFIG, check_port.PLUGIN_YAML):
            continue
        content = Outcome.UPDATED if head.get(path) == base.get(path) else Outcome.MERGED
        results.append(Result(path, STATUS_OUTCOME.get(status, content), old))
    return results


def count_hunks(data: bytes) -> int:
    return sum(1 for line in data.split(b"\n") if line.startswith(b"<<<<<<< "))


class NewSkill(NamedTuple):
    dir: str
    user_invoked: bool


@dataclass(frozen=True)
class Plan:
    component: Component
    target: str
    version: Optional[str]
    plugin_yaml_before: Optional[str]
    plugin_yaml_after: Optional[str]
    results: Tuple[Result, ...]
    excluded_changes: Tuple[str, ...]
    new_skills: Tuple[NewSkill, ...]
    companions: Tuple[str, ...]


def plural(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


def at(sha: str, version: Optional[str]) -> str:
    return f"{sha[:7]} ({version})" if version else sha[:7]


def sync_report(plan: Plan) -> str:
    c = plan.component
    head = [f"chore(upstream): sync {c.name} {at(c.sha, c.version)} -> {at(plan.target, plan.version)}", "",
            f"source: {c.remote} {c.subdir}/ at {plan.target}"]
    if github := GITHUB.fullmatch(c.remote):
        head.append(f"compare: https://github.com/{github.group(1)}/compare/{c.sha}...{plan.target}")
    before, after = plan.plugin_yaml_before, plan.plugin_yaml_after
    if before:
        head.append(f"{check_port.PLUGIN_YAML}: {before} -> {after}" if before != after
                    else f"{check_port.PLUGIN_YAML}: {before}, upstream version unchanged")
    body: List[str] = []
    for outcome in Outcome:
        group = [r for r in plan.results if r.outcome is outcome]
        if outcome is Outcome.CONFLICT and group:
            body.append(f"{outcome.value}: {plural(len(group), 'file')}, {plural(sum(r.hunks for r in group), 'hunk')}")
            body += [f"  {r.path}: {r.conflict.value}" + (f", {plural(r.hunks, 'hunk')}" if r.hunks else "") for r in group]
        elif group:
            body.append(f"{outcome.value}: {len(group)}")
            body += [f"  {r.old_path} -> {r.path}" if r.old_path else f"  {r.path}" for r in group]
    if plan.excluded_changes:
        body += [f"skipped, excluded in {check_port.CONFIG}: {len(plan.excluded_changes)}", *(f"  {p}" for p in plan.excluded_changes)]
    if plan.new_skills:
        body.append(f"new skills, write each one's Hermes description and place it in PORTING.md: {len(plan.new_skills)}")
        body += [f"  {s.dir}: {'user-invoked' if s.user_invoked else 'model-invoked'} upstream" for s in plan.new_skills]
    if plan.companions:
        body += [f"companions to review: {len(plan.companions)}", *(f"  {p}" for p in plan.companions)]
    return "\n".join([*head, "", *(body or ["no carried file changed."])]) + "\n"


def records(out: bytes) -> List[Tuple[List[str], str]]:
    """git's NUL-terminated `<meta>\\t<path>` records (ls-tree, ls-files -s or -u, merge-tree) as (meta fields, path)."""
    return [(meta.decode().split(), path.decode()) for meta, path in (r.split(b"\t", 1) for r in out.split(b"\0") if r)]


def stage_sets(out: bytes) -> Dict[str, FrozenSet[int]]:
    """`<mode> <id> <stage>\\t<path>` records, from merge-tree or `ls-files -u`, as path -> stages."""
    stages: Dict[str, set] = {}
    for meta, path in records(out):
        stages.setdefault(path, set()).add(int(meta[2]))
    return {p: frozenset(s) for p, s in stages.items()}


class Git:
    def __init__(self, root: Path) -> None:
        self.root = root
        version = self.run("version").stdout.decode().strip()
        m = re.search(r"(\d+)\.(\d+)", version)
        need(m is not None and (int(m.group(1)), int(m.group(2))) >= (2, 40), "upstream.py",
             f"needs git >= 2.40 for merge-tree --merge-base, found {version}")
        common = self.run("rev-parse", "--path-format=absolute", "--git-common-dir").stdout.decode().strip()
        self.cache = Path(common) / "upstream-cache.git"

    def run(self, *args: str, input: Optional[bytes] = None, env: Optional[Mapping[str, str]] = None,
            ok: Tuple[int, ...] = (0,), cache: bool = False) -> subprocess.CompletedProcess:
        where = ["--git-dir", str(self.cache)] if cache else ["-C", str(self.root)]
        proc = subprocess.run(["git", *where, *args], input=input, capture_output=True,
                              env={**os.environ, **env} if env else None)
        if proc.returncode not in ok:
            raise Failure(f"git {' '.join(args)} exited {proc.returncode}: {proc.stderr.decode(errors='replace').strip()}")
        return proc

    def exec(self, *args: str) -> NoReturn:
        os.execvp("git", ["git", "-C", str(self.root), *args])

    def resolve(self, remote: str, rev: str) -> str:
        if SHA.fullmatch(rev):
            return rev
        refs = self.run("ls-remote", remote, rev).stdout.decode().splitlines()
        need(len(refs) == 1, f"--to {rev}", f"{remote} has {len(refs)} matching refs; pass one ref or a full SHA")
        return refs[0].split("\t")[0]

    def upstream_tree(self, c: Component, sha: str) -> Dict[str, TreeEntry]:
        try:
            import fcntl
        except ImportError:
            raise Failure("upstream cache locking requires Python's fcntl module") from None
        lock = self.cache.with_suffix(".lock")
        try:
            with lock.open("a") as fd:
                # Shallow fetches share Git's shallow.lock even when they fetch different pins.
                fcntl.flock(fd, fcntl.LOCK_EX)
                if not self.cache.exists():
                    self.run("init", "--bare", "-q", str(self.cache))
                if self.run("cat-file", "-e", f"{sha}^{{commit}}", ok=(0, 1, 128), cache=True).returncode:
                    self.run("fetch", "--depth=1", "--no-tags", "--no-write-fetch-head", c.remote,
                             f"+{sha}:refs/upstream/{sha}", cache=True)
        except OSError as err:
            raise Failure(f"{self.cache}: {err}") from None
        tree = {path[len(c.subdir) + 1:]: TreeEntry(meta[0], meta[2])
                for meta, path in records(self.run("ls-tree", "-r", "-z", sha, "--", c.subdir, cache=True).stdout)}
        need(bool(tree), c.remote, f"has no {c.subdir}/ at {sha}")
        return tree

    def upstream(self, c: Component, sha: str) -> Tuple[Dict[str, TreeEntry], Dict[str, bytes]]:
        tree = self.upstream_tree(c, sha)
        oids = sorted({entry.oid for entry in tree.values() if entry.mode in REGULAR})
        out = self.run("cat-file", "--batch", input="".join(f"{o}\n" for o in oids).encode(), cache=True).stdout
        blobs, pos = {}, 0
        for oid in oids:
            header = out.index(b"\n", pos)
            fields = out[pos:header].split()
            need(len(fields) == 3, str(self.cache), f"has no object {oid}; delete it and rerun")
            blobs[oid] = out[header + 1:header + 1 + int(fields[2])]
            pos = header + 2 + int(fields[2])
        return tree, blobs

    def tree_ids(self, rev: str) -> Dict[str, str]:
        return {path: meta[2] for meta, path in records(self.run("ls-tree", "-r", "-z", rev).stdout)}

    def index_ids(self) -> Dict[str, str]:
        return {path: meta[1] for meta, path in records(self.run("ls-files", "-s", "-z").stdout)}

    def head_blob(self, path: str) -> Optional[bytes]:
        proc = self.run("cat-file", "blob", f"HEAD:{path}", ok=(0, 128))
        return None if proc.returncode else proc.stdout

    def blob_ids(self, files: FileByPortPath, write: bool = False) -> Dict[str, str]:
        paths = sorted(files)
        with tempfile.TemporaryDirectory() as tmp:
            for i, path in enumerate(paths):
                Path(tmp, str(i)).write_bytes(files[path].data)
            stdin = "".join(f"{Path(tmp, str(i))}\n" for i in range(len(paths))).encode()
            out = self.run("hash-object", *(["-w"] if write else []), "--no-filters", "--stdin-paths", input=stdin).stdout
        return dict(zip(paths, out.decode().split()))

    def write_tree(self, files: FileByPortPath) -> Tuple[str, Dict[str, str]]:
        ids = self.blob_ids(files, write=True)
        with tempfile.TemporaryDirectory() as tmp:
            env = {"GIT_INDEX_FILE": str(Path(tmp, "index"))}
            info = "".join(f"{files[p].mode} {ids[p]}\t{p}\0" for p in sorted(files)).encode()
            self.run("update-index", "-z", "--index-info", input=info, env=env)
            return self.run("write-tree", env=env).stdout.decode().strip(), ids

    def commit_tree(self, tree: str, parent: Optional[str], message: str) -> str:
        parents = ("-p", parent) if parent else ()
        return self.run("commit-tree", "--no-gpg-sign", tree, *parents, input=message.encode(),
                        env=FIXED_COMMIT_IDENTITY).stdout.decode().strip()

    def changes(self, base: str, theirs: str) -> List[Change]:
        fields = [f.decode() for f in self.run("diff-tree", "-r", "-M", "-z", "--name-status", base, theirs).stdout.split(b"\0")]
        found, i = [], 0
        while i < len(fields) - 1:
            if fields[i][0] == "R":
                found.append(Change("R", fields[i + 2], fields[i + 1]))
                i += 3
            else:
                found.append(Change(fields[i][0], fields[i + 1], None))
                i += 2
        return found

    def plan_merge(self, base: str, theirs: str) -> Tuple[Dict[str, FrozenSet[int]], Dict[str, int]]:
        proc = self.run(*FORCED, "merge-tree", "--write-tree", "-z", "--no-messages", f"--merge-base={base}", "HEAD", theirs, ok=(0, 1))
        tree, _, conflicted = proc.stdout.partition(b"\0")
        stages = stage_sets(conflicted)
        hunks = {p: count_hunks(self.run("cat-file", "-p", f"{tree.decode()}:{p}", ok=(0, 128)).stdout) for p in stages}
        return stages, hunks

    def cherry_pick(self, theirs: str) -> Dict[str, FrozenSet[int]]:
        proc = self.run(*FORCED, "cherry-pick", "--no-commit", theirs, ok=(0, 1))
        unmerged = stage_sets(self.run("ls-files", "-u", "-z").stdout)
        need(proc.returncode == 0 or bool(unmerged), "git cherry-pick", proc.stderr.decode(errors="replace").strip())
        return unmerged

    def refuse_to_write(self) -> None:
        names = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply")
        paths = self.run("rev-parse", *(a for n in names for a in ("--git-path", n))).stdout.decode().splitlines()
        for name, path in zip(names, paths):
            need(not (self.root / path).exists(), "sync", f"{name} exists, so a merge, cherry-pick, revert, or rebase is in "
                                                         f"progress; finish or abort it first")
        need(not self.run("status", "--porcelain", "--untracked-files=all", env={"GIT_OPTIONAL_LOCKS": "0"}).stdout, "sync",
             "the working tree has changes; commit or stash them first (git reset --hard discards a staged sync)")


def cmd_sync(git: Git, components: Mapping[str, Component], c: Component, head_config: bytes, to: str, dry_run: bool) -> int:
    if not dry_run:
        git.refuse_to_write()
    target = git.resolve(c.remote, to)
    if target == c.sha:
        print(f"{c.name}: already at {at(c.sha, c.version)}; nothing to sync.")
        return 0
    old_tree, old_blobs = git.upstream(c, c.sha)
    new_tree, new_blobs = git.upstream(c, target)
    pinned_skills = pinned_skill_dirs(git, components)
    old, new = derive(c, old_tree, old_blobs, pinned_skills), derive(c, new_tree, new_blobs, pinned_skills)
    new_config = dumps({**components, c.name: replace(c, sha=target, version=new.version)})
    base_owned = {check_port.CONFIG: PortFile("100644", head_config)}
    theirs_owned = {check_port.CONFIG: PortFile("100644", new_config.encode())}
    before = after = None
    if c.version_from:
        yaml = (git.head_blob(check_port.PLUGIN_YAML) or b"").decode("utf-8")
        m = check_port.match_port_version(yaml, c.version)
        need(m is not None, check_port.PLUGIN_YAML,
             f'version must be "{c.version}+hermes.<N>" to match {check_port.CONFIG}; run python3 scripts/check_port.py')
        before = f"{m.group(1)}+hermes.{m.group(2)}"
        after = before if new.version == c.version else f"{new.version}+hermes.1"
        base_owned[check_port.PLUGIN_YAML] = PortFile("100644", yaml.encode())
        theirs_owned[check_port.PLUGIN_YAML] = PortFile("100644", (yaml[:m.start(1)] + after + yaml[m.end(2):]).encode())
    base_tree, base_ids = git.write_tree({**old.files, **base_owned})
    base = git.commit_tree(base_tree, None, f"{c.name} at {c.sha}, derived\n")
    theirs_tree, _ = git.write_tree({**new.files, **theirs_owned})
    planned, hunks = git.plan_merge(base, git.commit_tree(theirs_tree, base, f"{c.name} at {target}, derived\n"))
    head = git.tree_ids("HEAD")
    results = tuple(classify(git.changes(base, theirs_tree), planned, hunks, head, base_ids))
    changed = {r.path for r in results} | {r.old_path for r in results if r.old_path}
    excluded_changes = tuple(sorted(p for p in set(old_tree) | set(new_tree) if c.excludes(p) and old_tree.get(p) != new_tree.get(p)))
    new_skills = tuple(NewSkill(d, d in new.user_invoked_skill_dirs) for d in sorted(skill_dirs(new.files) - skill_dirs(head)))
    companions = companions_of(c, changed)
    report = sync_report(Plan(component=c, target=target, version=new.version, plugin_yaml_before=before, plugin_yaml_after=after,
                              results=results, excluded_changes=excluded_changes, new_skills=new_skills, companions=companions))
    if dry_run:
        print(report + "\ndry run: nothing written.")
        return 0
    git.refuse_to_write()
    staged = git.cherry_pick(git.commit_tree(theirs_tree, base, report))
    print(report)
    if set(staged) != set(planned):
        print(f"warning: the plan expected conflicts in {sorted(planned)}, git staged {sorted(staged)}; git status is the truth.\n")
    print(NEXT_STEPS)
    return 3 if staged else 0


def synced_paths(root: Path, base_pins: Mapping[str, str], config: bytes) -> FrozenSet[str]:
    """The port paths that syncs from base_pins to config's pins change or ask the operator to review: each carried
    file whose derived text differs between the two pins, and its companions. A component keeps config's map, as a
    sync does. check_port.py reads this to let a sync keep plugin.yaml's version."""
    components = parse_config(config)
    moved = [c for c in components.values() if base_pins.get(c.name, c.sha) != c.sha]
    if not moved:
        return frozenset()
    git = Git(root)
    pinned_skills = pinned_skill_dirs(git, {n: replace(c, sha=base_pins.get(n, c.sha)) for n, c in components.items()})
    paths: set[str] = set()
    for c in moved:
        old, new = (derive(c, *git.upstream(c, sha), pinned_skills).files for sha in (base_pins[c.name], c.sha))
        changed = {p for p in old.keys() | new.keys() if old.get(p) != new.get(p)}
        paths |= changed | set(companions_of(c, changed))
    return frozenset(paths)


def cmd_diff(git: Git, components: Mapping[str, Component], c: Component, options: Sequence[str], paths: Sequence[str]) -> NoReturn:
    derived = derive(c, *git.upstream(c, c.sha), pinned_skill_dirs(git, components))
    tree, _ = git.write_tree(derived.files)
    for path in paths:
        if (source := derived.upstream_path_by_port.get(path, path)) != path:
            print(f"{path} <- {c.subdir}/{source} @ {c.sha[:7]}", file=sys.stderr, flush=True)
    git.exec("diff", *options, tree, "--", *(paths or sorted(derived.files)))


def cmd_check(git: Git, components: Mapping[str, Component], selected: Sequence[Component]) -> int:
    index = git.index_ids()
    findings: List[str] = []
    carried: Dict[str, List[str]] = {}
    ownership: List[str] = []
    pinned_skills = pinned_skill_dirs(git, components)
    for c in selected:
        tree, blobs = git.upstream(c, c.sha)
        derived = derive(c, tree, blobs, pinned_skills)
        sources = derived.upstream_path_by_port
        ids = git.blob_ids(derived.files)
        findings += [f"{port}: upstream carries {c.subdir}/{src} at the pin; restore it, or add {src} to exclude in {check_port.CONFIG}"
                     for port, src in sorted(sources.items()) if port not in index]
        unused = [r.source for r in c.rules if not any(r.apply(p) for p in sources.values())]
        unused += [e for e in c.exclude if not any(covers(e, p) for p in tree)]
        findings += [f"{check_port.CONFIG} {c.name}: {entry} matches nothing at the pin; delete it" for entry in unused]
        findings += [f"{v}: differs from {c.subdir}/{sources[v]} at the pin, and check_port.py skips it; restore upstream's bytes"
                     for v in sorted(check_port.VERBATIM) if v in ids and v in index and index[v] != ids[v]]
        copies = Counter(sources.values())
        findings += [f"{port}: differs from {c.subdir}/{src} at the pin, which the map sends to {copies[src]} paths that "
                     f"must stay copies; restore upstream's bytes"
                     for port, src in sorted(sources.items()) if copies[src] > 1 and port in index and index[port] != ids[port]]
        if c.version_from and derived.version != c.version:
            findings.append(f"{check_port.CONFIG} {c.name}: version is {c.version}, but {c.subdir}/{c.version_from} says "
                            f"{derived.version} at the pin")
        for key, paths in c.companions:
            findings += [f"{check_port.CONFIG} {c.name}: companion {p} of {key} is not in the port" for p in paths if p not in index]
            findings += [f"{check_port.CONFIG} {c.name}: companion {p} of {key} is carried from upstream" for p in paths if p in derived.files]
        for port in derived.files:
            carried.setdefault(port, []).append(c.name)
        same = sum(1 for p in derived.files if index.get(p) == ids[p])
        edited = sum(1 for p in derived.files if p in index) - same
        ownership.append(f"{c.name} @ {at(c.sha, c.version)}: {len(derived.files)} carried, {same} as upstream wrote them, "
                         f"{edited} with port edits (scripts/upstream.py diff --component {c.name} --stat), "
                         f"{sum(1 for p in tree if c.excludes(p))} excluded")
    findings += [f"{port}: carried by {' and '.join(names)}" for port, names in sorted(carried.items()) if len(names) > 1]
    if len(selected) == len(components):
        findings += [f"{v}: listed in check_port.VERBATIM, but no component carries it" for v in sorted(check_port.VERBATIM) if v not in carried]
    for finding in findings:
        print(finding)
    port_only = sum(1 for p in index if p not in carried)
    for line in ownership:
        print(f"{line}, {port_only} port-only")
    print(f"upstream check: {plural(len(findings), 'finding')}")
    return 1 if findings else 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(prog="upstream.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    sync = commands.add_parser("sync", help="stage upstream's changes since the pin onto HEAD")
    sync.add_argument("--component")
    sync.add_argument("--to", default="HEAD", help="upstream ref or full SHA (default: upstream's default branch)")
    sync.add_argument("--dry-run", action="store_true", help="print the report and write nothing")
    commands.add_parser("diff", help="git diff of the port against upstream at the pin, mechanical rules applied").add_argument("--component")
    commands.add_parser("check", help="verify the port against upstream at the pin").add_argument("--component")
    cut = argv.index("--") if "--" in argv else len(argv)
    args, options = parser.parse_known_args(argv[:cut]) if argv[:1] == ["diff"] else (parser.parse_args(argv), [])
    paths = argv[cut + 1:]

    def select_component(components: Mapping[str, Component], name: Optional[str]) -> Component:
        if name is None and len(components) > 1:
            parser.error(f"{check_port.CONFIG} declares {', '.join(components)}; pass --component")
        if name is not None and name not in components:
            parser.error(f"--component {name}: {check_port.CONFIG} declares {', '.join(components)}")
        return components[name] if name else next(iter(components.values()))

    try:
        git = Git(ROOT)
        if args.command == "sync":
            config = git.head_blob(check_port.CONFIG)
            need(config is not None, check_port.CONFIG, "not in HEAD; commit it first")
            components = parse_config(config)
            return cmd_sync(git, components, select_component(components, args.component), config, args.to, args.dry_run)
        try:
            components = parse_config((ROOT / check_port.CONFIG).read_bytes())
        except OSError as err:
            raise Failure(f"{check_port.CONFIG}: {err.strerror}") from None
        if args.command == "diff":
            cmd_diff(git, components, select_component(components, args.component), options, paths)
        selected = [select_component(components, args.component)] if args.component else list(components.values())
        return cmd_check(git, components, selected)
    except Failure as err:
        print(f"upstream.py: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
