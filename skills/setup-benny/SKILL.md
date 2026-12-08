---
name: setup-benny
description: "Use when installing Benny, pstack's Slack issue-triage and repro-and-fix bots, for a repository, or changing its Slack, tracker, repository, routing, control, model, or budget settings (/pstack:setup-benny). Prepares two Hermes cron jobs. Runs only when the user invokes it."
---

# Set up Benny

Benny ships inside pstack as three skills: this setup skill, `pstack:triage-issue-reports`, and `pstack:reproduce-and-fix-issues`. Two Hermes cron jobs load the operational skills by name. The pack's intent file, templates, and automation blueprints live in the plugin under `../../automations/benny/`. Paths in this file that start with `../` are relative to this skill's directory, `${HERMES_SKILL_DIR}`.

The human enters setup by pointing Hermes at the pack's `FOR_AGENTS.md`, or by running `/pstack:setup-benny`.

Benny needs external configuration and two live Hermes cron jobs.

Do not create or update a cron job until the user explicitly asks. Never put a secret value in plugin files, prompts, or committed configuration.

## 1. Enable pstack and pick the repository

Do this before asking for Benny configuration and before creating any job.

Ask which repository the jobs will run against and which Hermes profile runs them. Cron runs inside that profile's gateway, so the gateway must be running (`hermes gateway install`, or `hermes gateway run` in the foreground). `hermes cron status` shows whether the scheduler ticks.

Ask for the absolute path of a checkout of the target repository. It becomes each job's workdir. Prefer a dedicated clone or worktree that nobody edits by hand. The jobs read configuration from it and build in their own fresh worktrees.

Enable pstack in that profile:

```bash
hermes -p <profile> plugins enable pstack
```

From the target repository checkout, start a fresh one-shot session in that profile (`hermes -p <profile> chat --oneshot -Q -q "<brief>"`). Its brief loads each of these skills with `skill_view` and prints which resolved:

- `pstack:triage-issue-reports`
- `pstack:reproduce-and-fix-issues`
- `pstack:why`
- `pstack:tdd`
- `pstack:unslop`
- `pstack:principle-separate-before-serializing-shared-state`
- `pstack:principle-minimize-reader-load`
- `pstack:principle-guard-the-context-window`
- `pstack:principle-sequence-verifiable-units`
- `pstack:principle-fix-root-causes`
- `pstack:principle-prove-it-works`

Do not count a skill loaded in the current session. The check must show that a fresh session in the jobs' profile receives pstack.

If pstack cannot be enabled in that profile or any shared dependency does not resolve, stop and explain the failure.

The Benny skills load by name. A job prompt names its skill and the configuration path. It never embeds a plugin path or copies skill text.

## 2. Adapt the configuration

Open these examples from the plugin:

- `../../automations/benny/templates/configuration.example.yaml`
- `../reproduce-and-fix-issues/references/feature-map.example.md`

Create user-owned copies. These are configuration files, not pack files. Example locations:

- Project config, such as `.hermes/benny/configuration.yaml`
- Project feature map, such as `.hermes/benny/feature-map.md`
- Project routing map, such as `.hermes/benny/routing.md`
- User config, such as `~/.config/benny/configuration.yaml`
- User feature map, such as `~/.config/benny/feature-map.md`

Fill one feature-map section for every user-facing feature the automation may reproduce. Keep it at the user point of view. Do not freeze implementation details or current code paths in the map.

Do not edit the examples inside the plugin. Plugin updates replace them and never touch the user-owned copies.

Prefer secret-free files in the target repository. A job reads them from its workdir checkout by repository-relative path. Commit them on the default branch when the team should share them, so a branch switch in the checkout cannot hide them. Do not commit unless the user asks. The target repository's `AGENTS.md` may point at `.hermes/benny/`. A job with a workdir loads that `AGENTS.md`.

Never reference the plugin directory from a job prompt.

## 3. Fill the required choices

Ask for or confirm:

- Hermes profile that runs the jobs
- Absolute path of the jobs' workdir checkout
- Source Slack channel ID
- Optional operations or status channel ID
- Repository URL and default branch
- Triage identity, the Slack user ID of the bot that posts verdicts
- Issue tracker type, team, project, labels, and intake status
- Tracker adapter skill, or connector or MCP tools
- Slack read, file download, and operations edit actions
- Optional routing map path
- Required control skill name
- Required user-facing feature-map path
- Status emoji strings
- Pull request URL format
- Poll interval, intake lookback, and effort budgets
- Delegate roles for code work and media review

Never write a model name into Benny configuration or a job prompt. A job runs on its pinned model, else `cron.model`, else the main model. Only the user pins a job's model, with `hermes cron edit <job> --provider <provider> --model <model>`, or `--pin` to lock the current main model. `--reasoning-effort` pins a job's effort the same way. Delegates run on pstack roles, which `hermes pstack roles` prints and `/pstack:setup-pstack` changes.

The source channel, triage identity, repository, tracker adapter, control skill, and feature map must be explicit. Fail setup if any required value stays ambiguous.

Use the **unslop** skill (`pstack:unslop`) on the final job names, descriptions, and prompts before saving them.

## 4. Check integration capabilities

The triage job needs:

- Read access to the configured source Slack channel and its threads
- Thread-reply access in that channel
- Attachment metadata and file download access when reports include media
- Search, read, create, and update access through the configured issue-tracker adapter

The repro job needs:

- Read access to the source thread
- Thread-reply access in the source channel
- Optional post and edit access in the configured operations channel
- Repository read and history access, and `git worktree`
- A pull request action that can open a draft pull request, normally an authenticated `gh` (`gh auth status`)
- The configured control-adapter skill

Map them onto Hermes:

- Posts go through the Hermes Slack gateway's credentials with `hermes send --to slack:<channel_id>:<thread_ts>` from `terminal`. The gateway's Slack app needs `chat:write`, and its bot must be in the channel. `hermes send --list slack` shows reachable targets. A target without the `:<thread_ts>` part posts at the root.
- Reads need channel history, thread replies, and permalinks. Prefer a Slack connector or MCP server when one is connected (`manage_connections` action `status`, then `tool_search` for the actions). Otherwise use the Slack Web API (`conversations.history`, `conversations.replies`, `chat.getPermalink`, and each file's private URL) with the optional `BENNY_SLACK_BOT_TOKEN`.
- `hermes send` cannot edit a message. The one operations status edit uses a connector or MCP tool, or `chat.update` with the token. Without an edit action, the repro job posts status changes as operations-thread replies.
- Record each choice in `slack.read_action`, `slack.thread_post_action`, `slack.file_download_action`, and `slack.operations_edit_action`.

Store `BENNY_SLACK_BOT_TOKEN` in `$HERMES_HOME/.env` or a configured secret source, not in YAML. List its name under `terminal.env_passthrough` in the profile's `config.yaml` so the job's `terminal` receives it. Every terminal-equipped child of the job receives it too, which is why the operational skills keep Slack-adjacent work in the coordinator. The token fills a narrow gap only: reads, an attachment download, or editing one operations status message.

The repro job trusts a verdict marker by its author. With `hermes send`, the triage identity is the Hermes Slack app's bot user. If the interactive gateway also answers in the source channel, anyone who can mention it can make that same identity post. Keep the gateway out of the source channel with `slack.allowed_channels` listing only the channels it should serve, or post verdicts through a separate Slack app.

A cron run has nobody to approve a command. With `approvals.cron_mode` at its default `deny`, a dangerous command is blocked and the run must find another path or stop.

The cron platform's toolsets in `hermes tools` apply to every job. The jobs need `terminal`, file tools, `skill_view`, `vision_analyze`, and whatever the tracker adapter and control adapter use.

Do not use undocumented integration endpoints.

## 5. Prepare the routing map

If the user wants reroutes or owner pings:

1. Copy `../triage-issue-reports/references/routing.example.md` into the target repository, for example `.hermes/benny/routing.md`.
2. Replace every placeholder with public or organization-local values.
3. Keep owner pings off by default.
4. Allow a ping only for a configured feature owner or a confirmed likely regression author.

If no routing map is configured, triage may classify a report but must not guess a destination or owner.

## 6. Verify the control adapter

Read `../reproduce-and-fix-issues/references/control-adapter.md` and the user's completed feature map.

The control skill loads with `skill_view` inside the cron run. Make it a project skill in the target repository (`.agents/skills/<name>/` or `.hermes/skills/<name>/`, trusted once with `hermes skills trust`) or a user skill in the jobs' profile. For web and Electron apps, `browser_exec` is a starting point.

Confirm that the named skill can:

- Bring up the target app
- Navigate every mapped feature through the real UI
- Exercise mapped states through declared adapter actions
- Inspect state without forcing the result
- Capture screenshots
- Start and stop a recording
- Clean up its processes and temporary data

If any capability is missing, do not create the repro job, or keep it paused. It must fail closed rather than claim a reproduction it did not perform.

## 7. Prepare the live jobs

Ask whether this is first-time creation or configuration of existing jobs.

Read `../../automations/benny/FOR_AGENTS.md` as the primary user-intent source for either path. Use it to understand the two triggers, tools, instructions, outcomes, and shared rules.

### First-time creation

Create one job at a time, paused.

For each job:

1. Read its blueprint in `../../automations/benny/blueprints.json` (`benny-triage` first, then `benny-reproduce`) and the matching prompt template in `../../automations/benny/templates/` as secondary source material.
2. Fill the blueprint's prompt from the finished configuration: the workdir checkout path and the configuration path. Paraphrase `FOR_AGENTS.md` intent only where the skill and configuration do not already carry it. Do not copy skill text into the prompt.
3. Show the user the name, schedule, skill, workdir, delivery target, and prompt. Wait for explicit approval.
4. Create the job paused in one write, through `terminal`:

   ```bash
   hermes -p <profile> cron create "*/<minutes> * * * *" "<filled prompt>" \
     --name <automations.triage_name> \
     --skill pstack:triage-issue-reports \
     --workdir <absolute checkout path> \
     --deliver local \
     --paused --paused-reason "Benny thread-safety test pending"
   ```

   The repro job uses `<automations.reproduce_name>` and `--skill pstack:reproduce-and-fix-issues`. `cronjob_manage` (action `create` with `paused`, `skills`, `workdir`, `deliver`) does the same.
5. Add `--failure-deliver <target>` when the user wants failed runs to alert a person, for example `slack:<user_id>` for a Slack DM.
6. Run `hermes cron list` and confirm the job exists, is paused, and carries its skill and workdir.
7. Finish this job before starting the next one.

The delivery target is `local` or a target that is not the source channel. A cron delivery to `slack:<channel_id>` is a root message, so the source channel is never a delivery target.

A user may schedule the same jobs from the catalog with `/blueprint benny-triage` and `/blueprint benny-reproduce`. A blueprint job starts enabled, takes the blueprint title as its name, and has no workdir. Pause it at once with `hermes cron pause "<title>"`, then run `hermes cron edit "<title>" --name <configured name> --workdir <absolute checkout path>`.

An optional push trigger can cut latency. A webhook route with `cron_job` set fires a job when an event arrives, and the rendered prompt reaches the run as transient context: `hermes webhook subscribe <route> --cron-job <job name> --prompt "<template naming the report's channel and ts>"`. The sender must sign with a scheme the webhook adapter validates. Slack's Events API uses its own scheme, which the adapter does not list, so Slack cannot post to a route directly. A route never fires a job that is already running, so keep the poll schedule as the sweep.

### Existing jobs

Find them with `hermes cron list`. Finish configuration, routing, control-adapter, and feature-map validation. Then give the user this concise checklist.

For the existing triage job, check:

- Name
- Attached skill `pstack:triage-issue-reports`
- Prompt naming the workdir checkout and configuration path, the thread-only rule, and the Benny verdict markers
- Schedule, the poll interval
- Workdir
- Delivery target, never the source channel

For the existing repro job, check:

- Name
- Attached skill `pstack:reproduce-and-fix-issues`
- Prompt naming the workdir checkout and configuration path, the marker wait, evidence, verification, worktree, and bounded-fix instructions
- Schedule, workdir, and delivery target
- Tracker, control-adapter, and feature-map requirements in the configuration
- `gh` authentication for draft pull requests

Apply each change with `hermes cron edit <job>` (`--prompt`, `--skill`, `--schedule`, `--workdir`, `--deliver`) only after the user says so. A job's model pin stays the user's. Do not create replacements or duplicates.

### Creation boundary

Create and change jobs only through `hermes cron` or `cronjob_manage`. Never hand-edit `$HERMES_HOME/cron/jobs.json`.

Do not resume either job until the thread-safety test passes.

## 8. Test thread safety

Use a test channel or a harmless test report.

Before testing, confirm that pstack is enabled in the jobs' profile, every configuration file exists at the path the prompts name inside the workdir checkout, and each job attaches its skill. If any check fails, stop. Tell the user that the jobs cannot be resumed yet.

Run each job once with `hermes cron run <job>`. That also clears the job's pause, so pause it again with `hermes cron pause <job>` right after the run until every check passes. Read each run with `hermes cron runs <job>` and its output under `$HERMES_HOME/cron/output/<job_id>/`.

Verify:

1. Triage stores the root `thread_ts` and posts exactly one verdict as a reply.
2. The verdict contains one configured marker.
3. Repro accepts the marker only from the configured triage identity.
4. Repro keeps the same immutable source coordinates.
5. No source-channel root message appears, from a post or from a cron delivery.
6. A delegated worker cannot use any Slack write action.
7. Missing coordinates, a deleted parent, or a failed preflight produces no post and no tracker issue.

Resume both jobs with `hermes cron resume <job>` only after all seven checks pass.
