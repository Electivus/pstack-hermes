# Dispatch planning

A user sees how each runner of a role will spawn. An `inherit` runner and a Hermes runner with a matching `model_map` option run through `delegate_task`. A `session` runner prints a `hermes pstack run` line ending in `(one-shot: the workstreams plugin is not enabled)` on a profile without the `workstreams` plugin, and `work_start` once that plugin is enabled, which [Session runners](./session-runners.md) covers. Other runners run through `hermes pstack run`, and the role table ends with the one command that adds the missing options.

## Sub-features

- `plan-inherit` shows `inherit  delegate_task`.
- `plan-run` shows `hermes pstack run (<reason>)` for a Hermes runner without an option, for `codex`, and for `claude`.
- `plan-option` shows `delegate_task option=<name>` once an option with the same provider, model and effort exists.
- `fix-line` ends the table with the `hermes config set` command that adds one option per unserved runner and switches the backend when needed.
- `delegation-line` reports the active backend and the option count.

## How to get to it (user POV)

- Run `hermes pstack roles` and read the `# delegation.backend:` line and the trailing `# to dispatch them through delegate_task:` line.
- Run `hermes pstack roles --role '<role>'` for the per-runner plan.
- Run `/pstack:setup-pstack`, whose step 6 shows the fix line and runs it on a yes.

## Driving it with pstack-verify

Preconditions:

- `"$V" doctor` exits 0 and `"$V" down` ran since the last journey.
- `E="$("$V" evidence dispatch-planning)"`.

- **Unserved runner.** Run `hermes -p "$P" config set delegation.backend model_map` and `hermes -p "$P" pstack set 'swarm workers' hermes:xai-oauth/grok-4.7@high`. Then run `hermes -p "$P" pstack roles > "$E/roles-before.txt"`. The `swarm workers` line ends in `(hermes pstack run)`. The table ends with `# no model_map option, ...` and a `# to dispatch them through delegate_task: hermes config set delegation.backends.model_map.options '[...]'` line naming `grok-4.7-high`.
- **Apply the fix in the profile.** Copy the command after `# to dispatch them through delegate_task: ` into `$E/fix-line.txt`. Run it with `-p "$P"` inserted after every `hermes`.
- **Served runner.** Run `hermes -p "$P" pstack roles --role 'swarm workers' | tee "$E/role-after.txt"`. It prints `hermes:xai-oauth/grok-4.7@high  delegate_task option=grok-4.7-high`. The full table no longer has the fix line.
- **Isolation.** Run `hermes pstack roles --role 'swarm workers' | tee "$E/default-profile-role.txt"`. The default profile's plan is unchanged.
- **Other kinds.** Run `hermes -p "$P" pstack roles --role 'swarm workers' --spec codex@high --spec claude | tee "$E/cli-kinds.txt"`. Both lines say `hermes pstack run`.
- **Idempotence.** Run the fix line from **Apply the fix** a second time, then `hermes -p "$P" config get delegation.backends.model_map.options`. It still holds one `grok-4.7-high` option.

## Gotchas

- The printed fix line starts with plain `hermes config set`. Run as printed, it rewrites the operator's default profile.
- An option whose entry holds an `api_key` makes the fix line name `hermes delegation config` instead of printing a command.
- `hermes pstack roles` reads delegation config at call time. A running session builds its `delegate_task` option list at start, so a session needs `/delegation model_map --now` before it sees new options.
