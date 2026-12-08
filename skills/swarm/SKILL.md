---
name: swarm
description: "Use for /pstack:swarm, \"swarm this\", or parallel coverage, races, gauntlets, and exploration. Fans out N workers and returns one report."
---

# Swarm

## Start

Open a `todo_list` with one entry per phase before launching anything.

1. Frame
2. Fan out
3. Aggregate
4. Report

## Phase A: Frame

1. State the done predicate and the artifact or report the swarm must return.
2. Choose the shape. Partition into slices, race N workers on identical briefs, or mix both. For a race or mixed shape, declare `first pass`, `rank all`, or `best-of` before spawning.
3. Workers run on the `swarm workers` role (`hermes pstack roles --role 'swarm workers'`). For a model race, name each arm's runner spec up front and pass it with `--spec`. If a runner fails, rerun that worker on `inherit` and say so. Pick each worker's effort for the job, per the Subagents section of the **poteto-mode** skill (`pstack:poteto-mode`).
4. Give each worker its own writable output when it writes. When workers verify or measure commits, each brief names the exact SHAs. A measurement brief also names the method (sample count, what one sample is, order). The worker records both in its result.

## Phase B: Fan out

Spawn all N workers at once per the Spawning section of the **poteto-mode** skill, on the step 3 role. A worker that writes gets its own worktree (`--worktree`, or a `git worktree add` path in its brief).

When a worker must start from a non-default pushed branch, its brief names the branch and the worker checks it out in its own worktree.

Every brief stands alone. Include the goal, scope, exact slice or race arm, how to verify, and what to report. Reports use `PASS`, `ISSUES`, or `BLOCKED` with evidence. A worker that can prove a defect reports `ISSUES` and lists every issue it can prove, not only the first.

If a worker drops out, proceed with N-1 and note it.

## Phase C: Aggregate

Read the terminal results. Drop a result that does not record the SHAs and method its brief names, and respawn that worker once. After a second miss, record a gap. A gap does not count as a pass. For coverage, every required slice needs a result. For a race, apply the selection rule declared up front. Use first pass, rank all, or best-of. Do not paste raw worker dumps.

## Phase D: Report

Return one consolidated in-chat report with a result table, issue one-liners, gaps or dropouts, and the race rule when used.
