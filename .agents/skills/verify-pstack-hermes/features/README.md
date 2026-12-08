# pstack-hermes verification map

This directory is the maintained source for verifying the user-facing behavior of the pstack-hermes plugin. Read this index before driving anything, then use the matching feature file as the recipe.

## Baseline preconditions

- Run every command from inside the checkout under test.
- Set `V="$(git rev-parse --show-toplevel)/.agents/skills/verify-pstack-hermes/scripts/pstack-verify"` and `P=pstackverify`.
- Run `"$V" up`, then `"$V" doctor`, and require exit 0 with the expected HEAD and branch.
- Start from a reset profile. `"$V" down` leaves pstack settings at their defaults, `delegation.backend` at `default` with no `model_map` options, routing on, the `workstreams` plugin disabled, and the skills in plugin mode (it parks an editable copy, never deletes it).
- Model journeys need `xai-oauth` credentials in the root profile. `doctor` checks them.
- Never drive the default profile. Every `hermes` call carries `-p "$P"`.

## Driving conventions

- Create one evidence directory per feature with `E="$("$V" evidence <feature-id>)"`.
- Tee every command's stdout and stderr into `$E`. Record the exit code of a command piped into `tee` with `echo "exit=${PIPESTATUS[0]}"` right after the pipeline, because `$?` there is `tee`'s. Use `echo "exit=$?"` only after a command that is not piped.
- Treat every command as literal. Role names contain spaces and commas, so keep them quoted.
- Restore what a journey changes. Most journeys end with `"$V" down`.
- When `hermes pstack roles` prints a `hermes config set ...` fix line, insert `-p "$P"` before running it.

## Proof and skip reporting

- CLI proof includes the command, stdout, stderr, and exit code.
- A settings change needs a second read-only view: `hermes -p "$P" config get plugins.entries.pstack.settings` and the next `pstack roles` output.
- A journey that writes config also shows that the default profile's `hermes pstack roles --role '<role>'` output did not change.
- A fan-out run is proven by `summary.json`, every `<label>.md`, and the recorded session ids.
- Record the feature ID and the entry point used with every artifact.
- Report an unreachable path with the attempted command and the unmet precondition. Do not report a skipped entry point as verified through another path.

## Feature entry contract

Each feature file starts with an H1 title and one paragraph describing the user-visible behavior. It then uses exactly four H2 sections in this order.

1. `Sub-features` lists short IDs with one line for each behavior.
2. `How to get to it (user POV)` lists every user entry point.
3. `Driving it with pstack-verify` starts with `Preconditions:` and uses labeled bullets that pair each user action with an exact command and observable result.
4. `Gotchas` lists traps that can waste or invalidate a verification run.

Keep implementation details out of the map. Name only user paths, commands, required state, and observable proof.

## Features

- [Roles and settings](./roles-and-settings.md) covers the role table and the `set`, `unset`, `budget` and `reset` commands.
- [Dispatch planning](./dispatch-planning.md) covers how each runner spawns and the `model_map` fix line.
- [Detect and probe](./probe-and-detect.md) covers runner discovery and the one-turn PONG check.
- [Run fan-out](./run-fanout.md) covers `hermes pstack run` with parallel runners, worktrees, and output files.
- [Session runners](./session-runners.md) covers `session` specs, the `work_start` call they print, and the one-shot run where no workstream can start.
- [Slash command, skills, and routing](./slash-skills-routing.md) covers `/pstack`, the skill index, and the routing section.
- [Editable skills](./editable-skills.md) covers `hermes pstack skills` with `on`, `sync` and `off`, and loading and editing the copy in a session.
