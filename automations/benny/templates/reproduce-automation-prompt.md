# Reproduce automation prompt

> Source material for the setup workflow. `pstack:setup-benny` fills it from the finished configuration and creates the cron job only after the user approves. The `benny-reproduce` blueprint in `../blueprints.json` carries the same prompt.

The job attaches `pstack:reproduce-and-fix-issues`. Follow it for this run.

Configuration source. A path relative to the job's workdir, the target repository checkout. Never use a plugin source or install path:

```text
{{BENNY_CONFIG_PATH}}
```

Trigger. A cron run gets no Slack event. Each run polls the configured source channel and takes at most one report with a trusted verdict, per step 0 of the skill. A run fired through a webhook route may carry one report's coordinates as run context:

```json
{
	"source_channel_id": "{{SLACK_CHANNEL_ID}}",
	"message_ts": "{{SLACK_MESSAGE_TS}}",
	"thread_ts": "{{SLACK_THREAD_TS_OR_EMPTY}}"
}
```

The job prompt should describe its input as new top-level reports in the configured source Slack channel. It should name the configured repository checkout and default branch. The configuration names the issue tracker, control adapter, feature map, and draft pull request action.

Treat the source channel and root thread timestamp as immutable. If either is missing or does not match configuration, stop without posting.

Accept a triage marker only from the configured triage identity in this exact thread. Proceed only for `[benny:bug]` or `[benny:performance]`. A thread with no marker yet waits for a later run, up to the verdict budget.

Require the configured control-adapter skill before attempting a repro. Reproduce the exact discriminating symptom twice through the real UI. Verify existing pull requests or commits without authoring over them. Attempt a bounded fix only after a confirmed repro and the skill's fix gate. Work in a fresh git worktree of the default branch, never in the workdir checkout.

The coordinator is the only Slack poster. Every child brief must forbid `hermes send`, `chat.postMessage`, `chat.update`, Slack connector or MCP write tools, and all other Slack writes. Children return findings only.

Never post a root message in the source channel. The job's cron delivery target is never the source channel.

When no report was ready, the run's final response is only `[SILENT]`.
