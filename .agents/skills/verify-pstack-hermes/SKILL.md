---
name: verify-pstack-hermes
description: "Use when you change the pstack-hermes plugin (the `hermes pstack` CLI, `/pstack`, skill registration, routing, runners) and must prove it works the way a user runs it. Drives this checkout inside an isolated Hermes profile with real providers and captures evidence."
---

# Verify pstack-hermes

pstack-hermes is a Hermes plugin. A user touches it through four surfaces: the `hermes pstack` CLI (roles, settings, detect, probe, run), the `/pstack` slash command, the `pstack:<name>` skills, and a routing section in the system prompt. Unit tests (`python3 -m unittest discover -s tests`) and the port lint (`python3 scripts/check_port.py`) check the code. They are not proof of behavior. This skill drives the checkout you are editing through the real `hermes` binary.

Every command runs in a dedicated Hermes profile, `pstackverify`, whose `plugins/pstack` is a symlink to your checkout. The profile has its own `config.yaml` and session store. When the default gateway serves `pstackverify`, both profiles share that gateway process. OAuth logins (`xai-oauth`, `openai-codex`, Claude) are read from the root `auth.json`, so real providers work without copying credentials. The profile's session model is `xai-oauth/grok-4.7`, so `inherit` means Grok inside it.

The helper is `scripts/pstack-verify` in this skill's directory. Run it from inside the checkout under test.

```bash
V="$(git rev-parse --show-toplevel)/.agents/skills/verify-pstack-hermes/scripts/pstack-verify"
P=pstackverify
```

## Launch

```bash
"$V" up                     # creates or reuses the profile, links it to this checkout, takes the lock
```

Ready means `"$V" doctor` exits 0. Each `hermes -p "$P" ...` call starts a CLI process. Hermes chat commands use the gateway serving the profile. A shared gateway can refuse new turns while it drains for a restart. The `codex:` and `claude:` runners use their own CLIs instead.

One checkout drives the profile at a time. `up` refuses with exit 3 when another checkout holds the lock. Wait for that run, or run `down` from that checkout. Never retarget the link by hand.

## Doctor

```bash
"$V" doctor
```

Read-only. It prints one `ok` or `FAIL` line per check and exits 1 on any failure. The checks are that the plugin link points at this checkout, this checkout holds the lock, pstack is enabled in the profile, `hermes plugins list` shows this checkout's `plugin.yaml` version, `hermes pstack roles --json` parses, and the profile sees `xai-oauth` credentials. Then it prints the first line of `hermes pstack skills`, which says whether the skills are the plugin's or an editable copy, then whether the `workstreams` plugin is enabled in the profile, and last the HEAD and branch under test. Run it first, and again whenever a result looks wrong.

## Drive

Always pass `-p "$P"`. A bare `hermes pstack ...` drives the operator's installed plugin and writes the operator's config.

| Surface | Command |
|---|---|
| Role table | `hermes -p "$P" pstack roles`, `--role '<role>'`, `--role '<role>' --spec <spec>`, `--json` |
| Settings | `hermes -p "$P" pstack set '<role>' <spec>...`, `unset '<role>'`, `budget <level>`, `reset` |
| Stored settings | `hermes -p "$P" config get plugins.entries.pstack.settings` |
| Delegation config | `hermes -p "$P" config set delegation.backend model_map`, `hermes -p "$P" config get delegation` |
| Runners | `hermes -p "$P" pstack detect`, `hermes -p "$P" pstack probe <spec>...`, `probe --roles` |
| Fan-out | `hermes -p "$P" pstack run --role '<role>' --brief "$E/brief.md" --out "$E" [--spec <spec>]... [--read-only] [--worktree] --cwd "$PWD"` |
| Workstreams plugin | `hermes -p "$P" plugins install Electivus/hermes-workstreams/workstreams --enable`, `plugins enable workstreams`, `plugins disable workstreams` |
| Slash command | `hermes -p "$P" chat -Q -q "/pstack"` |
| Editable skills | `hermes -p "$P" pstack skills`, `skills on`, `skills sync`, `skills off` |
| Skill index and system prompt | `hermes -p "$P" prompt-size --json` (offline, no model call) |

`hermes pstack roles` ends with a `hermes config set ...` line when a Hermes runner has no `model_map` option. That printed line has no `-p`. Insert `-p "$P"` before running it, or it rewrites the operator's delegation config.

The feature map in `features/` holds one recipe per feature. Read `features/README.md` first.

## Evidence

```bash
E="$("$V" evidence <feature-id>)"    # prints <checkout>/.verify-evidence/<UTC stamp>-<feature-id>/
```

Write every artifact of a run there: the exact command, stdout and stderr (`2>&1 | tee "$E/<step>.txt"`), exit codes (`${PIPESTATUS[0]}` after a pipe into `tee`), and a second read-only view of each side effect. `.verify-evidence/` is git-ignored.

Proof standards:

- Drive the CLI and slash command a user runs. Do not import `pstack_runner` or call plugin functions directly.
- A setting change is proven by `hermes -p "$P" config get plugins.entries.pstack.settings` and by the next `pstack roles` output, not by the `set` command's own echo.
- A `run` is proven by `summary.json`, each `<label>.md`, and the session id it records, not by the exit code alone.
- Prove isolation when a journey writes config. Show that `hermes pstack roles --role '<role>'` in the default profile did not change.
- If a model call reports `runtime_draining` with an empty session ID and zero tokens, no model turn ran. Record the result as inconclusive and retry the same check when the gateway accepts turns again.
- Model journeys hit real providers and cost a little quota. Keep briefs to one short answer.

## Cleanup

```bash
"$V" down       # pstack reset, delegation back to default, routing back on, workstreams plugin
                # disabled, removes run worktrees and their pstack/* branches under
                # .verify-evidence/, releases the lock
"$V" destroy    # down, then deletes the profile (rarely needed; the next `up` recreates it)
```

`down` never deletes `.verify-evidence/` or an editable skills copy. When the profile has a copy on, `down` parks it with `hermes pstack skills off`, and the next `skills on` restores it. It only removes git worktrees whose path is inside `.verify-evidence/`, so it never touches other worktrees. It does not stop the gateway. Run `down` after every run, failed ones included.

## Helpers

`scripts/pstack-verify` is the only helper. Its subcommands are `up [checkout]`, `doctor`, `evidence <name>`, `down` and `destroy`. Set `PSTACK_VERIFY_PROFILE`, `PSTACK_VERIFY_PROVIDER` and `PSTACK_VERIFY_MODEL` to use another profile name or session model. Give each parallel agent its own profile name, and set the variable inline on each command (`PSTACK_VERIFY_PROFILE=pstackverify-a "$V" up`) instead of exporting it. Agents in one Hermes session can share terminal state, and an exported name sends another agent's `down` to the wrong profile.
