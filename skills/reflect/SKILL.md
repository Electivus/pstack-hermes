---
name: reflect
description: "Use when the user says \"reflect\" or /pstack:reflect. Three parallel reviewers mine the active session for learnings and route each to a concrete edit on an existing skill. Runs only when the user invokes it."
---

# Reflect

Mine the current conversation for durable learnings, then route them into skill edits.

Invoke when the user says "reflect" or "/pstack:reflect". Skip when the conversation is trivial, off-topic, or already covered by an existing skill the parent followed correctly. One-offs are not learnings.

## 1. Locate the active transcript

Before fanning out, export this conversation's transcript to a file. `terminal` commands see this session's id as `$HERMES_SESSION_ID`. Do not search past sessions with `session_search` to find it. That reads private chats from unrelated work.

```bash
hermes sessions export --format md --session-id "$HERMES_SESSION_ID" --lineage logical --force
```

`--lineage logical` includes the turns that context compression moved into earlier sessions of the same lineage. `--force` overwrites an earlier export of this session. The command prints the exported file's path. Pass that absolute path to every reviewer. If the export fails, pass a tight digest of the session instead.

## 2. Spawn three reviewers in parallel

Spawn all three at once, per the Spawning section of the **poteto-mode** skill (`pstack:poteto-mode`). Reviewers need connector and MCP access (`tool_search`, then `tool_call`) to look up the tickets, chat threads, and observability traces the transcript references.

Each reviewer and the synthesizer run on the role the table names. If a runner fails, rerun that entry once on `inherit` and say so. Pick each subagent's effort for the job, per the Subagents section of the **poteto-mode** skill.

| Lens | Role | Prompt template |
|---|---|---|
| Judgment | `reflect judgment, divergent, synthesizer` | `references/judgment-reviewer.md` |
| Tooling | `reflect tooling` | `references/tooling-reviewer.md` |
| Divergent | `reflect judgment, divergent, synthesizer` | `references/divergent-reviewer.md` |

Pass each template verbatim, substituting the transcript path or digest where marked. Reviewers return findings in their final report (the `delegate_task` result, or the runner's `<label>.md`).

## 3. Synthesize

Spawn one synthesizer on the `reflect judgment, divergent, synthesizer` role, without `--read-only`. It spot-verifies citations through connectors and MCP tools. Pass `references/synthesizer.md` verbatim, with each reviewer's full output inlined where marked. It returns an Accepted / Rejected / Backlog list.

## 4. Structural enforcement check

Move any Accepted item that a lint rule, script, metadata flag, or runtime check would enforce more reliably to Backlog. See the **encode-lessons-in-structure** principle skill.

## 5. Apply

Present the synthesizer's full Accepted / Rejected / Backlog output and wait for explicit approval before applying any Accepted edit. The user picks the subset and may redirect routings. Skill changes affect every future agent in the org. Do not auto-apply.

File each Backlog item to your team's devex or backlog tracker without waiting. Only the Accepted list waits for approval.

Never edit a skill under `$HERMES_HOME/plugins/`. A plugin update replaces that folder and drops the edit. Before approval, show each edit's destination, per the routing below. After approval, edit it there. Never open a PR or push.

Follow each approved row's Routing exactly:

- Trivial existing-skill edit (a one-line bullet, a tightened sentence, a stale fact corrected): the parent does it directly.
- Substantive existing-skill edit (a new section, a new pattern table, more than ~10 lines): follow **hermes-agent-skill-authoring**, an optional Hermes skill that `/pstack:setup-pstack` installs. Hermes has no built-in draft / test / iterate loop, so draft the edit, test it with the Eval playbook of the **poteto-mode** skill, and iterate.
- `tune description: <skill path>` (the skill exists but didn't trigger when it should have): rewrite the description so its trigger fits in the part the skill index shows, per **hermes-agent-skill-authoring**. Hermes has no description-optimization loop, so check the new description against the transcript moment that should have triggered it.
- `new skill via skill_manage: <kebab-name>`: create it with `skill_manage` (action `create`), following **hermes-agent-skill-authoring**. Do not invent the shape ad hoc.

Where an edit lands depends on the skill. A user skill (under `$HERMES_HOME/skills/`) changes with `skill_manage` (action `patch`). A project skill (under `<repo>/.agents/skills/` or `<repo>/.hermes/skills/`) changes with `patch` in that repo's working tree. pstack's own skills (`pstack:<name>`) are read-only plugin skills by default. `skill_manage` cannot edit them, and a copy under another name would not replace them. Route a finding about one to a local patch in a checkout of the pstack-hermes plugin repository (https://github.com/Electivus/pstack-hermes), and show that checkout as its destination. When the system prompt says pstack skills are an editable copy (`hermes pstack skills on`), a finding about one is an existing-skill edit instead. Make it with `skill_manage` (action `patch`) and the name `pstack/<name>`, because `skill_manage` rejects `pstack:<name>`.

If your environment ships a SKILL.md validator, run it on every touched skill before declaring done.

## 6. Summarize for the user

Short list, no preamble:

- Edits applied: `<skill path>`. What changed, one line each.
- New skills created: `<skill path>`. One line each (rare).
- Backlog filed to the devex tracker: `<issue title>` (`<tags>`). One line each.
- Dropped: one line per rejected finding + reason from the synthesizer.
