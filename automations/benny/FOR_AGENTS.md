# benny automation intent

## what i want to automate

i want two hermes cron jobs that work together on one slack issue channel.

### automation 1: triage issue reports

- trigger: every few minutes, i want this job to find each new top-level report in my configured source slack channel that has no verdict yet, and to handle each one with its original thread coordinates.
- behavior: i want it to read the thread and attachments, classify the report as a bug or performance issue, feature request, question or feedback, or reroute, and trace the likely owning layer before routing.
- tracker: i want it to search my configured tracker for duplicates, update a confident duplicate, and create a ticket only for a clear net-new bug.
- tools: i want slack thread read access (a slack connector or mcp tool, or the slack web api with my optional token), thread replies through the hermes slack gateway (`hermes send`), my configured tracker integration, and my optional routing map.
- outcome: i want exactly one reply in the source thread with a short verdict and `[benny:bug]`, `[benny:performance]`, or `[benny:other]`. a bug or performance marker may include the tracker url.
- boundary: i never want this job to post a root message in the source channel.

### automation 2: reproduce and fix confirmed bugs

- trigger: i want this job to poll the same channel, pick up a report once the trusted triage marker appears in its original thread, and give up silently when no marker arrives within the verdict budget. a webhook route may fire it sooner when something i run can push reports.
- gates: i want it to stop when someone clearly owns the fix. if an existing pull request or merged commit may fix the report, i want verification instead of a competing change.
- behavior: i want it to use my configured control adapter and feature map, reproduce the exact symptom twice through the real ui, and capture screenshots, video, and a read-only state cross-check.
- fix: i want it to verify existing pull requests without authoring over them. after a confirmed repro, it may attempt one bounded root-cause fix, use tdd when the test is cheap, smoke the blast radius, and open a draft pull request only when before-and-after proof passes.
- tools: i want slack thread read and reply access, repository and history access, draft pull request creation, my configured tracker, and my control adapter.
- outcome: i want evidence and a verified result in the source or optional operations threads, plus an optional draft pull request. updates should be concise.
- boundary: i never want this job to post a root message in the source channel.

### shared rules

- i want the source channel and root thread coordinates to stay immutable for the whole run.
- i treat utility and debug bots as evidence, not delegation or fix ownership.
- i allow subagents to help, but they cannot post to slack or receive slack credentials.
- i want the operational instructions to come from the pstack plugin as `pstack:triage-issue-reports` and `pstack:reproduce-and-fix-issues`. each job loads its skill by name.
- i want pstack enabled in the hermes profile that runs the jobs (`hermes plugins enable pstack`), so the jobs also resolve shared skills such as `why`, `tdd`, `unslop`, and the required principle skills.
- i want each job prompt to name its skill, my repository checkout, and my configuration path. i do not want plugin paths or copied skill text in a prompt.
- i keep user-owned configuration, feature maps, and routing maps in my target repository, for example under `.hermes/benny/`, and secrets in `$HERMES_HOME/.env`, so plugin updates cannot overwrite them.
- i never want a job's cron delivery to target the source channel. a cron delivery is a root message.
- i want both jobs to fail closed when channel coordinates, tracker access, the control adapter, or the feature map are missing or uncertain.
- i want draft pull requests only. do not merge or deploy.

### my configuration

- hermes profile that runs the jobs: `<profile>`
- repository checkout for the jobs' workdir: `<absolute path>`
- source slack channel: `<channel>`
- optional operations channel: `<channel or none>`
- repository and default branch: `<repo>`, `<branch>`
- tracker: `<type, team, project, labels, intake status>`
- routing map: `<path or none>`
- triage identity: `<slack identity>`
- control skill: `<configured skill or adapter>`
- feature map: `<path in the target repository, or behavior to paraphrase>`
- models: `<job model pins, which only i set, and delegate roles from hermes pstack roles>`
- status emoji strings: `<seen, reproducing, reproduced, blocked, fixing, failed, pull request opened>`
- budgets: `<poll interval, intake lookback, verdict wait, follow-up, repro, rejection, fix>`
- optional bot token capability: `<none, slack reads, file download, or editable operations status>`

start from [`configuration.example.yaml`](./templates/configuration.example.yaml) and [`feature-map.example.md`](../../skills/reproduce-and-fix-issues/references/feature-map.example.md). copy and fill them into my target repository, for example under `.hermes/benny/`. keep secret values in `$HERMES_HOME/.env` or a secret source, never in yaml.

## for the agent

the human enters setup by pointing hermes at this file or by running `/pstack:setup-benny`. both lead to the same skill.

1. ask which repository the jobs will run against and which hermes profile runs them.
2. confirm pstack is enabled in that profile (`hermes plugins list`). if it is not, enable it with `hermes plugins enable pstack`, adding `-p <profile>` for a named profile.
3. load `pstack:setup-benny` with `skill_view` and follow it.

the benny skills ship in the plugin. nothing from this directory is copied into the target repository. only my configuration lives there.

i want verification from a fresh one-shot session in the jobs' profile, started in the target repository. confirm that `pstack:triage-issue-reports`, `pstack:reproduce-and-fix-issues`, `pstack:why`, `pstack:tdd`, `pstack:unslop`, and the principle skills used by benny resolve there. do not count skills loaded in the current session.

if pstack is not enabled in that profile or any shared dependency does not resolve, stop and explain what failed.

tell me which configuration files the jobs will read from the workdir checkout. do not create or update a job until i explicitly ask.

for first-time creation, create the triage job first and the repro job second, one at a time. show me each job's name, schedule, skill, workdir, delivery target, and prompt, and wait for my approval. create each one paused. the blueprints `benny-triage` and `benny-reproduce` hold the prompt shape.

paraphrase this intent and the finished configuration into each prompt only where the skill and configuration do not already carry it. the triage job attaches `pstack:triage-issue-reports`. the repro job attaches `pstack:reproduce-and-fix-issues`.

for existing jobs, list them with `hermes cron list`, validate the configuration, and show me the field checklist in the setup skill. apply edits with `hermes cron edit` only after i say so. do not create duplicates.
