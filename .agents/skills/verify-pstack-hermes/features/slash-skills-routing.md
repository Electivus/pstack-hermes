# Slash command, skills, and routing

A user types `/pstack` in a session to see the role table and how to start, loads pstack skills as `pstack:<name>`, and gets a short routing section in the system prompt that tells the agent when to load `pstack:poteto-mode`. Only `pstack:poteto-mode` and `pstack:setup-pstack` appear in the skill index by default.

## Sub-features

- `slash` prints the start hint and the role table.
- `skill-index` lists only `pstack:poteto-mode` and `pstack:setup-pstack` in `<available_skills>` with `index: entry`.
- `skill-index-all` lists every registered pstack skill when `plugins.entries.pstack.settings.index` is `all`.
- `skill-load` loads any `pstack:<name>` by name.
- `routing-on` adds the routing section to the system prompt.
- `routing-off` removes it when `plugins.entries.pstack.settings.routing` is false.

## How to get to it (user POV)

- Type `/pstack` in the CLI, TUI, or Desktop.
- Type `/pstack:<name>` or let the agent call `skill_view(name="pstack:<name>")`.
- Run `hermes config set plugins.entries.pstack.settings.routing false` to turn routing off.

## Driving it with pstack-verify

Preconditions:

- `"$V" doctor` exits 0 and `"$V" down` ran since the last journey.
- The skills are in plugin mode, so the `pstack skills:` line of `"$V" doctor` starts with `pstack skills: plugin, read-only`.
- `E="$("$V" evidence slash-skills-routing)"`.

- **Slash command.** Run `hermes -p "$P" chat -Q -q "/pstack" > "$E/slash.txt" 2>&1`. The first line is ``pstack skills load as `pstack:<name>`; start with `/pstack:poteto-mode <task>`.`` and the file contains the fenced role table starting with `# budget:`.
- **Skill index.** Run `hermes -p "$P" prompt-size --json > "$E/prompt-routing-on.json"`. Its `skills_breakdown` names `pstack:poteto-mode` and `pstack:setup-pstack` and no other `pstack:` entry.
- **Routing off.** Run `hermes -p "$P" config set plugins.entries.pstack.settings.routing false` and `hermes -p "$P" prompt-size --json > "$E/prompt-routing-off.json"`. `system_prompt.chars` drops by more than the length of `ROUTING` in `__init__.py` (1033 characters on `0.15.36+hermes.1`, a drop of 1186 with the section wrapper).
- **Routing back on.** Run `hermes -p "$P" config set plugins.entries.pstack.settings.routing true`, then `prompt-size --json` again. `system_prompt.chars` matches the first reading.
- **Full index.** Run `hermes -p "$P" config set plugins.entries.pstack.settings.index all` and `hermes -p "$P" prompt-size --json > "$E/prompt-index-all.json"`. Its `skills_breakdown` names every pstack skill, `pstack:reframe` and `pstack:no-prose` among them. Run `hermes -p "$P" config set plugins.entries.pstack.settings.index entry`.
- **Skill load.** Run `hermes -p "$P" chat -Q -q 'Call skill_view with name "pstack:how" and reply with only the first markdown H1 line of its content.' | tee "$E/skill-load.txt"`. The reply is `# How`.

## Gotchas

- `prompt-size` runs offline and measures a fresh session, so it reflects config changes immediately. A running session keeps the system prompt it started with.
- `/pstack` through `chat -Q -q` is a finite one-shot turn. It creates a hidden `oneshot` session in the profile.
- **Skill load** depends on the model following the instruction. Treat a wrong reply as inconclusive and rerun once before reporting a failure.
- Every check here assumes plugin mode. With an editable copy on (`editable-skills.md`), `/pstack` prints a different first line, the skill index lists every pstack skill under its bare name, and `pstack:how` loads from the copy. Run `hermes -p "$P" pstack skills off` or `"$V" down` first.
