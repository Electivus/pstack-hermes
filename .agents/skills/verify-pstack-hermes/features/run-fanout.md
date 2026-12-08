# Run fan-out

A user, usually the parent agent, sends one brief to every runner of a role in parallel and collects one reply file per runner plus a summary. Writers get one git worktree and branch each.

## Sub-features

- `run-role` runs every runner of a role.
- `run-spec` runs given specs in place of the role's runners (`--spec`, repeatable).
- `run-only` runs chosen 1-based entries of the role (`--only 1,3`). An entry the role does not have, or a malformed one, exits 2 with a `pstack:` message that names the valid range, and the run creates no output directory.
- `run-worktree` gives each runner its own worktree and `pstack/<out-dir-name>-<label>` branch.
- `run-read-only` adds a read-only note above the brief.
- `run-worker-line` writes `Read <poteto-mode folder>/worker.md before anything else.` as the first line of every runner's brief, unless the brief already has such a line. A Codex or Claude runner on a code role gets the poteto-agent preamble above it. `--organic` drops the worker.md line and the preamble. The read-only note and a Codex or Claude runner's note on where the skill files live still go above the brief.
- `run-worker-folder` names the plugin's `skills/poteto-mode` in the worker.md line, or the editable copy's `poteto-mode` while the profile serves a copy that has `poteto-mode/worker.md`.
- `run-outputs` writes `<label>.brief.md`, `<label>.md`, `<label>.log` and `summary.json`, and prints one status line per runner with its session id.

## How to get to it (user POV)

- Run `hermes pstack run --role '<role>' --brief <file> [--out <dir>] [--spec <spec>]... [--only <n,...>] [--read-only] [--worktree] [--skill <name>]... [--cwd <dir>] [--timeout <s>] [--json]`.
- The parent agent runs it per the Spawning section of `pstack:poteto-mode`, with `terminal(background=true, notify=true)`.

## Driving it with pstack-verify

Preconditions:

- `"$V" doctor` exits 0 and `"$V" down` ran since the last journey.
- `E="$("$V" evidence run-fanout)"`.
- Write the brief: `printf 'Run %s in your working directory, then reply with exactly one line: VERIFY-OK <branch name>\n' '`git rev-parse --abbrev-ref HEAD`' > "$E/brief.md"`.

- **Fan out with worktrees.** Run `hermes -p "$P" pstack run --role 'swarm workers' --spec hermes:xai-oauth/grok-4.7 --spec hermes:openai-codex/gpt-6.1-terra --brief "$E/brief.md" --out "$E" --worktree --cwd "$PWD" --timeout 600 2>&1 | tee "$E/run-stdout.txt"; echo "exit=${PIPESTATUS[0]}"`. It prints `pstack run: role=swarm workers out=$E`, then one `ok   <label> [<spec>] <s>s -> <file> session=<id> cwd=<worktree>` line per runner, and exits 0.
- **Replies.** Read `"$E"/a-xai-oauth-grok-4.7.md` and `"$E"/b-openai-codex-gpt-6.1-terra.md`. Each holds `VERIFY-OK pstack/<evidence-dir-name>-<label>`, which proves each runner ran in its own branch.
- **Summary.** Run `python3 -c "import json,sys; d=json.load(open(sys.argv[1])); print([(r['label'], r['ok'], bool(r['session_id'])) for r in d['results']])" "$E/summary.json" | tee "$E/summary-check.txt"`. Every entry is `ok` with a session id.
- **Worktrees exist.** Run `git worktree list | grep "$E" | tee "$E/worktrees.txt"`. One worktree per runner, on its `pstack/...` branch.
- **Read-only note.** Run the same command with `--read-only` and without `--worktree`, using `--out "$E/ro"`. `head -3 "$E"/ro/a-*.brief.md` shows the `Read ... worker.md before anything else.` line, a blank line, and `READ-ONLY TASK.`. Every `"$E"/a-*.brief.md` of the fan-out step starts with the same worker.md line. `<folder>` is `skills/poteto-mode` of the checkout while the profile serves the plugin's skills.
- **Organic.** Run the fan-out command with `--organic` and `--out "$E/organic"`. `cmp "$E/brief.md" "$E"/organic/a-xai-oauth-grok-4.7.brief.md` prints nothing. A Codex or Claude runner still gets the note that says where the skill files live.
- **Organic and read-only.** This step needs `codex CLI: found` in `detect`. Run `hermes -p "$P" pstack run --role 'swarm workers' --spec hermes:xai-oauth/grok-4.7 --spec codex --brief "$E/brief.md" --out "$E/organic-ro" --organic --read-only --cwd "$PWD" --timeout 600`. `a-xai-oauth-grok-4.7.brief.md` holds `READ-ONLY TASK.`, a blank line and the brief. `b-codex.brief.md` holds the note that names `<checkout>/skills/<name>/SKILL.md`, a blank line, `READ-ONLY TASK.`, a blank line and the brief. Neither has a worker.md line.
- **Worker line from an editable copy.** Run `PH="$(dirname "$(hermes -p "$P" config path)")"` and `hermes -p "$P" pstack skills on`, then the read-only command with `--out "$E/copy"`. `head -1 "$E"/copy/a-*.brief.md` prints `Read $PH/skills/pstack/poteto-mode/worker.md before anything else.` with `$PH` expanded. Run `mv "$PH/skills/pstack/poteto-mode/worker.md" "$E/worker.md.aside"` and the command again with `--out "$E/copy-no-worker"`. Its line names the checkout's `skills/poteto-mode/worker.md`. Run `mv "$E/worker.md.aside" "$PH/skills/pstack/poteto-mode/worker.md"` and `hermes -p "$P" pstack skills off`.
- **Cleanup proof.** Run `"$V" down`, then `git worktree list | grep -c "$E"`. It prints `0`, and `"$E"/*.md` still exist.

## Gotchas

- Worktree branches are named from the `--out` directory's basename. Two runs with the same basename (for example `--out .../run`) collide on `git worktree add -b`. Use `--out "$E"`, whose basename is unique.
- Hermes runner sessions belong to the verification profile even when it shares a gateway with the default profile.
- Hermes runners in `hermes pstack run` are one-shot sessions stored with source `tool`. They get no background memory or skill review. A `session` spec runs the same way here, and the run says so. [Session runners](./session-runners.md) covers it.
- Only `hermes pstack run` writes the worker.md line, the preamble and the notes. A `delegate_task` task or a `work_start` call gets the brief as its author wrote it, so there the line depends on the author following the Spawning section of `pstack:poteto-mode`.
- The default `--timeout` is 1800 s per runner. A short brief finishes in under a minute.
