"""Exhaust the editable-copy upgrades described in the adjacent skill."""

import os
import sys
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from pstack_skills import SkillStore

PARENT = "how/references"
LEAVES = (f"{PARENT}/walkthrough.md", f"{PARENT}/steps/one.md")
NOTE = f"{PARENT}/lesson.md"
SKILL = {"how/SKILL.md": b"# How\n"}


def releases():
    for value in (b"A", b"B"):
        yield {PARENT: value}
    for values in product((None, b"A", b"B"), repeat=2):
        yield {p: v for p, v in zip(LEAVES, values) if v is not None}


def write(root, files):
    for path, data in files.items():
        dest = root / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)


def check_files(label, root, expected):
    actual = {p.relative_to(root).as_posix(): p.read_bytes()
              for p in root.rglob("*") if p.is_file() and p != root / ".pstack-edition"}
    if actual != expected:
        raise AssertionError(f"{label}: expected {expected!r}, got {actual!r}")


def upgrade(case, old, new, note):
    home = case / "edition"
    write(case / "v1", SKILL | old)
    store = SkillStore(home, case / "v1", "1")
    store.on()
    local = {NOTE: b"my lesson"} if note else {}
    write(store.live, local)

    write(case / "v2", SKILL | new)
    store = SkillStore(home, case / "v2", "2")
    expected, base, kept = SKILL | new | local, SKILL | new, ()
    if note and PARENT in new:
        # A file cannot replace the directory that holds the lesson, so the base keeps the old release there.
        expected.pop(PARENT)
        base.pop(PARENT)
        kept = (PARENT,)

    for step in ("sync", "retry"):
        result = store.sync()
        check_files(f"{step} editable copy", store.live, expected)
        check_files(f"{step} saved base", store.base, base)
        if result.kept != kept:
            raise AssertionError(f"{step} kept {result.kept!r}, expected {kept!r}")
        if step == "retry" and result.up_to_date != (not kept):
            raise AssertionError(f"retry reported up_to_date={result.up_to_date} with kept {kept!r}")


def main():
    count = 0
    with TemporaryDirectory(prefix="pstack-check-sync-") as tmp:
        root = Path(tmp)
        for var in ("HOME", "HERMES_HOME", "TMPDIR"):
            path = root / var.lower()
            path.mkdir()
            os.environ[var] = str(path)
        for old, new, note in product(releases(), releases(), (False, True)):
            if note and PARENT in old:
                continue
            with TemporaryDirectory(dir=root) as case:
                try:
                    upgrade(Path(case), old, new, note)
                except Exception as exc:
                    exc.add_note(f"v1={old!r}, v2={new!r}, local lesson={note}")
                    raise
            count += 1
    if count != 220:
        raise AssertionError(f"expected 220 upgrades, ran {count}")
    print(f"PASS: {count} upgrades and their retries")


if __name__ == "__main__":
    main()
