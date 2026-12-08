"""pstack_skills: an editable copy of pstack's skills in one Hermes profile.

Hermes serves plugin skills read-only, and skill_manage finds a skill only in a real directory under a skills root,
so the copy is a real directory at <home>/skills/pstack/, which skill_manage edits as pstack/<name>.
"""

from __future__ import annotations

import contextlib
import enum
import errno
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Collection, Dict, Iterator, List, Literal, Mapping, Optional, Set, Tuple

try:
    import fcntl
except ImportError:  # Windows: the lock is a no-op
    fcntl = None

MARKER = ".pstack-edition"
SKIPPED = ("node_modules", "__pycache__")
Tree = Mapping[str, bytes]
Merge3 = Callable[[bytes, bytes, bytes], Optional[bytes]]
KindOf = Callable[[str], Optional[str]]
_NAME = re.compile(r"""^name:\s*["']?([^"'\n]+?)["']?\s*$""", re.MULTILINE)


class SkillsError(Exception):
    pass


class Mode(enum.Enum):
    PLUGIN = "plugin"
    EDITABLE = "editable"
    PARKED = "parked"
    CONFLICT = "conflict"


@dataclass(frozen=True)
class Slot:
    path: Path
    kind: Literal["absent", "edition", "foreign"]
    what: str = ""
    skills: int = 0


_MODES = {("absent", "absent"): Mode.PLUGIN, ("edition", "absent"): Mode.EDITABLE,
          ("absent", "edition"): Mode.PARKED}


@dataclass(frozen=True)
class State:
    live: Slot
    saved: Slot
    plugin_version: str
    base_version: str

    @property
    def mode(self) -> Mode:
        return _MODES.get((self.live.kind, self.saved.kind), Mode.CONFLICT)

    @property
    def serves_copy(self) -> bool:
        return self.live.kind == "edition"

    @property
    def stale(self) -> bool:
        return self.base_version != self.plugin_version

    @property
    def conflict(self) -> Tuple[str, str]:
        foreign = next((s for s in (self.live, self.saved) if s.kind == "foreign"), None)
        if foreign:
            return (f"{foreign.path} is {foreign.what}, not a pstack edition",
                    "move it aside (pstack never moves or deletes what it did not create), "
                    "then run hermes pstack skills again")
        return (f"both {self.live.path} and {self.saved.path} hold a pstack edition",
                f"move one of them aside, then run hermes pstack skills again (new sessions use {self.live.path})")


@dataclass(frozen=True)
class Drift:
    edited: Tuple[str, ...] = ()
    added: Tuple[str, ...] = ()
    deleted: Tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.edited or self.added or self.deleted)


class Action(enum.Enum):
    TAKE = "take"
    MERGE = "merge"
    KEEP = "keep"
    MATCH = "match"


@dataclass(frozen=True)
class Step:
    path: str
    action: Action
    data: Optional[bytes] = None


@dataclass(frozen=True)
class Synced:
    old: str
    new: str
    updated: Tuple[str, ...] = ()
    merged: Tuple[str, ...] = ()
    kept: Tuple[str, ...] = ()
    raced: Tuple[str, ...] = ()
    resolved: Tuple[str, ...] = ()
    up_to_date: bool = False

    @property
    def wrote(self) -> bool:
        """Whether the copy or its version changed, which is all a running gateway can see."""
        return bool(self.updated or self.merged) or self.old != self.new


def git_merge3(base: bytes, ours: bytes, theirs: bytes) -> Optional[bytes]:
    """`git merge-file -p` on three temp files. None on a conflict, a non-UTF-8 input, or no git."""
    try:
        for data in (base, ours, theirs):
            data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    with tempfile.TemporaryDirectory(prefix="pstack-merge-") as tmp:
        paths = []
        for name, data in (("ours", ours), ("base", base), ("theirs", theirs)):
            (Path(tmp) / name).write_bytes(data)
            paths.append(name)
        try:
            done = subprocess.run(["git", "merge-file", "-p", *paths], cwd=tmp, capture_output=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            return None
    return done.stdout if done.returncode == 0 else None


@dataclass(frozen=True)
class SkillStore:
    home: Path
    plugin_skills: Path
    plugin_version: str

    @property
    def live(self) -> Path:
        return self.home / "skills" / "pstack"

    @property
    def state_dir(self) -> Path:
        """Outside every Hermes skills root, so Hermes never indexes the base or the parked copy as skills."""
        return self.home / "pstack" / "skills"

    @property
    def base(self) -> Path:
        return self.state_dir / "base"

    @property
    def saved(self) -> Path:
        return self.state_dir / "saved"

    def state(self) -> State:
        return State(_slot(self.live), _slot(self.saved), self.plugin_version,
                     _base_version(self.state_dir / "base.json"))

    def drift(self) -> Drift:
        st = self.state()
        root = next((s.path for s in (st.live, st.saved) if s.kind == "edition"), None)
        return _drift(_read_tree(self.base), _read_tree(root)) if root else Drift()

    def collisions(self) -> List[Tuple[str, Path]]:
        """skill_view refuses a bare name two skills in one tier share, and skill_manage edits the first directory it
        finds with that name; pstack/<name> stays exact for both."""
        names = set(_skill_names(self.live))
        if not names:
            return []
        root, found = self.home / "skills", set()
        seen = {os.path.realpath(self.live)}
        for dirpath, dirnames, filenames in os.walk(root, followlinks=True):
            here = Path(dirpath)
            dirnames[:] = [d for d in dirnames if not _skipped(d) and os.path.realpath(here / d) not in seen]
            seen.update(os.path.realpath(here / d) for d in dirnames)
            if here != root and "SKILL.md" in filenames:
                found.update((name, here) for name in {here.name, _frontmatter_name(here / "SKILL.md")} & names)
        return sorted(found)

    def on(self) -> bool:
        return self._switch({Mode.EDITABLE},
                            {Mode.PLUGIN: self._seed, Mode.PARKED: lambda: _move(self.saved, self.live)})

    def off(self) -> bool:
        return self._switch({Mode.PLUGIN, Mode.PARKED}, {Mode.EDITABLE: lambda: _move(self.live, self.saved)})

    def sync(self, merge: Merge3 = git_merge3, resolved: Collection[str] = ()) -> Synced:
        """A kept path leaves its base at the plugin tree the copy last matched, so every sync reports it again
        until the copy can take the plugin's change, or until `resolved` names it and the base takes the plugin's
        version while the copy keeps its own."""
        self._require_editable()
        with self._locked():
            self._require_editable()
            old = _base_version(self.state_dir / "base.json")
            source, base, live = _read_tree(self.plugin_skills), _read_tree(self.base), _read_tree(self.live)
            steps = _plan(base, source, live, _shape(self.live), merge)
            unknown = sorted(set(resolved) - {s.path for s in steps if s.action is Action.KEEP})
            if unknown:
                raise SkillsError(f"not kept local by this sync: {', '.join(unknown)}; --resolved takes a path that "
                                  "sync printed after kept local:")
            if not steps and old == self.plugin_version:
                return Synced(old, self.plugin_version, up_to_date=True)
            done, raced = [], []
            for step in steps:
                if step.action in (Action.TAKE, Action.MERGE):
                    if (_occupied(lambda here: _kind(self.live / here), step.path, step.data is not None)
                            or _read(self.live / step.path) != live.get(step.path)):
                        raced.append(step.path)
                        continue
                    _put(self.live, step.path, step.data, self._mode(step.path))
                if step.action is not Action.KEEP or step.path in resolved:
                    _put(self.base, step.path, source.get(step.path), self._mode(step.path))
                done.append(step)
            _put(self.state_dir, "base.json", _version_json(self.plugin_version), 0o644)
            picked = {a: tuple(s.path for s in done if s.action is a) for a in Action}
            kept = picked[Action.KEEP]
            return Synced(old, self.plugin_version, picked[Action.TAKE], picked[Action.MERGE],
                          tuple(p for p in kept if p not in resolved), tuple(raced),
                          tuple(p for p in kept if p in resolved))

    def _switch(self, done: Collection[Mode], moves: Mapping[Mode, Callable[[], None]]) -> bool:
        if self._next_move(done, moves) is None:
            return False
        with self._locked():
            move = self._next_move(done, moves)
            if move is None:
                return False
            move()
        return True

    def _next_move(self, done: Collection[Mode], moves: Mapping[Mode, Callable[[], None]]):
        st = self.state()
        if st.mode in done:
            return None
        if st.mode is Mode.CONFLICT:
            raise SkillsError("; ".join(st.conflict))
        return moves[st.mode]

    def _require_editable(self) -> None:
        st = self.state()
        if st.mode is Mode.EDITABLE:
            return
        raise SkillsError({
            Mode.PLUGIN: "there is no editable copy to sync; hermes pstack skills on makes one",
            Mode.PARKED: f"the copy is parked at {self.saved}; hermes pstack skills on brings it back, then sync",
        }.get(st.mode) or "; ".join(st.conflict))

    def _seed(self) -> None:
        stage = Path(tempfile.mkdtemp(prefix=".stage-", dir=self.state_dir))
        try:
            edition, base = stage / "edition", stage / "base"
            edition.mkdir()
            base.mkdir()
            files = _files(self.plugin_skills)
            for rel in files:
                _copy(self.plugin_skills / rel, edition / rel)
            for rel in files:
                _copy(edition / rel, base / rel)
            (edition / MARKER).write_text(json.dumps({"schema": 1}) + "\n", encoding="utf-8")
            if os.path.islink(self.base) or (os.path.lexists(self.base) and not self.base.is_dir()):
                raise SkillsError(f"{self.base} is not a directory pstack made; move it aside, "
                                  "then run hermes pstack skills on again")
            if self.base.is_dir():
                os.rename(self.base, stage / "old-base")
            os.rename(base, self.base)
            _put(self.state_dir, "base.json", _version_json(self.plugin_version), 0o644)
            _move(edition, self.live)
        finally:
            shutil.rmtree(stage, ignore_errors=True)

    def _mode(self, rel: str) -> int:
        try:
            return stat.S_IMODE(os.stat(self.plugin_skills / rel).st_mode)
        except OSError:
            return 0o644

    @contextlib.contextmanager
    def _locked(self) -> Iterator[None]:
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.state_dir / ".lock", os.O_RDWR | os.O_CREAT, 0o644)
        except OSError as exc:
            raise SkillsError(_os_message(exc)) from exc
        try:
            if fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        except OSError as exc:
            raise SkillsError(_os_message(exc)) from exc
        finally:
            os.close(fd)


def _slot(path: Path) -> Slot:
    """lstat first, so a dangling symlink is foreign, not absent."""
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return Slot(path, "absent")
    except OSError as exc:
        return Slot(path, "foreign", f"unreadable ({exc.strerror})")
    if stat.S_ISLNK(mode):
        return Slot(path, "foreign", f"a symlink to {os.readlink(path)}")
    if not stat.S_ISDIR(mode):
        return Slot(path, "foreign", "a file")
    marker = path / MARKER
    try:
        data = json.loads(marker.read_text(encoding="utf-8")) if stat.S_ISREG(os.lstat(marker).st_mode) else None
    except (OSError, ValueError):
        data = None
    schema = data.get("schema") if isinstance(data, dict) else None
    if type(schema) is not int or schema != 1:
        return Slot(path, "foreign", f"a directory without a valid {MARKER} marker")
    return Slot(path, "edition", skills=len(_skill_names(path)))


def _skipped(name: str) -> bool:
    return name.startswith(".") or name in SKIPPED


def _files(root: Path) -> List[str]:
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not _skipped(d) and not os.path.islink(os.path.join(dirpath, d))]
        for name in filenames:
            path = os.path.join(dirpath, name)
            if not _skipped(name) and not os.path.islink(path) and os.path.isfile(path):
                found.append(Path(path).relative_to(root).as_posix())
    return sorted(found)


def _read_tree(root: Path) -> Dict[str, bytes]:
    return {rel: (root / rel).read_bytes() for rel in _files(root)}


def _read(path: Path) -> Optional[bytes]:
    if os.path.islink(path) or not path.is_file():
        return None
    return path.read_bytes()


def entry_at(root: Path, rel: str) -> Tuple[str, Optional[str]]:
    return _holder(lambda here: _kind(root / here), rel)


def _kind(path: Path) -> Optional[str]:
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return None
    if stat.S_ISDIR(mode):
        return "dir"
    if stat.S_ISREG(mode):
        return "file"
    return "symlink" if stat.S_ISLNK(mode) else "other"


def _holder(kind_of: KindOf, rel: str) -> Tuple[str, Optional[str]]:
    here = ""
    for name in rel.split("/"):
        here = f"{here}/{name}" if here else name
        kind = kind_of(here)
        if kind != "dir":
            return here, kind
    return rel, "dir"


def _occupied(kind_of: KindOf, rel: str, adding: bool) -> bool:
    where, kind = _holder(kind_of, rel)
    # A regular file on the way blocks a file the plugin adds; a file the plugin drops below it is simply absent.
    return kind not in (None, "file") or (kind == "file" and where != rel and adding)


def _shape(root: Path) -> Dict[str, str]:
    shape = {}
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames:
            path = Path(dirpath, name)
            if kind := _kind(path):
                shape[path.relative_to(root).as_posix()] = kind
    return shape


def _gone_after(shape: Mapping[str, str], removed: Set[str]) -> Set[str]:
    gone, kids = set(removed), {}
    for rel in shape:
        kids.setdefault(rel.rpartition("/")[0], []).append(rel)
    for rel in sorted((r for r, kind in shape.items() if kind == "dir"), key=lambda r: r.count("/"), reverse=True):
        if rel in kids and all(kid in gone for kid in kids[rel]):
            gone.add(rel)
    return gone


def _plan(base: Tree, source: Tree, live: Tree, shape: Mapping[str, str], merge: Merge3) -> List[Step]:
    gone = _gone_after(shape, {p for p in base.keys() - source.keys() if live.get(p) == base[p]})
    steps = []
    # Deletions first, so a path the plugin turns from a file into a directory, or back, is free when its write runs.
    for path in sorted(source.keys() | base.keys(), key=lambda p: (p in source, p)):
        s, b, l = source.get(path), base.get(path), live.get(path)
        if s == b:
            continue
        # MATCH first: a copy with no file where the plugin dropped one matches it whatever stands there, and the
        # base has to drop that file, since a kept path never writes its base.
        if l == s:
            steps.append(Step(path, Action.MATCH))
        elif _occupied(lambda here: None if here in gone else shape.get(here), path, s is not None):
            steps.append(Step(path, Action.KEEP))
        elif l == b:
            steps.append(Step(path, Action.TAKE, s))
        elif s is not None and b is not None and l is not None and (merged := merge(b, l, s)) is not None:
            steps.append(Step(path, Action.MERGE, merged))
        else:
            steps.append(Step(path, Action.KEEP))
    return steps


def _drift(base: Tree, live: Tree) -> Drift:
    return Drift(tuple(sorted(p for p in base.keys() & live.keys() if base[p] != live[p])),
                 tuple(sorted(live.keys() - base.keys())), tuple(sorted(base.keys() - live.keys())))


def _put(root: Path, rel: str, data: Optional[bytes], mode: int) -> None:
    path = root / rel
    if data is None:
        with contextlib.suppress(FileNotFoundError):
            path.unlink()
        parent = path.parent
        while parent != root and root in parent.parents:
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".pstack-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def _copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def _move(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if os.path.lexists(dst):
        raise SkillsError(f"{dst} appeared while pstack was working; nothing was moved")
    try:
        os.rename(src, dst)
    except OSError as exc:
        if exc.errno == errno.EXDEV:
            raise SkillsError(f"{src} and {dst} are on different filesystems; pstack moves an edition with one "
                              "rename and never copies and deletes it") from exc
        raise


def _skill_names(root: Path) -> List[str]:
    try:
        return sorted(d.name for d in root.iterdir() if not _skipped(d.name) and (d / "SKILL.md").is_file())
    except OSError:
        return []


def _frontmatter_name(skill_md: Path) -> str:
    try:
        text = skill_md.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    end = text.find("\n---", 4) if text.startswith("---\n") else -1
    match = _NAME.search(text[4:end]) if end != -1 else None
    return match.group(1).strip() if match else ""


def _base_version(path: Path) -> str:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    version = data.get("version") if isinstance(data, dict) else None
    return version if isinstance(version, str) else ""


def _version_json(version: str) -> bytes:
    return (json.dumps({"version": version}) + "\n").encode("utf-8")


def _os_message(exc: OSError) -> str:
    return f"{exc.filename}: {exc.strerror}" if exc.filename else str(exc)
