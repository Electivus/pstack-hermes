---
name: setup-pstack
description: "Use for /pstack:setup-pstack, \"configure pstack models\", \"pstack budget\", changing which models pstack uses per role, or rechecking saved runners after a provider or login change. Detects runners, probes them, saves role settings."
---

# Setup pstack

Save pstack's runners per role and its reasoning budget in the plugin's settings (`plugins.entries.pstack.settings` in `config.yaml`). Write them only through `hermes pstack`, never by editing `config.yaml`.

A runner spec names where one delegate runs.

- `inherit` runs on the session's own model and effort, unless the delegation config sends a `delegate_task` task without an option elsewhere. That route is the `delegation.provider`, `delegation.model` and `delegation.base_url` that the `default` backend pins, the `model_map` backend's `default` option, or the `profile_routes` backend's `default` profile, and `inherit` runs there.
- `hermes:<provider>/<model>[@<effort>]` runs on another Hermes provider and model, e.g. `hermes:copilot/gpt-5.5@high`. It runs inside the session through `delegate_task` when `delegation.backend` is `model_map` and an option in `delegation.backends.model_map.options` has the same provider, model and effort. Otherwise it runs as a separate Hermes process. The provider ends at the first `/`, so a named custom provider is `hermes:custom:<name>/<model>`. The model keeps an `@` suffix that holds a digit, such as the date in a Vertex model id.
- `session[:<provider>/<model>][@<effort>]` runs as one turn of a separate Hermes process on that provider, model and effort, with no other plugin. While the optional `workstreams` plugin is enabled, it runs as a workstream instead, a real Hermes session that is listed in the Desktop sidebar, has the profile's memory, and takes follow-up turns through `work_send`. `session` alone uses the default model of the profile it runs in, which step 1 explains, and it is the default of `feature, refactoring`, `bug-fix`, `perf-issue`, `hillclimb` and `hardest tasks`. Offer it only for those roles. `hermes pstack set` refuses it on any other role.
- `codex[:<model>][@<effort>]` runs the Codex CLI (`codex exec`).
- `claude[:<model>][@<effort>]` runs the Claude Code CLI (`claude -p`).

A letters-only suffix after the last `@` is the effort. A `hermes:` or `session` runner takes the Hermes levels `none` (reasoning off), `minimal`, `low`, `medium`, `high`, `xhigh`, `max` and `ultra`. `codex` and `claude` take `low` to `max`.

Effort ladder: `max` > `xhigh` > `high` > `medium` > `low`. The budget and every effort bump stay on it. `ultra`, `minimal` and `none` are not on the ladder, so a spec that names one keeps it.

## Steps

### 1. Detect available runners

Run `terminal(command="hermes pstack detect")`. It lists the session model, every Hermes provider with credentials, whether the `workstreams` plugin is enabled, and whether the `codex` and `claude` CLIs are installed. That is the dependable source. Its session model is the profile's configured `model.default`, which can differ from the model the current chat runs on. A bare `session` runner that runs one-shot uses it, and so does an `inherit` runner that goes through `hermes pstack run`. When the session model and the chat's model differ, say so and ask the operator which one they mean before you rely on either runner. A bare `session` runner that the `workstreams` plugin starts as a workstream uses the default model of the profile the workstream runs in instead, and the plugin's `profile` setting can name a profile other than the one `detect` read. A provider with credentials still needs a model name. Take it from the user, from `hermes model`, or from provider documentation you read this session. Never save a spec you have not probed in step 4.

### 2. Load current state

Run `terminal(command="hermes pstack roles")`. It prints the budget line and every role with its runners, marking the roles still on their default. Treat that as the current choice set. With no saved settings, the five code roles are `session`, every other role is `inherit`, and each panel role holds two `inherit` entries. A `# these retired roles` line names saved values for roles that no skill uses any more. They do nothing, so leave them out of every question, and mention the line's `hermes pstack unset '<role>'` command once.

### 3. Budget, map, and confirm

**(a) Ask for a budget.** Use `clarify` with these four choices, and name the current budget when one is saved. With none saved, say that the default leaves effort at the session's own reasoning level. Before you ask, read the saved specs with `terminal(command="hermes config get plugins.entries.pstack.settings")`, which says the key is not set when nothing is saved. Name in the question every role whose saved spec pins its own `@effort`, because the budget does not change those roles. `hermes pstack roles` prints each spec with the budget's effort already filled in, so it cannot tell a pinned effort from a filled one. Budget names and effort names overlap. Budget `medium` gives `high` effort, and budget `small` gives `medium`. When the operator asks for an effort by name, such as "keep it at medium", pick the budget that yields that effort and say in the question which reading you took.

- `large — xhigh reasoning`
- `unlimited — max reasoning`
- `medium — high reasoning`
- `small — medium reasoning`

**(b) Apply it.** The budget is the effort for every non-`inherit` spec that has no `@effort` of its own. A spec with an explicit `@effort` keeps it. When the operator asks for one effort everywhere, ask whether the roles that pin their own `@effort` keep it. To hand a pinned runner back to the budget, probe its spec without the `@effort` suffix. Then save the role's whole saved list with only that suffix removed, because `hermes pstack set` replaces the role's entire list. For a role with one runner that is `hermes pstack set "<role>" <spec>`. For a panel saved as `codex@xhigh, claude@high`, handing the Codex entry back is `hermes pstack set "interrogate reviewers" codex claude@high`, which keeps the Claude entry as it was. `hermes pstack roles --role "<role>"` then shows the budget's effort on that runner. Workstreams already running keep the effort they started with. `inherit` takes no budget. It keeps the model and effort of the route it runs on, as the list above says.

**(c) Show the roles and confirm.** Show every role with its runners. Ask whether to accept them as they are or change specific roles, offering the detected runners plus `inherit` as the options. Use `clarify`, multi-select for panel roles. For panel roles (`arena runners`, `interrogate reviewers`) the value is a list, and one delegate runs per entry, `inherit` entries included, so the list length sets the count. A panel's adversarial signal comes from model diversity, so recommend a different model family per entry when step 1 found more than one. `arena cross-judge pool` is also a list, but Arena runs one judge. It tries only entries from a family other than the session model's, in list order, so order it by preference. An `inherit` entry never judges. `swarm workers` is the default runner for every worker unless a race or comparison assigns another spec per arm.

When the operator splits models into an implementer and a reviewer, put the implementer on the five code roles and on `judgment and prose`, and the reviewer on `swarm workers`, which runs verification. Put both on every panel. List the reviewer first in `arena cross-judge pool` when the session model shares the implementer's family, because Arena skips a judge from the session model's family. A new split does not change who wrote the pull requests already open, so have each one reviewed by a model other than the one that wrote it.

For all five code roles, recommend `session`. It works without any other plugin. When step 1 says the `workstreams` plugin is not enabled, say that a `session` runner runs one-shot, as one turn of a separate Hermes process, and that the optional plugin would make it a workstream. Show the line of `hermes pstack roles` that starts with `# optional, to run them as workstreams:`, which holds the command that installs or enables the plugin, and run it only if the user asks. A workstream keeps what the runner learned, because Hermes's background review saves it to memory and skills, and the chat that started it can give it more turns with `work_send`. Each workstream stays open in the Desktop sidebar and writes to the profile's one memory file, so the cost grows with every role that takes `session`.

### 4. Validate

Probe every spec the user chose with `terminal(command="hermes pstack probe <spec> [<spec> ...]", timeout=600)`. Each line prints `ok` or `FAIL` with the reason. A Hermes spec that a `model_map` option already serves gets a second line for its `delegate_task` route, which step 7 explains. A `session` spec is probed as one turn of a separate Hermes process on its provider, model and effort, and the last line says whether the `workstreams` plugin is enabled. The probe starts no workstream. If a chosen spec fails on its only line or on its `hermes pstack run` line, show the error, stop, and ask again. If only its `delegate_task` line fails, handle it as step 7 says. `inherit` gets one line on the session's model, plus an `inherit  delegate_task (<route>)` line when a task without an option runs elsewhere.

### 5. Save

Write the budget and each changed role. Each command overwrites that one setting, so re-runs stay idempotent. When the operator submits the form with the role question skipped and other questions answered, save only the answered settings, leave every role as it is, and say so in your reply. Role names are the ones `hermes pstack roles` prints, quoted because several contain spaces or commas.

```
hermes pstack budget <unlimited|large|medium|small|default>
hermes pstack set "<role>" <spec> [<spec> ...]
hermes pstack unset "<role>"
```

`unset` returns a role to its default. `hermes pstack reset` drops every override and the budget.

### 6. Permit native dispatch

Run `terminal(command="hermes pstack roles")`. Its `# delegation.backend:` line names the active delegation backend and counts the `model_map` options. When the table ends with a `# to dispatch them through delegate_task:` line, the Hermes runners the line before it lists still run as separate processes. Show the operator that line and say what it changes.

- It sets `delegation.backends.model_map.options` to the options already there plus one per listed runner, each with a generated name and description. `delegate_task` children may then run on those providers, models and efforts.
- When the backend is not `model_map`, it also sets `delegation.backend` to `model_map`. That switches every `delegate_task` call to the model routes of the official `advanced-delegation` plugin, in place of the current mode. `delegation.model` and `delegation.provider` stop applying, and a task without an option runs on the backend's `default` option, else on the session's model. Before running it, check with `terminal(command="hermes plugins list")` that `advanced-delegation` is enabled. Without it, every `delegate_task` call fails.

Ask with `clarify` whether to run it. Run it only on yes. `hermes pstack` never writes Hermes config on its own. Running the line a second time changes nothing. Hermes builds the `delegate_task` options when a session starts, while `hermes pstack roles` reports them right away. Tell the operator that `/delegation model_map --now` or a new session picks them up. Until then this session keeps running those runners through `hermes pstack run`. `hermes pstack probe` starts its own session, so step 7 tests the new options right away. A table without that line needs nothing here.

An existing option that holds an `api_key` would land in the printed command, so the line names `hermes delegation config` instead. Ask the operator to add one option there per listed runner, with the runner's provider, model and effort.

A budget change rewrites the effort of every spec without its own `@effort`, so those specs need options with the new effort. Rerun this step after `hermes pstack budget`.

### 7. Confirm

Run `hermes pstack roles` again and show the result. Then run `terminal(command="hermes pstack probe --roles", timeout=600)`. It probes each runner of the active roles once, saved or default, and names the roles that use it, so a runner saved by an earlier setup is checked too. A value saved for a retired role is not probed. It probes `inherit` only when a task without an option runs on another route.

A runner that a `model_map` option serves gets two lines, worded like `hermes pstack roles --role`. The `hermes pstack run` line probes it as its own Hermes process. The `delegate_task option=<name>` line starts a fresh one-shot Hermes session that sends one `delegate_task` task on that option, the path a session spawns the runner on. That line fails when Hermes refuses the option, when the child fails or answers wrong, or when a fallback provider answers in the option's place. Show every `FAIL` line. When a runner's only line or its `hermes pstack run` line fails, go back to step 3 for its roles. When only its `delegate_task` line fails, the spec works and its option does not. Name the option, ask the operator to fix it with `hermes delegation config`, and rerun the probe. `inherit` gets the same pair of lines when a task without an option runs on another route, and its `delegate_task (<route>)` line names that route. When only that line fails, the session's model works and that route does not. Name the route, ask the operator to fix it with `hermes delegation config`, and rerun the probe. On the `default` backend that line proves the configured route answers a task, never which model answered, so do not report it as proof that `delegation.model` answered. When `delegation.fallback_providers` is set, the probe ends with a `#` line that says a fallback can answer in the pin's place. Show that line to the operator.

After a provider change, an expired login, or a role that fails to spawn, run `hermes pstack probe --roles` before changing any setting.

A probe line for an `inherit`, `hermes:` or `session` spec runs a short real Hermes session, and so does each `delegate_task` route line. Hermes stores it with source `tool`, because the probe passes `--source tool`. A stored session is not always a visible one. The recents list of the Desktop sidebar and a bare `hermes sessions list` leave that source out, and `hermes sessions list --source tool` lists these one-turn sessions, such as "Reply with exactly: PONG". The sidebar's project view does not leave that source out, so these sessions can show there, under the project of their folder or under Home. The `delegate_task` child that a route line starts is stored as a subagent session, which those lists hide by default. Tell the operator these sessions come from the probe and hold nothing, and that deleting them is their call. A `hermes pstack run` runner on one of those specs is stored the same way, with source `tool`. A `codex` or `claude` spec runs that CLI directly, in its probe line and as a runner, so it leaves no Hermes session, and the session id `hermes pstack run` prints for it belongs to that CLI. A runner that fails to launch may leave no session at all.

Settings apply to the next spawn, in this session and later ones. Re-running this skill updates them. The same settings appear in the Hermes desktop app under the pstack plugin's settings.

### 8. Offer a verification skill (optional)

Check whether the project has a way to drive the real app for proof (a `verify-*` skill under `.agents/skills/` or `.hermes/skills/`, or an existing harness). If not, offer once: "want a project-local verification skill, so agents can drive the app the way a user does and prove changes work? I can generate one with /pstack:create-verification-skill." On yes, load `pstack:create-verification-skill` and follow it. On no, move on without pushing.

### 9. Offer a formal verification skill (optional)

Check whether the project already has a formal verification skill (a project skill under `.agents/skills/` or `.hermes/skills/` that runs a model checker, a proof, or another verifier against the code). If not, offer once: "want a formal verification skill, so agents can prove a key property of your code holds in every case in scope, not only the cases tests reach? I can generate one with /pstack:create-formal-verification-skill." On yes, load `pstack:create-formal-verification-skill` and follow it. On no, move on without pushing.

### 10. Offer Hermes's skill-authoring skill (optional)

pstack follows **hermes-agent-skill-authoring**, an optional Hermes skill, where it writes or edits a SKILL.md. Call `skill_view(name="hermes-agent-skill-authoring")`. If it loads, move on. If it does not, offer once: "want Hermes's skill-authoring skill? pstack follows it when it writes or edits a skill, and Hermes does not install it by default." On yes, run `terminal(command="hermes skills install official/software-development/hermes-agent-skill-authoring --yes")` and show the result. On no, move on without pushing.
