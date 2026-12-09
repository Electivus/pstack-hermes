---
name: automate-me
description: "Use for \"automate me\", \"create/update/refresh my -mode skill\", \"turn/capture my preferences or working style into a skill\", or wanting agents to follow how the user works. Drafts or revises a personal -mode skill, optionally from recent session history. Runs only when the user invokes it."
---

# Automate me

A guided flow for turning the user's working conventions into a skill agents will follow. The output is one `-mode` skill tailored to them (e.g. `jay-mode`, `priya-mode`).

This skill orchestrates three others: an inline mining pass (see step 1), Hermes's optional **hermes-agent-skill-authoring** skill with `skill_manage` (authoring), and the **unslop** skill (`pstack:unslop`, prose discipline). It sequences them. It doesn't replace them. `/pstack:setup-pstack` installs the optional skill in a profile that lacks it.

## Flow

### 0. Check for an existing skill

Look recursively for `*-mode/SKILL.md` under the project's `.agents/skills/` and `.hermes/skills/` and under `$HERMES_HOME/skills/`, matching the user's handle. Mode skills can live in a personal category directory (`.agents/skills/<handle>/`), not only at the top level. If one exists, confirm intent with `clarify` (unless they already said "update my skill" or similar):

- Update the existing skill (default for repeat runs)
- Start fresh (rare, ask why before doing it)

Update mode changes the rest of the flow:
- Step 1 mines only history since the skill was last edited (`git log -1 --format=%cI <path>`).
- Step 2 asks what's changed or missing, not what to capture from zero.
- Step 4 edits the existing file in place. Preserve sections the user hasn't contradicted. Revise ones with new evidence. Add new sections only for genuinely new rules.

### 1. Mine their history

Locate the active workspace's sessions before fanning out. `hermes sessions list --workspace <repo> --limit <n>` lists them with their ids. Use only those. Don't run `session_search` across every session. That crosses workspace boundaries and reads private chats from unrelated projects.

That list leaves out the Bot Chat, the one permanent conversation an agent has in the Agents view, because Hermes hides it. Mine it only when the user asks for it and names a topic, a period or both. Otherwise leave it out, and say so when you report the patterns. When it is in, it is a slice of its own. Its id is `$HERMES_SESSION_ID` when you run in it. Elsewhere, ask the user for its id, because a search that finds it by its title also returns its messages and those of other projects. Search it with `session_search`, `session_id` set to that id, `query` set to the topic, `sort: newest` and `limit: 10`. For a period alone, set `query` to words the user corrects with, joined with `OR`. The search matches words, so it misses a preference written in other words, and it drops punctuation, so `C++` also matches `C`. Pass no `after` or `before`, which bound when a session started, not when a message was sent. Keep the hits whose `timestamp` falls in the period. When none does, say that the ten newest hits held none, not that the period holds nothing. Scroll at most three windows around the hits you keep with `around_message_id`. The first result also carries its hit's neighbours and the conversation's first and last messages, and each window carries neighbours. Drop every message outside the cut: another topic or project, or a `timestamp` outside the period. Never read it by its id alone, which skips the turns that compaction archived.

Survey recent agent conversations within that scope for recurring patterns. Run multiple parallel subagents on the `swarm workers` role across slices of history (e.g. last 2-4 weeks, split into 3 slices so each has enough material), per the Spawning section of the **poteto-mode** skill (`pstack:poteto-mode`). Pick each subagent's effort for the job, per the Subagents section of the **poteto-mode** skill. Each slice mining subagent reads the workspace-scoped session ids the parent provides (`session_search` with each `session_id`), looks for the signals below, and returns a short structured list of patterns it saw with evidence pointers. Default signals worth hunting:

- Response preferences (length, tone, format, "dumb it down" corrections)
- Delegation habits (subagents, models, specialized workflows, parallelism)
- Verification posture (what "done" means, unit tests vs live repro, reviewers)
- Code and prose discipline (style, principles cited, lint/format tools)
- Process conventions (worktrees, commits, PRs, review/merge tooling)
- Meta preferences (fixing skills mid-task, proposing new ones)

Cross-check across slices before elevating a signal. Patterns seen in 2+ slices are high-confidence. Lone signals are weak and usually get dropped.

### 2. Ask the user directly

Mining misses intent that hasn't come up yet. Use the `clarify` tool (structured multiple choice) rather than asking the user to type from scratch.

Shape: one or two questions with 4 options each (the most `clarify` shows), `multi_select: true` for category questions. Start broad ("Which areas matter most?"), then follow up on selected areas with specific options. After the structured rounds, one free-form chat question catches anything the options missed.

Don't dump 20 questions.

### 3. Cluster findings

Group the combined signals into sections. Common ones (use only what applies):

- **Response style**: length, tone, format.
- **Autonomy**: how much to do without asking, MCP tool use.
- **Understand first**: which skills to reach for when scoping or investigating a change.
- **Subagents**: default, parallelism, model-to-task, specialized workflows.
- **Prose / code discipline**: principles, lint tools, style guides.
- **Review and verify**: repro posture, verification skills, live-testing tools.
- **Process**: git worktrees, commits, PRs, review/merge tooling.
- **Skills**: skill-authoring habits, fix-the-skill-first, proposing new skills.

The **poteto-mode** skill shows the shape. Read it for granularity. Don't copy its content. The user's rules are not the same as poteto-mode's.

### 4. Draft the skill

Follow Hermes's optional **hermes-agent-skill-authoring** skill to author the skill. Write a project skill with `write_file`, or a personal one with `skill_manage` (action `create`). Placement:

- Path: preserve an existing mode skill's category. For a new mode, use `.agents/skills/<handle>/<handle>-mode/SKILL.md` when the repo has an established personal category for that handle. Otherwise default to `.agents/skills/<handle>-mode/SKILL.md` in the project, which loads once the user runs `hermes skills trust` (or `$HERMES_HOME/skills/<handle>-mode/` through `skill_manage` if the user prefers a personal skill).
- Handle: the user's first name or chosen identifier.
- Frontmatter `description`: trigger on their name + `/<handle>-mode` + "work in their style", not on generic keywords like "write code" or "review PR".
- Frontmatter formatting: follow **hermes-agent-skill-authoring**'s YAML rules. Keep `description` as one YAML scalar. Quote it or use `description: >-` with indented continuation lines when punctuation or wrapping requires it.
- Hermes has no flag that keeps a skill user-invoked only. The trigger-only description above keeps the mode from loading unasked. Add it to `skills.auto_load` in `config.yaml` only if the user explicitly wants their mode in every session.

### 5. Iterate on prose

Apply the **unslop** skill and **hermes-agent-skill-authoring**'s writing quality principles to every line.

Show the draft to the user and take feedback. Expect multiple iterations. Cut ruthlessly. A mode skill is not a manual.

### 6. Land it

Work in a worktree off main. Commit and open a PR. Don't push to main directly.

## Guardrails

- **Don't overfit to one conversation.** A preference stated once and contradicted another time is noise. Require multiple instances before codifying it.
- **Don't be clever.** Restating other skills' contents, inventing metaphors, or writing "poetic" prose for an agent reader is cost without benefit. Keep it operational.
- **Reference, don't inline.** Other skills the user relies on should appear as path references, not pasted excerpts. Same for any principle docs they maintain elsewhere.
- **Keep sections minimal.** Only add a section if the user has a specific, non-default rule there. "Communicate clearly" is not a section. "Short paragraphs. Tables when comparing options. Bullets only when items are genuinely parallel." is.
- **Name conventions generic.** Use "the user" or "the human" in imperatives, not the author's first name.
- **Don't force symmetry.** If a user has no process rules worth writing down, skip the Process section entirely.

## Evaluation

A `-mode` skill is subjective output. A test/iterate benchmark loop isn't useful here. Vibe-check with the user: does it read like them? Did it miss anything? Then ship.

Run a description-optimization loop only if the skill's trigger accuracy turns out to be a problem in practice.

## When not to use

- User wants a task-specific skill (not working conventions): **hermes-agent-skill-authoring** and `skill_manage` alone, no mining required.
- User wants to capture one narrow workflow (e.g. "how I write commit messages"). That's a regular skill, not a mode skill.

