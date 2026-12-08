---
name: arena
description: "Use for /pstack:arena, \"arena this\", \"throw it in the arena\", or when one attempt at a non-trivial artifact would lock in the wrong shape. Spawns N parallel candidates, picks a base, grafts the best of the losers."
---

# Arena

Open a `todo_list` with one entry per phase (Frame, Fan out, Cross-judge, Pick, Graft, Verify) before launching anything.

## Phase A: Frame

Every candidate gets the same prompt, so the prompt is the contract.

1. State the artifact each candidate is producing.
2. Derive the rubric, 3-6 concrete gradeable criteria for what success looks like on *this* task. It is the picker's tool in Phase D. Candidates only see the task.
3. Pick the runners. Use the `arena runners` role, one candidate per entry. An `inherit` entry runs on the session's model. When every entry is `inherit`, the arena is single-model, so say so in the synthesis note. If a runner fails, rerun that entry once on `inherit` and say so. A model's family is its maker's line, such as Claude, GPT, Gemini, or Grok. A `codex` entry runs a GPT model, and a `claude` entry runs a Claude model. Spawn more for multiple design directions, and repeat one model when the work is generation-bound, not judgment-sensitive. Pick each subagent's effort per the Subagents section of the **poteto-mode** skill (`pstack:poteto-mode`).
4. Give each candidate its own output location (a git worktree where possible, otherwise `/tmp/arena-<slug>/candidate-<n>/`), per the **separate-before-serializing-shared-state** principle skill.

## Phase B: Fan out

Spawn all N subagents at once per the Spawning section of the **poteto-mode** skill, each with the task, the path to the shared grounding, its own output path, and instructions to produce the artifact and a short rationale naming the alternatives it considered and what it rejected. A `delegate_task` candidate's brief names its own worktree and output path. `hermes pstack run` gives every runner the same brief, so pass `--worktree` and name the output path inside the worktree.

If a candidate produces no output, proceed with N-1 and note the dropout.

## Phase C: Cross-judge

After all Phase B candidates complete, spawn one read-only judge subagent from the `arena cross-judge pool` role. The judge is never from the session model's family, as Phase A step 3 defines families, so use the first entry from another family and spawn it as its line says (one `delegate_task` task, or `--only <n>` for a `hermes pstack run` line). An `inherit` entry runs on the session's model, so it never judges. The default pool has only `inherit` entries, so the judge runs only after `/pstack:setup-pstack` adds a runner from another family. If you do not know the session's model, use the first entry that is not `inherit` and say that the family check did not run. If a runner fails, move to the next entry from another family, or skip the judge, pick the base alone in Phase D, and say so. While you read in Phase D, the judge scores each candidate, by path label, on each rubric criterion and recommends a base.

## Phase D: Pick a base

Read every candidate end to end before picking. Score each against the rubric criterion by criterion, not on holistic feel, and compare with the cross-judge when Phase C ran one. Agreement on the base confirms the pick. Disagreement means one of you is biased or the rubric was ambiguous. Read both rationales before deciding.

Pick the base a future maintainer can extend most easily without breaking invariants. When two feel tied, prefer the cleaner boundary or smaller API, per the Laziness Protocol.

## Phase E: Graft

Walk each losing candidate once more for what is worth porting into the base, usually one or two things per candidate, not most of it. Fold each graft in by hand, per the **redesign-from-first-principles** principle skill, so the result stays coherent under one mental model. Don't paste mechanically.

If the candidates converge on one shape, that is strong agreement. Note it and ship the consensus shape. No graft is needed. If they wildly diverge, Phase A was under-specified. Reframe and re-run rather than averaging the divergence.

## Phase F: Verify

Verify the synthesized artifact like any other output, per the **prove-it-works** principle skill. If verification finds a problem the arena missed, either Phase A was wrong (re-frame and re-run) or a candidate caught it and you missed the graft (go back to Phase E). Don't paper over it.

## Outputs

One synthesized artifact, with a short synthesis note alongside naming the base and why, the cross-judge's verdict or that Phase C skipped the judge, each graft with its source candidate, what was rejected and why, any convergence or dropouts, and the verification result.
