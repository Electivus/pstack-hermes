---
name: verify-editable-sync
description: "Use when changing how editable pstack skills sync files, preserve local notes, or recognize a retry."
---

# Check an editable skill upgrade

A sync must bring untouched files to the new plugin version without replacing a directory that holds a local lesson. A wrong write order can leave a reference missing even when every file in the old copy matched the plugin.

From the repository root, run:

```sh
python3.11 -IB .agents/skills/verify-editable-sync/scripts/check.py
```

Expect `PASS: 220 upgrades and their retries`. The checker uses Python's standard library (tested with CPython 3.11.17). It calls the same `SkillStore.sync` as `hermes pstack skills sync`, against disposable directories. No plugin installation, Hermes session, or Git repository is needed. Hermes discovers this project skill after you trust the repository with `hermes skills trust`. The command also works without Hermes.

## What the check covers

In each release, `how/references` can be a file with bytes `A` or `B`. Alternatively, its two leaves, `walkthrough.md` and `steps/one.md`, can each be absent or contain `A` or `B`. Those are 11 file trees. The checker upgrades every old tree to every new tree. When the old tree allows it, it also adds `how/references/lesson.md` to the editable copy before the upgrade.

After one sync, the editable files must match the new release plus the lesson. If the new release puts a file at `how/references`, the lesson takes precedence there. The saved base must match the new release, except that in that case it keeps the old release at `how/references`, so sync reports that path as kept local again. A second sync must leave both sets of file bytes unchanged and report the copy up to date, or, in that case, report `how/references` kept local again.

This checks regular file paths and contents on one filesystem with one writer. It does not check timestamps, permissions, empty directories, symlinks, simultaneous edits to the same file, interrupted writes, or gateway reloads. It does not prove the result for arbitrary trees.

| File | What to inspect after a change |
| --- | --- |
| `pstack_skills.py` | `SkillStore.on` seeds the copy. `SkillStore.sync`, `_plan`, `_gone_after`, `_occupied`, and `_put` decide which files survive, write the copy and base, and determine whether a retry has work. A kept path leaves its base unwritten. |
| `__init__.py` | The `skills sync` command calls `store.sync()` with the paths of `--resolved`. Check that the command still uses the verified path. The checker does not run the CLI or pass `resolved`. |
| `README.md` | “Editable skills” defines what an untouched file, a local edit, and a second sync should do. |

Sync commit: `7c34954eac7ad4fd204c78780d0a0ddb09211a81`

## Read a failure or update the check

The failure names the old and new plugin files, whether the copy had a lesson, and which result differed. Compare that result with the README promise. If a valid upgrade loses a file, report the sequence and the missing file. If the setup cannot occur, correct the case. Change the expected files only for a documented change in behavior.

For a negative control, copy `pstack_skills.py` and this skill into a scratch directory, keeping their repository-relative paths. In the scratch copy of `_plan`, reverse the deletion-first sort key from `(p in source, p)` to `(p not in source, p)`. Run the same command there. The old file `how/references` blocks a write to `how/references/steps/one.md`. Sync then drops the old file, leaving the new one missing. Restore the intact module and rerun. Require both the missing-file failure and the restored pass.

Compare the files in the table against the sync commit, including uncommitted changes. Advance the sync commit only after checking that the skill still describes those files at the new commit and rerunning both controls. For changes that skipped this check, use `/pstack:maintain-formal-verification-skill`.
