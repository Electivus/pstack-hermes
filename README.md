# pstack for Hermes

A port of [poteto's pstack](https://github.com/cursor/plugins/tree/main/pstack) (Lauren Tan, MIT) from Cursor to [Hermes Agent](https://hermes-agent.nousresearch.com/docs/). Same playbooks, principles, and multi-model review. Hermes mechanisms underneath.

> if you want to go fast, go deep first. pstack helps you write less, but higher quality code.

The port tracks `cursor/plugins` `pstack/` at the revision pinned in [`upstream.json`](upstream.json). It also carries two skills, `deslop` and `verify-this`, from `cursor-team-kit/` in the same repository, pinned there as a second component. [`PORTING.md`](PORTING.md#syncing-with-upstream) explains how to sync with upstream, and `python3 scripts/upstream.py diff --component pstack -- <file>` shows what the port changed in a file. The upstream README at the pin is kept at [`docs/UPSTREAM-README.md`](docs/UPSTREAM-README.md).

## Install

```bash
hermes plugins install Electivus/pstack-hermes --enable
```

Hermes clones the repository from GitHub, scans it, installs it in the active profile, and enables it there. `hermes -p <profile> plugins install ...` picks another profile. Write `Electivus/pstack-hermes` in full. The Hermes plugin catalog lists other pstack ports under the bare names `pstack` and `pstack-hermes`, so a bare name installs one of those. To install one exact commit, add `--ref <40-character commit SHA>`.

Or clone (or symlink) a checkout to `$HERMES_HOME/plugins/pstack`, where `$HERMES_HOME` is the profile's home (`~/.hermes` for the default profile), and run `hermes plugins enable pstack`. Hermes scans only what `hermes plugins install` fetches, so it does not scan a checkout you put there yourself. Either way the plugin takes effect in the next session.

pstack needs no other plugin. The optional `workstreams` plugin runs the code roles' delegates as persistent sessions, and [Session runners](#session-runners) says how to add it.

Then, in a new session:

```
/pstack                          # role table and quick help
/pstack:setup-pstack             # pick models per role (optional, see below)
/pstack:poteto-mode <task>       # the main entry point
```

`hermes -s pstack:poteto-mode` preloads poteto-mode for a whole session, the Hermes counterpart of Cursor's sticky custom mode.

### What the installer shows

Hermes first warns that the source is custom and unreviewed, not from the Hermes catalog. Every `owner/repo` install gets that warning, because no catalog maintainer has reviewed the repository.

Then Hermes scans the tree for text that often means harm, such as download-and-run commands, root commands, hidden Unicode, or reads of credential files. A high finding makes the verdict caution, and a critical one makes it dangerous. The scan of this repository finds neither, so the verdict is safe and the install goes ahead without a question. The scan still counts about a hundred medium and low findings, which leave the verdict safe and which the installer does not print. They come from code and tests that start subprocesses, shell substitutions in the verification guide under `.agents/`, relative links such as `../..` between skills, the Unicode, escape and `.bashrc` cases that the statechart tests exercise, mentions of `AGENTS.md`, loopback addresses, `npm install` lines, and the repository's file count. On a checkout, `hermes plugins validate .` prints the verdict on its `security scan` line.

If a later commit or a later Hermes turns the verdict to caution, the installer prints each finding with its file and line. In a terminal it then asks whether to install anyway. Without a terminal it refuses, and only `--force` installs. Before you say yes or pass `--force`, open each high finding at its file and line and check that it is skill text or a test, not the plugin's own code. That code is `__init__.py`, `pstack_runner.py` and `pstack_skills.py`. When Hermes loads the plugin, it registers the skills, the Benny blueprints, the `hermes pstack` and `/pstack` commands, and the system-prompt sections, and registers no tools or hooks. Hermes refuses a dangerous verdict even with `--force`.

Loading the plugin runs only that registration. pstack runs commands when you use it. `hermes pstack run` and `hermes pstack probe` start Hermes, Codex or Claude processes with your permissions, and `--read-only` does not sandbox the runner. It adds a note to the brief, and for a Claude runner it stops reporting the runner's permission denials as problems.

## What you get

- **Every pstack skill**, registered as `pstack:<name>` (read-only plugin skills, slash form `/pstack:<name>`), or as an editable copy that Hermes's self-improvement can change (see [Editable skills](#editable-skills)). poteto-mode routes to its playbooks and to the rest of the skills as steps need them. See [`docs/guide/`](docs/guide/README.md) for the walkthrough.
- **A routing hint** in the system prompt telling the agent when to load `pstack:poteto-mode`. Turn it off with `hermes config set plugins.entries.pstack.settings.routing false`.
- **A small skill index.** Upstream hides every skill but setup-pstack from model auto-invocation. Here only `pstack:poteto-mode` and `pstack:setup-pstack` appear in `<available_skills>`. The rest load by name, by slash command, or from poteto-mode. Set `index: all` to list everything.
- **`hermes pstack`**, the per-role runner CLI that replaces Cursor's per-`Task` model slugs.
- **Benny automation blueprints** (`/blueprint pstack:benny-triage`, `/blueprint pstack:benny-reproduce`) for the issue-triage and reproduce-and-fix bots, on Hermes cron. Set up with `/pstack:setup-benny`.

## Editable skills

Hermes serves plugin skills read-only, so neither `skill_manage` nor the background skill review can change a pstack skill. `hermes pstack skills on` copies the skills into the profile, where both can edit them. The plugin keeps the rest: the `hermes pstack` CLI, routing, `/pstack`, settings, and the Benny blueprints.

```
$ hermes pstack skills on
pstack skills: editable copy at $HERMES_HOME/skills/pstack (63 skills, from pstack 0.15.36+hermes.3)
  load: skill_view("pstack:<name>")
  edit: skill_manage name "pstack/<name>"
  slash: /<name>
# index: entry has no effect on the copy; every pstack skill is listed
# the running gateway reloaded pstack: new sessions use the copy
# open sessions keep the skills they loaded at start
```

The CLI prints real paths, and `$HERMES_HOME` stands for the profile's home here. Each command works on the profile that `hermes -p <profile>` selects. `hermes pstack skills` (or `skills status`) prints the current mode and never changes anything.

In a new session with the copy:

- `skill_view("pstack:<name>")` loads the copy at `$HERMES_HOME/skills/pstack/<name>/`, so skills that load each other as `pstack:<name>` keep working.
- `skill_manage` edits a skill with the name `pstack/<name>` and rejects `pstack:<name>`. The name stays exact when another of your skills is also called `<name>`, and `hermes pstack skills` lists each such clash.
- The slash form is `/<name>`, for example `/poteto-mode <task>`. `/pstack` still prints the role table.
- The skill index lists every pstack skill. The `index` setting applies only to plugin skills.
- A `pstack.skills` system-prompt section gives the agent these names, with `routing` on or off.
- The copy holds every skill file byte for byte, without `node_modules` and `__pycache__`. A link that leaves the skills tree, such as `../../automations/benny/` in `setup-benny`, still means a path in the plugin, and the `pstack.skills` section gives the agent the plugin directory. The poteto-mode scripts install their own `node_modules` in the copy on first run.

`on`, `off`, and a `sync` that changed something ask the running gateway to reload its plugins, so the new sessions it serves, Desktop chats and `hermes chat` included, pick up the change. Open sessions keep the skills they loaded at start. When no gateway answers, or it does not reload, the command says so, and `hermes gateway restart` applies the change.

### Bring plugin updates in with sync

`hermes plugins update pstack` updates the plugin, not your copy. After an update, `hermes pstack skills` ends with a line like this one, and the `pstack.skills` section tells the agent the same:

```
# the plugin is at 0.15.40+hermes.1, the copy last matched 0.15.36+hermes.3: hermes pstack skills sync brings the plugin's skill changes in
```

`hermes pstack skills sync` compares each file the plugin changed against the plugin tree the copy last matched, which pstack keeps in `$HERMES_HOME/pstack/skills/base`:

- A file the copy never changed takes the plugin's version, and a file the plugin dropped goes away.
- A file that both sides changed merges with `git merge-file` when the edits do not overlap.
- Anything else stays as the copy has it, including a directory, a symlink or a file of yours where the plugin's file would go. sync prints `kept local: <path>` with a `diff` command that compares the plugin's version with yours. When either side has no plain file at that path, it says what each side holds there instead, with the `ls` command that shows it.

A kept file comes up at every sync, because its base stays at the plugin version the copy last matched. It stops coming up once sync can bring the plugin's change in: the copy holds the plugin's file, you undo your edit, or your edit no longer overlaps the plugin's. To keep your version as it is, run `hermes pstack skills sync --resolved <path>` with the path sync printed. sync then counts the plugin's version as matched and leaves your file alone. A sync that only reports kept files writes nothing to the copy. When the plugin is at a version other than the one the copy last matched, as on the first sync after `hermes plugins update pstack`, that sync still records the plugin's version and asks the running gateway to reload. At the same version it asks no gateway to reload.

A second sync in a row changes no file in the copy or in its base and asks no gateway to reload. While a kept file is pending, it reports that file again and rewrites `$HERMES_HOME/pstack/skills/base.json`, which records the version, with the same bytes. If an agent changes a file that sync is about to write, sync leaves the agent's version, prints `changed during sync, not applied: <path>`, and the next sync takes that file up again.

### See what the copy changed

`hermes pstack skills` lists the files the copy changed against that base (`edited:`, `added:`, `deleted:`) and prints the command that shows every difference:

```bash
diff -ru "$HERMES_HOME/pstack/skills/base" "$HERMES_HOME/skills/pstack"
```

The diff also lists `.pstack-edition`, the file that marks the directory as a copy pstack made.

To send an edit back to the port, apply it from the root of a checkout of this repository at the version the copy last matched, then open a pull request:

```bash
diff -u "$HERMES_HOME/pstack/skills/base/how/SKILL.md" "$HERMES_HOME/skills/pstack/how/SKILL.md" | patch skills/how/SKILL.md
```

Copy an added file with `cp`.

### Turn it off

`hermes pstack skills off` moves the copy to `$HERMES_HOME/pstack/skills/saved`, and new sessions use the plugin skills again. `hermes pstack skills on` moves it back with every edit. A second `on` or `off` changes nothing, and neither one deletes a file. If `$HERMES_HOME/skills/pstack` or the saved path holds something pstack did not make, such as your own directory or a symlink, `on`, `off`, and `sync` exit 2 and touch nothing. `hermes pstack skills` then names the path and the fix.

If you disable or remove the plugin, the copy stays in `$HERMES_HOME/skills/pstack` as plain skills. `hermes pstack`, `/pstack`, routing, and the `pstack.skills` section go away with the plugin, and the `../../` links no longer resolve. To remove the copy and pstack's state for it:

```bash
rm -r "$HERMES_HOME/skills/pstack" "$HERMES_HOME/pstack/skills"
```

## Roles and runners

Upstream pins a model per role in a Cursor rule file. Here each role holds a list of **runner specs**:

| Spec | Runs on |
|---|---|
| `inherit` | the session's own model (`delegate_task`, or `hermes chat` with no override). A `delegate_task` child follows the route the delegation config gives a task without an option, which is a `model_map` `default` option, a `profile_routes` `default` profile, or a `delegation.provider`/`delegation.model` pin |
| `hermes:<provider>/<model>[@effort]` | a Hermes subprocess on any configured provider, e.g. `hermes:copilot/gpt-5.5@high`, or a `delegate_task` child when a `model_map` option has its provider, model and effort |
| `session[:<provider>/<model>][@effort]` | one turn of a Hermes subprocess on that provider and model, or on the profile's default model for `session` alone. With the optional `workstreams` plugin, a workstream instead, a real Hermes session that the agent starts with `work_start`. Only the `feature, refactoring`, `bug-fix`, `perf-issue`, `hillclimb` and `hardest tasks` roles take it, and it is their default |
| `codex[:<model>][@effort]` | the Codex CLI (`codex exec` in its workspace-write sandbox, for reviews too) |
| `claude[:<model>][@effort]` | the Claude Code CLI (`claude -p` in auto mode, for reviews too) |

A Hermes runner (`hermes:` or `session`) spells its provider and model like a Hermes route id. The provider ends at the first `/`, so a named custom provider is `hermes:custom:lab/qwen3`. The model keeps `/` and an `@` suffix that holds a digit, as in `hermes:vertex/claude-opus-4@20250514`. A letters-only suffix after the last `@` is the effort, and a typo there is an error. Hermes runners take the Hermes levels `none` (reasoning off), `minimal`, `low`, `medium`, `high`, `xhigh`, `max` and `ultra`. `codex` and `claude` take `low` to `max`. As in Hermes, an effort reads in any case, and `false` or `disabled` means `none`. pstack saves the lowercase name. The budget and the effort bumps in `pstack:poteto-mode` stay on `low` to `max`, so a spec at `none`, `minimal` or `ultra` keeps it.

The five code roles default to `session`. Code work then runs as one turn of a Hermes subprocess, with no other plugin installed. With the optional `workstreams` plugin it runs in a workstream, a session that you can open and that the agent follows up with `work_send`, and Hermes's background review learns from it (see [Session runners](#session-runners)). Every other role defaults to `inherit`. Panel roles (`interrogate reviewers`, `arena runners`, `arena cross-judge pool`) default to two `inherit` entries, which gives independent samples but no model diversity. Arena's judge never runs on your session's model family, so the default `arena cross-judge pool` skips the judge. Add other families to get poteto's adversarial signal:

```bash
hermes pstack detect                                   # what this machine can run
hermes pstack probe hermes:copilot/gpt-5.5 codex       # one-turn PONG check each, plus its delegate_task route if any
hermes pstack set "interrogate reviewers" inherit hermes:copilot/gpt-5.5 codex@high
hermes pstack budget large                             # default effort for specs without @effort
hermes pstack roles                                    # show the result
hermes pstack probe --roles                            # recheck the runners of every active role, e.g. after a provider change
```

Seven roles that no skill spawns on any more (`how explorer`, `how explainer`, `why investigators`, `why synthesizer`, `architect runners`, `reflect tooling` and `reflect judgment, divergent, synthesizer`) are gone from the table. A profile that saved a value for one keeps working. `hermes pstack roles` ignores the value and prints one line naming it, and `hermes pstack unset '<role>'` clears it. `set` and `roles --role` refuse the name.

Skills dispatch through one procedure, the **Spawning** section of `pstack:poteto-mode`. `hermes pstack roles --role <role>` prints one line per runner saying how it spawns. `inherit` runners use `delegate_task`. A Hermes runner uses `delegate_task` too, with the per-task `option` of the Model routes backend from the official `advanced-delegation` plugin, when `delegation.backend` is `model_map` and an option has the runner's provider, model and reasoning effort. Hermes builds the option list when a session starts, so a change reaches `delegate_task` after `/delegation model_map --now` or in a new session. A `session` runner uses `work_start` when the optional `workstreams` plugin is enabled. Anything else, a `session` runner without that plugin included, goes through `hermes pstack run --role <role> --brief <file>`, which runs every runner in parallel (optionally one git worktree each with `--worktree`) and writes `<label>.md` per runner plus `summary.json`. Settings live in `plugins.entries.pstack.settings` and show up in the desktop app's plugin settings.

A code role's Hermes runners of `hermes pstack run`, and its `work_start` calls when the `workstreams` plugin is enabled, preload `pstack:poteto-agent`, so keep that skill enabled, because with it in `skills.disabled` such a runner fails at once with `Hermes couldn't start the model connection: unknown_skill` and `work_start` is refused with `session.create: unknown_skill`.

### Session runners

A `session` runner works with pstack alone. It runs one-shot, as one turn of a Hermes subprocess on the spec's provider, model and effort, or on the profile's default model for `session` alone. `hermes pstack roles --role <role>` prints the line the agent runs:

```text
session  hermes pstack run skills=["pstack:poteto-agent"] (one-shot: the workstreams plugin is not enabled)
```

The agent writes the brief to a file and runs `hermes pstack run --role <role> --brief <file>`. The run ends with `# a-session ran one-shot: the workstreams plugin is not enabled`. The runner's reply is in `<label>.md`, and `summary.json` records the result, the session id and, in `note`, why it ran one-shot. A one-shot runner takes no follow-up turn. `hermes pstack roles` adds two lines under its table. One lists the session runners that run one-shot, and one starts with `# optional, to run them as workstreams:` and holds the command that installs the plugin below. Nothing else is needed for the code roles to work.

#### Optional: persistent sessions with the workstreams plugin

The [`workstreams` plugin](https://github.com/Electivus/hermes-workstreams) turns a `session` runner into a workstream, a session you can watch. Install it in the same profile:

```bash
hermes plugins install Electivus/hermes-workstreams/workstreams --enable
```

On a profile that already has it installed, `hermes plugins enable workstreams` is enough. The tools of the plugin reach the sessions you start after that. pstack asks Hermes whether the plugin is enabled through `ctx.has_plugin("workstreams")`, the plugin API's runtime check for another plugin, and imports nothing from it. pstack keeps the role, the spec, the budget and the brief, and the plugin owns the session. `hermes pstack roles --role <role>` then prints the call:

```text
session:copilot/gpt-5.5@high  work_start provider=copilot model=gpt-5.5 reasoning=high skills=["pstack:poteto-agent"] (follow-up turns: work_send)
```

The agent calls `work_start` with those arguments, the brief as `instructions`, the repo as `cwd`, and `worktree=true` for a writer. A plain `session` prints only `skills=`, and the workstream then runs on the profile's model, at the effort of the plugin's `reasoning` setting when it has one and the profile's otherwise. The workstream shows in the desktop sidebar under its folder and in session search. It has the profile's memory, and Hermes's normal background memory and skill review applies to it as to any interactive session. Its report comes back to the chat as an update. `work_read` returns the whole report, `work_send` gives the workstream its next turn, `work_list` lists the chat's workstreams, and `work_cleanup` removes a merged worktree. Panels and the other roles keep their disposable runners.

With the plugin enabled, a `session` runner still runs one-shot in two cases, and the run prints the reason.

- The agent is a workstream or a `delegate_task` child. The plugin starts no workstream from either. The agent sends the line through `hermes pstack run`.
- You run `hermes pstack run` on the runner yourself. `work_start` is an agent tool, so a terminal command cannot call it. The run ends with a line such as `# a-session ran one-shot: hermes pstack run starts no workstream (the agent of a chat starts one with work_start)`.

Two limits come from the plugin. A chat runs three workstreams at a time by default, and `work_start` refuses a start past that limit. `hermes config set plugins.entries.workstreams.settings.max_running <n>` changes it. A workstream follows the profile's approval policy, so a command that needs approval waits for you in the workstream's chat.

### Delegation routes and probes

pstack reads `delegation.backend`, `delegation.backends.model_map`, `delegation.backends.profile_routes`, `delegation.provider`, `delegation.model`, `delegation.base_url` and `delegation.fallback_providers` through `hermes_cli.config`, since no plugin context call returns them, and never writes them. When a Hermes runner has no option yet, `hermes pstack roles` ends with the command that adds one per runner, keeps the existing options, and switches the backend if needed. Running it twice changes nothing. `/pstack:setup-pstack` asks before running it:

```bash
hermes config set delegation.backends.model_map.options '[{"name": "gpt-5.5-xhigh", "description": "gpt-5.5 on copilot, xhigh reasoning. Added by pstack.", "provider": "copilot", "model": "gpt-5.5", "reasoning_effort": "xhigh"}]' && hermes config set delegation.backend model_map
```

A runner that an option serves can pass as its own process and still fail as a `delegate_task` child, because the child resolves the option's route, which can also set `base_url`, `api_key`, `api_mode`, `service_tier` and `fallback_providers`. So `hermes pstack probe` prints two lines for it. The `hermes pstack run` line probes the process. The `delegate_task option=<name>` line starts a fresh one-shot Hermes session that sends one task on that option and reads the `delegate_task` result, so it tests an option the moment it is saved:

```text
ok   hermes:xai-oauth/grok-4.7@low  hermes pstack run  8.8s  roles: swarm workers
FAIL hermes:xai-oauth/grok-4.7@low  delegate_task option=grok-4.7-low  13.5s  delegate_task refused: service_tier 'ultrafast' is not available for model 'grok-4.7' on provider 'xai-oauth'. Omit service_tier or choose a model/provider that offers it.  roles: swarm workers
```

That line also fails when the child fails, answers wrong, or runs on a fallback provider in the option's place.

An `inherit` runner gets the same pair of lines when a task without an option runs somewhere other than the session's route, and its `delegate_task (<route>)` line names that route. On the `default` backend, Hermes reports no route for the child, so that line proves that the configured route answers a task, never which model answered. The model name in a result is the child's current model field, which need not be the model that served the request. `delegation.request_overrides` can name another model, and a provider such as Nous's free tier or an aggregator can pick the model itself. When `delegation.fallback_providers` is set, a fallback model can also answer in the pin's place, and the probe ends with a `#` line that says so.

A `session` runner gets one `hermes pstack run` line, the same one-shot check of its provider, model and effort. The probe starts no workstream, and its last line says whether the `workstreams` plugin is enabled:

```text
ok   session:xai-oauth/grok-4.7@low  hermes pstack run  2.5s
# the workstreams plugin is not enabled, so session runners run one-shot through hermes pstack run, as this probe ran them
```

With the plugin enabled, the last line reads `# the workstreams plugin is enabled, so a chat starts session runners with work_start. This probe ran them one-shot and started no workstream`.

## How Cursor mechanisms map

The full contract is [`PORTING.md`](PORTING.md). The short version:

| Cursor | Hermes |
|---|---|
| `Task` subagents, `subagent_type`, per-task `model` | roles + `delegate_task` (per-task `option`) / `hermes pstack run` / `work_start` (optional `workstreams` plugin) |
| `poteto-agent`, `comment-sicko` agents | skills `pstack:poteto-agent`, `pstack:comment-sicko` loaded by the delegate's brief. On a code role, Hermes runners of `hermes pstack run` and `work_start` preload `pstack:poteto-agent` |
| cloud agents | local delegates, isolated by git worktrees |
| `AskQuestion` | `clarify` |
| agent transcripts | `session_search`, `hermes sessions export` |
| `/loop` | Hermes `/loop` for timed ticks, `/goal` for run-until-done |
| `~/.cursor/rules/pstack-models.mdc` | `hermes pstack set` / `budget` |
| `.cursor/skills/` | `<repo>/.agents/skills/` (after `hermes skills trust`), or `skill_manage` |
| Cursor Automations, Slack actions | Hermes cron jobs and blueprints, the Slack gateway or a connector |
| `cursor-team-kit` deslop / verify-this / control-ui / control-cli, built-in create-skill | `pstack:deslop` and `pstack:verify-this` (carried from `cursor-team-kit`), `browser_exec` (`computer_use` for native apps and Electron without CDP), `terminal` pty, the optional Hermes skill `hermes-agent-skill-authoring` |

## Development

```bash
python3 scripts/check_port.py --base origin/main  # port lint: Cursor leftovers, skills from outside pstack, mechanical rules, conflict markers, pin, version bump (fetches upstream when a loaded file changed, the version did not, and a pin moved)
python3 -m unittest discover -s tests            # plugin, runner, lint, and sync tests
python3 scripts/check_forbidden.py                # fails on a tracked .env, key, database or file over 1 MiB
python3 scripts/upstream.py check                # coverage, map, and version against upstream at the pin (fetches it)
(cd skills/poteto-mode/scripts && bun install && bun test && bun run typecheck)
(cd skills/statechart/scripts && npm install --no-package-lock && npm test)  # Node 22.18 or later; skips TLC and live Lean unless TLA2TOOLS and LEAN_SYSROOT are set
hermes plugins validate . && hermes plugins doctor .
```

`.github/workflows/ci.yml` runs the lint, the tests, and `upstream.py check` in its `python` job, the bun scripts in its `scripts` job, `scripts/check_forbidden.py` in its `check-forbidden` job, and the statechart suite in its `statechart` job, on every pull request and on every push to `main`. `.github/workflows/upstream.yml` also runs `upstream.py check` and adds a `sync --dry-run` report for each component to the job summary on the same triggers and every Monday, so upstream drift shows up without anyone asking. A dry run that fails on upstream's side fails the Monday run but not a pull request. The last line needs a Hermes install, so run it locally.

`.github/repository-policy.json` holds the GitHub settings of this repository: the merge methods, the Actions policy, and three rulesets. One ruleset protects `main`, one protects `v*` tags, and one rejects a push that adds a `.env` file, a key file, a database file, or a file over 1 MB. GitHub accepts that push ruleset only in a private repository, so the script skips it in a public one, and the `check-forbidden` job of `ci.yml` (`scripts/check_forbidden.py`) fails a pull request whose tree has such a file. `docs/going-public.md` gives the order of the steps to open the repository. A repository admin applies the policy with `python3 scripts/apply_repo_policy.py Electivus/pstack-hermes`. The script writes by default, so run it with `--dry-run` first, which sends only reads and prints each write without making it. The script refuses a policy that sets `visibility` or `private`, because no script changes the visibility of a repository. The policy makes the ruleset on `main` require the `python`, `scripts` and `check-forbidden` jobs of `ci.yml`; until it is applied, the live ruleset requires only `python` and `scripts`. Apply it only after `check-forbidden` has passed on `main`, as `docs/going-public.md` describes. If you rename any of those jobs, update the policy and apply it again. Every `uses:` in the workflows names a full commit SHA with its tag in a comment, and Dependabot opens a pull request each Monday when one of those actions has a new release.

## Known gaps

- Slash commands such as `/loop` and `/goal` are typed by the operator. The agent hands over the exact line, it cannot arm them itself.
- `delegate_task` children cannot be resumed and cannot spawn their own `delegate_task` children. Nested fan-out goes through `hermes pstack run`.
- With the `workstreams` plugin, a workstream cannot start another workstream, and neither can a `delegate_task` child. A `session` runner that either one spawns runs one-shot through `hermes pstack run`, so only the chat that runs the playbook gets persistent code delegates.
- Benny polls Slack on a cron schedule. Slack cannot push events to a Hermes webhook route directly.

## License and attribution

pstack is poteto's (Lauren Tan) work, published in `cursor/plugins` under the MIT license. The skills, the guide, the scripts under `skills/` and the images are hers, © 2026 Lauren Tan. The root [`LICENSE`](LICENSE) is upstream's `pstack/LICENSE`, carried unchanged, so its copyright line names her.

The `deslop` and `verify-this` skills come from Cursor's `cursor-team-kit` plugin, MIT, © 2026 Cursor. Each of those skill folders carries that license, at [`skills/deslop/LICENSE`](skills/deslop/LICENSE) and [`skills/verify-this/LICENSE`](skills/verify-this/LICENSE).

The Hermes port is by Calixto. It adds the plugin code (`__init__.py`, `pstack_runner.py`, `pstack_skills.py`), the scripts and tests that check the port, and the edits that replace Cursor mechanisms with Hermes ones. [`PORTING.md`](PORTING.md) is the contract for those edits and lists each one. The port is released under the same MIT license.
