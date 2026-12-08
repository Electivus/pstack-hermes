# Security policy

Report a vulnerability through GitHub's private vulnerability reporting: the **Report a vulnerability** action on the repository's Security tab, <https://github.com/Electivus/pstack-hermes/security/advisories/new>. It is switched on when the repository becomes public (see [docs/going-public.md](docs/going-public.md)). Do not open a public issue for it.

## What to report

- Code in this repository that does something its user did not ask for: the plugin (`__init__.py`, `pstack_runner.py`, `pstack_skills.py`), the scripts under `scripts/` and `skills/`, and the CI workflows.
- Skill text that leads an agent to an unsafe step, such as running a downloaded script as root, putting a key on a command line, or exposing a service to every network.
- A way for one profile, repository or brief to write outside the place pstack says it writes to.

## What the plugin does

- Loading the plugin registers skills, the `hermes pstack` and `/pstack` commands, blueprints and system-prompt sections. It registers no tools or hooks and starts no process.
- `hermes pstack run` and `hermes pstack probe` start Hermes, Codex or Claude processes with your permissions. `--read-only` adds a note to the brief and is not a sandbox.
- A run writes its brief and each runner's reply into its output directory.
- The statechart skill's Lean mode and `--view` modules run code with your permissions. The skill asks before it runs a file the operator did not write.

## Keep out of every issue and pull request

API keys and tokens, `config.yaml` and `.env` contents, session transcripts, the briefs and replies a run wrote, and paths or host names from your machine.

## Scope

In scope: this repository at the latest commit on `main`, which is the only one that receives fixes. Out of scope: Hermes, the Codex and Claude CLIs, and model providers. Report those to their own maintainers. A problem in text the port carries unchanged from upstream pstack also belongs to upstream, `cursor/plugins`.
