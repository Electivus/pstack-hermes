# benny

benny gives you two hermes cron jobs for slack issue reports. one triages each report. the other reproduces confirmed bugs and may prepare a small draft fix.

the operational instructions are pstack skills: `pstack:setup-benny`, `pstack:triage-issue-reports`, and `pstack:reproduce-and-fix-issues`. this directory holds the setup intent, templates, and [`blueprints.json`](./blueprints.json), which pstack registers as the automation blueprints `benny-triage` and `benny-reproduce`.

## set it up

1. enable pstack in the hermes profile that will run the jobs, with `hermes plugins enable pstack`. that profile's gateway must be running, because the gateway ticks cron.
2. point hermes at [`FOR_AGENTS.md`](./FOR_AGENTS.md), or run `/pstack:setup-benny`, and name the target repository.
3. keep user-owned configuration in the target repository, for example in `.hermes/benny/`. adapt [`configuration.example.yaml`](./templates/configuration.example.yaml), [`feature-map.example.md`](../../skills/reproduce-and-fix-issues/references/feature-map.example.md), and [`routing.example.md`](../../skills/triage-issue-reports/references/routing.example.md). the repository's `AGENTS.md` may point at that directory.
4. keep secrets in `$HERMES_HOME/.env`, never in yaml. `BENNY_SLACK_BOT_TOKEN` is optional.
5. let setup create each job paused, or schedule it with `/blueprint benny-triage` and `/blueprint benny-reproduce` and pause it right away. a job's cron delivery never targets the source channel.
6. send a harmless test report and verify every source-channel post stays in the original thread. resume the jobs only after that.
