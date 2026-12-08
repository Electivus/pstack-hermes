### Session pickup

**You own the resume point. Read the prior trail, don't redo it.**

1. Locate the prior trail. A past Hermes session read through `session_search` (by its session id, or a query for this work's branch or PR. Do not browse broadly, that reads private chats from unrelated projects), a workstream, a `hermes pstack run` output directory (`summary.json` names each runner's session id), or a pushed branch. A workstream's trail is in the chat that started it. There `work_list` with `include_closed=true` names each one's ref, state, folder, branch and session id, and `work_read` returns its last report, plus its last messages with `transcript=true`. From any other chat, read the workstream's session through `session_search`. Read the metadata overview and last messages first, then scan back for the decision points. Parse a long session in a subagent and keep the reduced timeline in the main thread (the **principle-guard-the-context-window** skill). Pick each subagent's effort for the job, per the Subagents section.
2. Reconstruct operational state. The branch and worktree, what already landed (`git log`, `git diff` against the base), the open todos, the decisions made. The prior trail is authoritative input. Resist the bias to re-derive it.
3. Diff done vs pending. Compare what shipped against what was planned, name the resume point, do not re-run the prior repro or redo completed work. A "let me verify from scratch" pass means you're treating the trail as untrustworthy when it's authoritative.
4. Route the remaining work to the matching playbook and pick the verdict: continue the execution, ship a finished recommendation, ratify or override a prior conclusion, or postmortem a failed run. The pickup playbook ends here. The routed playbook owns the rest.
5. Verify the inherited claims against the original goal on the real artifact (the **principle-prove-it-works** skill). A passing prior self-report is not the proof.

**Reply:** where the prior agent stopped, what you inherited vs redid (ideally nothing redone), the resume point, and the outcome.
