# Set up pstack

In this page you install the plugin, pick which models pstack uses, and run your first task. Setup is two commands plus a short conversation.

## Install the plugin

In a terminal, run:

```bash
hermes plugins install Electivus/pstack-hermes
hermes plugins enable pstack
```

`hermes plugins install` takes the Git URL or `owner/repo` shorthand of the repository you got this port from. To use a clone of your own instead, put it at `$HERMES_HOME/plugins/pstack` and run only the `enable` command. The plugin takes effect in your next Hermes session.

In that session, type `/pstack`. It prints your model roles and how to start. Every pstack skill is a slash command named `/pstack:<name>`, such as `/pstack:poteto-mode` or `/pstack:how`. Skill slash commands work in the Hermes CLI, TUI, and desktop app.

## Pick your models

Run:

```text
/pstack:setup-pstack
```

[`/pstack:setup-pstack`](../../skills/setup-pstack/SKILL.md) detects the runners you can use (your session's model, each Hermes provider you have credentials for, and the `codex` and `claude` CLIs), asks for a reasoning budget, shows you each role (code delegates, judgment, the review panels), and asks what you want. It probes every runner you pick before it saves anything. Answer the questions. It saves your choices in the plugin's settings with `hermes pstack set`, and every pstack skill reads them back with `hermes pstack roles`.

With no budget saved, effort follows your session's own reasoning level. A budget sets the effort for every runner that doesn't name its own with `@effort`. `large` maps to `xhigh` and `unlimited` to `max`. `medium` and `small` map to `high` and `medium`, which lower the reasoning and spend fewer tokens. A Hermes runner can also name the Hermes levels `none` (reasoning off), `minimal` or `ultra`. No budget sets them, and a runner that names one keeps it. An effort reads in any case, and `false` or `disabled` means `none`, as in Hermes. An `inherit` runner keeps your session's model and effort, unless your delegation config routes subagents elsewhere by default, as a `delegation.provider` and `delegation.model` pin, a `default` option of the `model_map` backend, or a `default` profile of `profile_routes` does.

You only override what you care about. A role you never set keeps the plugin's default, and `hermes pstack roles` marks it `(default)`. To restore one role's default, run `hermes pstack unset "<role>"`. `hermes pstack reset` drops every override and the budget. A rerun of `/pstack:setup-pstack` starts from what you saved and writes only the roles you change. A saved role keeps your value even after a plugin update changes that role's default, so unset it to pick up the new default.

A saved runner can stop working later, for example after a provider change or an expired login. `hermes pstack probe --roles` probes every runner your roles use, once each, and ends each line with the roles that use it. A Hermes runner that runs inside your session gets a second line, which probes it the way your session spawns it, as a `delegate_task` child. An `inherit` runner gets that pair of lines too when your delegation config sends it to another route, and `--roles` probes it only then. On the `default` backend that line shows that your delegation route answers, not which model answered. With `delegation.fallback_providers` set, a fallback model can answer in place of your pin, and the probe adds a `#` line that says so. A `session` runner is probed as a separate Hermes process, and the last line says whether the `workstreams` plugin is enabled. Every line runs at once, so the command takes about as long as its slowest line. The command exits 1 when any line fails, so you find out before a dispatch does.

You might be wondering what a role runs on before you configure anything. The code roles default to `session`, described in the list below. Every other role defaults to `inherit`, which runs the delegate on your session's own model. `auto` and `inherit-parent` are accepted too and saved as `inherit`. None of them is a model slug. Any other runner is a spec that says where one delegate runs:

- `hermes:<provider>/<model>[@effort]` runs on another provider and model. When `delegation.backend` is `model_map` and an option in `delegation.backends.model_map.options` has the same provider, model and effort, the runner runs inside your session as a `delegate_task` child on that option. Step 6 of `/pstack:setup-pstack` adds those options, and they take effect from your next session, or right away after `/delegation model_map --now`. The `model_map` backend comes from the official `advanced-delegation` plugin. Without a matching option, the runner runs as a separate Hermes process.
- `session[:<provider>/<model>][@effort]` runs once as a separate Hermes process on that provider, model and effort, and it takes no follow-up turn. `session` alone uses the profile's default model. Only the code roles take it, and it is their default: `feature, refactoring`, `bug-fix`, `perf-issue`, `hillclimb` and `hardest tasks`. It needs no other plugin. With the optional `workstreams` plugin, it runs a workstream instead, a real Hermes session you can open in the Desktop. Your agent starts it with `work_start` and sends it follow-up turns with `work_send`, and Hermes's background review saves what it learned to memory and skills. Install that plugin with `hermes plugins install Electivus/hermes-workstreams/workstreams --enable`. Its tools reach the sessions you start after that.
- `codex[:<model>][@effort]` runs the Codex CLI.
- `claude[:<model>][@effort]` runs the Claude Code CLI.

For a panel role the value is a list, and one delegate runs per entry, so the list length sets the panel size. Each panel starts as two `inherit` entries. That gives two independent samples from one model, but no model diversity. For example, `hermes pstack set "interrogate reviewers" inherit codex@high` pairs your session's model with the Codex CLI. Setup also configures `swarm workers`, the default runner for every `/pstack:swarm` worker unless a race names a spec for each arm.

## Accept the verification offers, or don't

At the end of setup, `/pstack:setup-pstack` looks for a way to prove app behavior in your project, either a `verify-*` skill or an existing harness. If it finds neither, it offers once to generate one with [`/pstack:create-verification-skill`](../../skills/create-verification-skill/SKILL.md).

Say yes and it writes `.agents/skills/verify-<app>/`, a project-local skill that teaches agents to drive your app the way a user does. It proves the skill works once before handing it over. Hermes loads project skills only from a repo you trust, so run `hermes skills trust` in the repo once. Say no and setup moves on. You can run `/pstack:create-verification-skill` yourself any time. [Verify and ship](./06-verify-and-ship.md#create-a-project-verification-skill) covers it in depth.

If you're new to pstack, say yes. An agent that can check its own work keeps going until the check passes. An agent that can't hands every result back to you to check by hand. Of everything in this guide, the verification skill pays off the most.

Then setup offers once to generate a formal verification skill with [`/pstack:create-formal-verification-skill`](../../skills/create-formal-verification-skill/SKILL.md), unless the project already has one. Tests check the cases someone thought to write. A formal verification skill checks one key property of your code, such as "a job never runs twice at once", in every case within a stated scope. Say yes when your code has concurrency, retries, a state machine, or a parser, where a bug is costly and tests rarely reach the case that breaks. Otherwise say no, and run it later if that changes. [Verify and ship](./06-verify-and-ship.md#prove-a-property-with-a-formal-verification-skill) covers it.

Last, setup checks for Hermes's optional `hermes-agent-skill-authoring` skill, which pstack follows when it writes or edits a skill. Hermes does not install it by default, so setup offers once to install it. [Make it yours](./09-make-it-yours.md) covers the skills that use it.

Your settings apply to the next delegate pstack spawns, in this chat and in later ones.

## Keep the cost in check

pstack spends extra tokens on subagents and review panels. That's the price of the rigor. To spend fewer:

- Rerun `/pstack:setup-pstack` and pick a smaller reasoning budget or cheaper models. A strong model in the main chat with cheaper, faster models in the code roles is a good split.
- Set a role to `inherit` so it runs on the chat's own model.
- Shorten a panel list. Each entry runs one subagent.
- Save `/pstack:poteto-mode` for work that needs rigor. A small, obvious edit doesn't.

## Run your first task

Pick something real but small, and describe it the way you'd describe it to a colleague:

```text
/pstack:poteto-mode add a --json flag to this command. text output stays byte-identical. verify both.
```

Watch the todo list. Its first items are the matched playbook's steps copied in, the Feature playbook for this prompt.

From here you can type normal follow-ups. To keep poteto-mode on for a whole session, start Hermes with the skill preloaded:

```bash
hermes -s pstack:poteto-mode
```

A [preloaded skill](https://hermes-agent.nousresearch.com/docs/user-guide/cli#preloading-skills-at-launch) goes into the session prompt before the first turn, so it stays in context on every turn. Typing `/pstack:poteto-mode` attaches the skill to one message, and it fades as the chat moves on. Even without either, the plugin adds a short routing hint to every session. It tells the agent to load poteto-mode on its own for multi-file changes, design choices, bugs with an unknown cause, performance work, and work you step away from.

Next: [Route work through `/pstack:poteto-mode`](./02-poteto-mode.md).
