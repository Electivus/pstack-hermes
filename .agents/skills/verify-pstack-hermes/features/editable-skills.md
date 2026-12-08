# Editable skills

A user runs `hermes pstack skills on` so that Hermes's background skill review and in-session `skill_manage` can change pstack's skills. The plugin copies its skills into a real directory in the profile, stops registering plugin skills, and tells new sessions to load with `skill_view("pstack:<name>")`, edit with `skill_manage` name `pstack/<name>`, and slash as `/<name>`. Plugin updates reach the copy only through `hermes pstack skills sync`. `off` parks the copy and brings the read-only plugin skills back, and `on` restores the copy with its edits.

## Sub-features

- `on` copies the checkout's skills to `$PH/skills/pstack`, a real directory with the marker `.pstack-edition`, and prints the editable contract.
- `status` prints the mode, the files the copy changed, name clashes, the `index` note and a newer-plugin line, and changes nothing.
- `load` serves `skill_view("pstack:<name>")` from the copy in a new session, and the skill index lists the copy.
- `edit` lets a session patch the copy with `skill_manage` name `pstack/<name>` and leaves the checkout unchanged.
- `sync` brings plugin changes into files the copy did not touch and keeps the copy's own edits.
- `off` parks the copy in `$PH/pstack/skills/saved`, new sessions get plugin skills again, and `on` restores the copy.
- `reload` makes `on`, `off` and a `sync` that wrote ask the running gateway to reload plugins, and prints its answer. A command that changes nothing asks nothing.
- `conflict` makes `on`, `off` and `sync` exit 2 and leave the path untouched when something pstack did not make sits at `$PH/skills/pstack`.

## How to get to it (user POV)

- Run `hermes pstack skills`, `hermes pstack skills on`, `hermes pstack skills sync` or `hermes pstack skills off` in a terminal.
- In a new session, load a skill with `skill_view(name="pstack:<name>")` or `/<name>`, and type `/pstack` for the start hint.
- Let the agent or the background skill review edit a pstack skill with `skill_manage`.

## Driving it with pstack-verify

Preconditions:

- `"$V" doctor` exits 0, its `pstack skills:` line is exactly `pstack skills: plugin, read-only` (no parked copy from an earlier run), and `"$V" down` ran since the last journey.
- `PH="$(dirname "$(hermes -p "$P" config path)")"` is the profile's home.
- `E="$("$V" evidence editable-skills)"`.
- `VER="$(sed -n 's/^version: *"\(.*\)"$/\1/p' plugin.yaml)"` is the checkout's plugin version.

- **On.** Run `hermes -p "$P" pstack skills on 2>&1 | tee "$E/on.txt"; echo "exit=${PIPESTATUS[0]}"`. Exit 0. The first line is `pstack skills: editable copy at $PH/skills/pstack (65 skills, from pstack $VER)` with `$PH` and `$VER` expanded, then `  edit: skill_manage name "pstack/<name>"` and `  slash: /<name>` among the contract lines. The last two lines are `# the running gateway reloaded pstack: new sessions use the copy` and `# open sessions keep the skills they loaded at start`. A `# no running gateway answered` or `# the running gateway did not reload plugins` line instead makes the following chat checks inconclusive until the gateway loads the change. The offline checks can still run. `ls -ld "$PH/skills/pstack" | tee "$E/live-ls.txt"` starts with `d`, not `l`, and `cat "$PH/skills/pstack/.pstack-edition"` prints `{"schema": 1}`. `diff -r -x .pstack-edition -x node_modules -x __pycache__ skills "$PH/skills/pstack" > "$E/copy-diff.txt"; echo "exit=$?"` exits 0.
- **Status.** Run `hermes -p "$P" pstack skills > "$E/status-1.txt"` twice, the second time into `status-2.txt`. Both exit 0 and `diff "$E/status-1.txt" "$E/status-2.txt"` is empty. With `index` at `entry`, the output has `# index: entry has no effect on the copy; every pstack skill is listed`.
- **Load.** Run `hermes -p "$P" prompt-size --json > "$E/prompt-editable.json"`. Every `skills_breakdown` entry for a pstack skill has a `path` under `$PH/skills/pstack/`, no entry is named `pstack:<name>`, and the pstack entries outnumber the two that `index: entry` lists in plugin mode. Then run `hermes -p "$P" chat -Q -q 'Call skill_view with name "pstack:how" and reply with only the value of its skill_dir field.' | tee "$E/load.txt"`. The reply is `$PH/skills/pstack/how`.
- **Edit.** Run `hermes -p "$P" chat -Q -q 'Edit the pstack skill how: in its SKILL.md replace the line "# How" with "# How (verify-marker)". Use skill_manage. Reply with only the name you passed to skill_manage.' | tee "$E/edit.txt"`. `grep -c 'verify-marker' "$PH/skills/pstack/how/SKILL.md"` prints 1, `git diff --exit-code -- skills/how/SKILL.md` exits 0, and `hermes -p "$P" pstack skills | tee "$E/status-edited.txt"` has the line `edited: how/SKILL.md`. The reply names `pstack/how`.
- **Slash.** Run `hermes -p "$P" chat -Q -q "/pstack" > "$E/slash-editable.txt" 2>&1`. The first line is ``pstack skills are an editable copy (`hermes pstack skills`); start with `/poteto-mode <task>`.`` and the fenced block starts with `load: skill_view("pstack:<name>")`.
- **Sync.** Make the copy look one plugin release old: run `printf 'old line\n' | tee -a "$PH/pstack/skills/base/why/SKILL.md" >> "$PH/skills/pstack/why/SKILL.md"` and `printf '{"version": "0.0.0"}\n' > "$PH/pstack/skills/base.json"`. `hermes -p "$P" pstack skills | tee "$E/status-stale.txt"` ends with `# the plugin is at $VER, the copy last matched 0.0.0: hermes pstack skills sync brings the plugin's skill changes in`. `hermes -p "$P" pstack skills sync | tee "$E/sync.txt"` prints `synced pstack 0.0.0 -> $VER: 1 updated, 0 merged, 0 kept local` and then either `# the running gateway reloaded pstack: new sessions see this sync` or one of the gateway warnings in **On**. With either result, check the files: `cmp skills/why/SKILL.md "$PH/skills/pstack/why/SKILL.md"` exits 0, and `grep -c 'verify-marker' "$PH/skills/pstack/how/SKILL.md"` still prints 1. A second `hermes -p "$P" pstack skills sync` prints `pstack skills: the copy already matches pstack $VER`.
- **Off.** Run `hermes -p "$P" pstack skills off 2>&1 | tee "$E/off.txt"; echo "exit=${PIPESTATUS[0]}"`. Exit 0, and the first line is `pstack skills: plugin, read-only; your copy is parked at $PH/pstack/skills/saved (1 edited, 0 added, 0 deleted)`, followed later by `# hermes pstack skills on brings it back`. A successful reload prints `# the running gateway reloaded pstack: new sessions use the plugin skills` and `# open sessions keep the skills they loaded at start`. Either gateway warning in **On** is also valid. In both cases, run the file and `prompt-size` checks: `test ! -e "$PH/skills/pstack"` succeeds, `grep -c 'verify-marker' "$PH/pstack/skills/saved/how/SKILL.md"` prints 1, and `hermes -p "$P" prompt-size --json > "$E/prompt-parked.json"` names `pstack:poteto-mode` and `pstack:setup-pstack` again, as in the plugin-mode skill index check.
- **Conflict.** With the copy parked, run `mkdir -p "$PH/skills/pstack/mine" && echo keep > "$PH/skills/pstack/mine/sentinel"`, then `hermes -p "$P" pstack skills on > "$E/conflict.txt" 2>&1; echo "exit=$?"`. Exit 2, and the output starts with `pstack: $PH/skills/pstack is a directory without a valid .pstack-edition marker, not a pstack edition`. `cat "$PH/skills/pstack/mine/sentinel"` prints `keep`, and `hermes -p "$P" pstack skills` starts with `pstack skills: conflict, ` and exits 0. Remove the sentinel directory with `rm -r "$PH/skills/pstack"`, which holds only what this step made.
- **Restore.** Run `hermes -p "$P" pstack skills on | tee "$E/restore.txt"`. The output lists `edited: how/SKILL.md`. Accept either the successful reload or a gateway warning as in **On**. In both cases, `grep -c 'verify-marker' "$PH/skills/pstack/how/SKILL.md"` prints 1.
- **Cleanup.** Run `"$V" down`. It parks the copy with `pstack skills off`, and `hermes -p "$P" pstack skills` then starts with `pstack skills: plugin, read-only; your copy is parked at`. To seed a fresh copy on the next run, delete the test copy with `rm -r "$PH/pstack/skills"`. Run that only in `$P`.

## Gotchas

- `chat -Q -q` sends turns to the gateway serving the profile. `register()` picks the skills mode when the plugin loads. The gateway reload that `on`, `off` and a writing `sync` ask for is what makes the next session see the new mode. After a `# no running gateway answered` or `# the running gateway did not reload plugins` line, retry the chat commands in Load, Edit and Slash after the gateway loads the change. The `prompt-size` check in Load runs offline. Do not restart a shared gateway just for this check. A session that is already open keeps the skills it loaded at start.
- `on` copies the checkout as it is on disk, uncommitted skill edits included, because the profile's plugin link points at the checkout.
- `"$V" down` never deletes a copy. It parks it, and the next `on` restores that copy with its edits instead of seeding a new one. Delete `$PH/pstack/skills` to start over.
- Editing `$PH/pstack/skills/base` and `base.json` by hand is only a way to simulate an older copy in this profile. sync trusts both.
- The load and edit checks depend on the model following the instruction. Treat a wrong reply as inconclusive and rerun once before reporting a failure. The file checks after them are the proof.
- While the copy is on, `/pstack:<name>` slash commands do not exist and the plugin-mode journey in `slash-skills-routing.md` does not apply.
