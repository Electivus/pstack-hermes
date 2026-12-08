# Roles and settings

A user reads which runners each pstack role uses, changes a role's runners or the reasoning budget, and puts a role or everything back to the defaults. Settings live in the profile's `plugins.entries.pstack.settings`.

## Sub-features

- `roles-table` prints the budget line, the delegation line, and every role with its runners and notes.
- `roles-one` prints one role, one line per runner with how it spawns.
- `roles-json` prints the resolved roles and dispatch plan as JSON.
- `set` overwrites one role's runner list.
- `set-effort` saves an effort in any case, and `false` or `disabled` as `none`, under the lowercase name. A typo such as `@hgih` or `@off` exits 2.
- `budget` sets the default effort for specs without `@effort`.
- `unset` returns one role to its default.
- `reset` drops every role override and the budget.
- `roles-retired` keeps seven retired roles out of the table (`how explorer`, `how explainer`, `why investigators`, `why synthesizer`, `architect runners`, `reflect tooling`, `reflect judgment, divergent, synthesizer`). A value saved for one is ignored, and `roles` ends its table with one `# these retired roles still have a saved value, which is ignored: ...` line. `set`, `roles --role` and `run --role` refuse the name with exit 2, and `unset '<retired>'` clears the value.

## How to get to it (user POV)

- Run `hermes pstack roles` (also `--role '<role>'`, `--spec <spec>`, `--json`).
- Run `hermes pstack set '<role>' <spec>...`, `hermes pstack budget <level>`, `hermes pstack unset '<role>'`, `hermes pstack reset`.
- Run `/pstack:setup-pstack` in a session, which ends in the same commands.
- Open the pstack plugin settings in the Desktop app (not driven by this map).

## Driving it with pstack-verify

Preconditions:

- `"$V" doctor` exits 0 and `"$V" down` ran since the last journey.
- `E="$("$V" evidence roles-settings)"`.

- **Set a role.** Run `hermes -p "$P" pstack set 'interrogate reviewers' inherit hermes:xai-oauth/grok-4.7@high | tee "$E/set.txt"`. It prints `interrogate reviewers: inherit, hermes:xai-oauth/grok-4.7@high`.
- **Set an effort in another case or alias.** Run `hermes -p "$P" pstack set 'hardest tasks' hermes:xai-oauth/grok-4.7@High session@False | tee "$E/set-effort.txt"`. It prints `hardest tasks: hermes:xai-oauth/grok-4.7@high, session@none`, and `hermes -p "$P" config get plugins.entries.pstack.settings` shows the same two specs. `hermes -p "$P" pstack set 'hardest tasks' hermes:xai-oauth/grok-4.7@hgih` exits 2 with `invalid effort 'hgih'`. Run `hermes -p "$P" pstack unset 'hardest tasks'`.
- **Set the budget.** Run `hermes -p "$P" pstack budget medium | tee -a "$E/set.txt"`. It prints `budget: medium`.
- **Read it back.** Run `hermes -p "$P" pstack roles | tee "$E/roles.txt"`. The first line is `# budget: medium (high)`. The `interrogate reviewers` line lists both specs and has no `(default)` note.
- **Second view.** Run `hermes -p "$P" config get plugins.entries.pstack.settings | tee "$E/settings.yaml"`. It shows `models.interrogate reviewers` with both specs and `budget: medium`.
- **Isolation.** Run `hermes pstack roles --role 'interrogate reviewers' | tee "$E/default-profile-role.txt"`. The default profile's runners are unchanged.
- **Unset.** Run `hermes -p "$P" pstack unset 'interrogate reviewers'`, then `hermes -p "$P" pstack roles --role 'interrogate reviewers' | tee "$E/after-unset.txt"`. Expected: two `inherit  delegate_task` lines.
- **Reset.** Run `hermes -p "$P" pstack reset`, then `hermes -p "$P" config get plugins.entries.pstack.settings | tee "$E/after-reset.yaml"`. Expected: no role overrides and an empty budget, and every role in `pstack roles` marked `(default)`. The five code roles read `session   (hermes pstack run, default)`, and `hermes -p "$P" pstack roles --role 'feature, refactoring'` prints `session  hermes pstack run skills=["pstack:poteto-agent"] (one-shot: the workstreams plugin is not enabled)`. The table has the two `workstreams` lines that [Session runners](./session-runners.md) covers.
- **JSON.** Run `hermes -p "$P" pstack roles --json > "$E/roles.json"`. It parses as JSON with `budget`, `roles`, and `dispatch` keys, and `roles` holds 10 roles, none of them retired.
- **Retired role with a saved value.** Run `hermes -p "$P" config set plugins.entries.pstack.settings.models '{"how explorer":["hermes:xai-oauth/grok-4.7"],"architect runners":["inherit","inherit"]}'`, then `hermes -p "$P" pstack roles | tee "$E/roles-retired.txt"`. The table has the ten roles and one line `# these retired roles still have a saved value, which is ignored: how explorer, architect runners. Clear each one with hermes pstack unset '<role>'`. Run `hermes -p "$P" pstack set 'how explorer' inherit`, `hermes -p "$P" pstack roles --role 'architect runners'` and `hermes -p "$P" pstack run --role 'why synthesizer' --brief "$E/brief.md"`. Each exits 2 with `'<role>' is a retired role: no pstack skill spawns on it. hermes pstack unset '<role>' clears a value saved for it.` Run `hermes -p "$P" pstack unset 'how explorer'`, which prints `how explorer: retired, saved value cleared`, and `hermes -p "$P" pstack unset 'why synthesizer'`, which prints `why synthesizer: retired, nothing saved`. The next `roles` names only `architect runners`. `hermes -p "$P" pstack reset` clears it, and `config get plugins.entries.pstack.settings` shows `[]` for both keys.

## Gotchas

- A bare `hermes pstack set` writes the operator's default profile. Always pass `-p "$P"`.
- `inherit` takes no `@effort`. `hermes pstack set '<role>' inherit@high` exits 2.
- Role names must match exactly, commas and spaces included. A typo exits 2 with the list of roles.
- A cleared or reset role stays in the settings as `[]`, because Hermes deep-merges plugin settings and keeps a dropped key.
