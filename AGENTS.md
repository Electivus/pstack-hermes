# AGENTS.md

pstack-hermes ports poteto's pstack skills from Cursor to Hermes. `PORTING.md` is the contract for ported text, the upstream sync and the plugin's version. `README.md` lists every development command under Development. Before you open a pull request, run:

```bash
python3 scripts/check_port.py --base origin/main
python3 -m unittest discover -s tests
```

## Rules and what enforces them

Each rule answers a mistake that reached this repository at least twice. The `python` job of `.github/workflows/ci.yml` runs both commands on every pull request, with `--base HEAD^1`, the `main` side of the merge commit. The "Protect default branch" ruleset requires that job and the `scripts` job before a merge to `main`, refuses a direct push to `main`, and has no bypass actors. `.github/repository-policy.json` adds the `check-forbidden` job to its required checks once the policy is applied, as `docs/going-public.md` describes; until then the ruleset on GitHub requires only `python` and `scripts`.

| Rule | Past mistakes | What enforces it |
|---|---|---|
| Outside an upstream sync, a change to what the installed plugin loads (`plugin.yaml`, the root `.py` modules, `skills/`, `automations/`, `assets/`) bumps the `+hermes.<N>` part of `plugin.yaml`'s version and adds its entry under "Port changes" in `PORTING.md`. | Three changes to loaded files merged on the old version, one of them citing an earlier one, and one branch had no bump until a late commit. | `version_bump_findings` in `scripts/check_port.py` fails `--base` and names the first changed file. Required in CI. It does not check the "Port changes" entry or which number you pick. It reads upstream only when a loaded file changed and the version did not, so a sync that changes the version, as the 0.15.51 sync did, passes without that read. When the version stayed and the change moves a pin in `upstream.json`, it fetches upstream at both pins and exempts each carried file that upstream changed between them, and that file's companions. A local edit to any other file beside the sync still fails. An edit inside a file the sync changed passes, because it looks like a conflict resolution. |
| The verify helper `.agents/skills/verify-pstack-hermes/scripts/pstack-verify` reads Hermes's output without a `hermes ... \| grep -q` pipe, finds its profile by exact name with `hermes profile show --`, and reads `hermes plugins list --plain`. | The plugins table cut the version and `doctor` failed. SIGPIPE under `pipefail` failed `up` and `doctor`. Twice, `grep -qw` took a dash-suffixed profile name for the exact name requested. | `tests/test_verify_helper.py` runs the script against `tests/fake_hermes.py`, which prints those three output shapes. Required in CI. The stand-in answers only the commands the helper runs today and exits 2 on any other. A change in Hermes's real output that it does not model goes unseen. |
| Only what happens in real use or on real data blocks a merge or becomes an issue: the shipped `upstream.json`, a real upstream pin, a real run. A failure seen only on an input built by hand, with no real path to it, goes in the review as constructed and blocks nothing. Tests may build any input. | Five issues were filed on inputs that no real config or upstream pin holds; pull requests fixed four of them and the fifth was closed as not planned. | Review only. Whether an input is real is a judgment, and `gh issue create` skips issue forms, so no template can require it. |

When a correction repeats a rule above that nothing enforces, raise it to a check in the same change.
