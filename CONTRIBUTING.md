# Contributing

Read [`AGENTS.md`](AGENTS.md) and [`PORTING.md`](PORTING.md) first. `AGENTS.md` lists the rules each pull request must follow and what enforces each one. `PORTING.md` is the contract for ported text, the upstream sync and the plugin's version.

## Run the checks

From the root of a checkout, with `origin` pointing at this repository:

```bash
python3 scripts/check_port.py --base origin/main
python3 -m unittest discover -s tests
python3 scripts/check_forbidden.py
python3 scripts/upstream.py check
```

The README's Development section lists the rest: the `bun` scripts of `poteto-mode`, the statechart suite, and `hermes plugins validate .`, which needs a Hermes install. `upstream.py check` fetches upstream, and so does `check_port.py --base` on a change that moves a pin in `upstream.json`.

## What CI requires

`.github/workflows/ci.yml` runs on every pull request and on every push to `main`. A pull request cannot merge until its `python` and `scripts` jobs pass. `.github/repository-policy.json` adds `check-forbidden` to those required jobs once the policy is applied, as `docs/going-public.md` describes; from then on all three must pass. The `python` job runs the first, second and fourth commands above on Python 3.11, `scripts` runs the `bun` tests and typecheck, and `check-forbidden` runs the third. The `statechart` job and `.github/workflows/upstream.yml` run too, and do not block a merge. Workflows on a pull request from a fork run once a maintainer approves them.

## Port and version rules

- Change upstream text only where it names a Cursor mechanism, and keep its voice. `PORTING.md` has the mechanism map and the mechanical rules, and `check_port.py` enforces the mechanical part.
- A change to what the installed plugin loads (`plugin.yaml`, the root `.py` modules, `skills/`, `automations/`, `assets/`) bumps the `+hermes.<N>` part of `plugin.yaml`'s version and adds its entry under "Port changes" in `PORTING.md`. `check_port.py --base` fails without the bump.
- A change to poteto's content itself, rather than to how the port runs it on Hermes, belongs upstream in `cursor/plugins`. The next sync brings it in.

## Commits and pull requests

- Open a pull request against `main`. `main` takes pull requests only, and merges are squash merges.
- Title it as a [Conventional Commit](https://www.conventionalcommits.org/), `type(scope): subject`, such as `fix(runner): refuse an --only entry outside the role`.
- Keep one concern per pull request. Say why, what changed and what you ran, and add or change a test with every behavior change.

## Reporting problems

Use the issue templates. For a vulnerability, follow [SECURITY.md](SECURITY.md) and do not open an issue.
