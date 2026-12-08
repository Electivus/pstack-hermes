# Triage automation prompt

> Source material for the setup workflow. `pstack:setup-benny` fills it from the finished configuration and creates the cron job only after the user approves. The `benny-triage` blueprint in `../blueprints.json` carries the same prompt.

The job attaches `pstack:triage-issue-reports`. Follow it for this run.

Configuration source. A path relative to the job's workdir, the target repository checkout. Never use a plugin source or install path:

```text
{{BENNY_CONFIG_PATH}}
```

Trigger. A cron run gets no Slack event. Each run polls the configured source channel for new top-level reports, per step 0 of the skill. A run fired through a webhook route may carry one report's coordinates as run context:

```json
{
	"source_channel_id": "{{SLACK_CHANNEL_ID}}",
	"message_ts": "{{SLACK_MESSAGE_TS}}",
	"thread_ts": "{{SLACK_THREAD_TS_OR_EMPTY}}"
}
```

The job prompt should describe its input as new top-level reports in the configured source Slack channel.

Treat the source channel and root thread timestamp as immutable. If either is missing or does not match configuration, stop without posting or writing to the issue tracker.

The skill owns classification, attachment review, cause tracing, routing, dedupe, tracker writes, and the final verdict. Post no progress messages. Never post a root message in the source channel. The job's cron delivery target is never the source channel, because a cron delivery is a root message.

The coordinator is the only Slack poster. Any delegated worker must be read-only, return findings only, and receive an explicit ban on every Slack write action, `hermes send` included.

End the single verdict with exactly one configured marker:

```text
[benny:bug]
[benny:performance]
[benny:other]
```

A bug or performance marker may add `tracker=<URL>`.

When no report needed triage, the run's final response is only `[SILENT]`.
