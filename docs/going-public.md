# Opening the repository

How to make `Electivus/pstack-hermes` public by deleting it and recreating it public. Deleting a repository cannot be undone, and the new one starts with `main` only: pull requests, issues, Actions runs, rulesets and settings do not carry over. Which path to use, and when, is a maintainer decision. This page only fixes the order of the steps and how to check each one.

`R=Electivus/pstack-hermes`, and `gh` must be logged in as an admin of it. Every check below is a read (`GET`).

## What changes when the repository is public

- GitHub does not accept a push ruleset in a public repository. `Block secrets and runtime files` (target `push`) stops protecting the repository, and the `check-forbidden` job of `.github/workflows/ci.yml` replaces it. It fails a pull request or a push to `main` whose tree has a `.env` or `.env.*` file, a `*.db`, `*.sqlite`, `*.sqlite3`, `*.db-wal` or `*.db-shm` file, a `*.pem`, `*.key`, `*.p12` or `*.pfx` file, or a file over 1 MiB. The `main` ruleset requires it next to `python` and `scripts`.
- Pull requests can come from forks. Every workflow declares `permissions: contents: read`, every checkout sets `persist-credentials: false`, no workflow reads a secret, and none uses `pull_request_target` or `workflow_run`.
- The runs, logs and artifacts of Actions are public.

## Before deleting

1. Back up what lives only on GitHub: open pull requests and issues, the rulesets (`gh api repos/$R/rulesets`), the settings, and the Actions history you want to keep.
2. Audit the whole history for secrets, local paths, host names, account data and anything private. Anything found means stop and decide whether to rewrite history before opening.
3. Read the files a stranger reads first (`README.md`, `PORTING.md`, the skills) for private paths, internal names and a true install command.
4. Check the Actions side: `gh secret list -R $R` and `gh variable list -R $R` are empty, and `gh api repos/$R/actions/artifacts --jq .total_count` shows nothing you would not publish.

## Recreating

5. Create the new repository as public, empty, and push the audited `main` only. Do not push other branches or tags. The repository has no protection until step 7, so do not announce it before the end of step 11.
6. Wait for the `ci` run of that push and check that `check-forbidden` passed on the pushed commit. `ci.yml` runs only on a pull request and on a push to `main`, so this push is what starts it:
   ```bash
   gh run list -R $R --workflow ci.yml --branch main --event push --limit 1 --json headSha,status,conclusion
   gh api repos/$R/commits/main/check-runs --jq '.check_runs[]|select(.name=="check-forbidden")|"\(.head_sha) \(.status) \(.conclusion)"'
   ```
   Both must name the SHA you pushed, and the second must print `completed success`. If the check is missing, still running or red, stop here and do not apply the policy. The policy makes `check-forbidden` a required check on `main`: a red check there fails every pull request built on that tree, and a check that never runs never reports, so either way nothing merges.
7. Apply the policy. The script writes by default; only `--dry-run` keeps it to reads, and there is no `--apply` flag. Run the dry run first and read every write it prints, then run it without the flag:
   ```bash
   python3 scripts/apply_repo_policy.py $R --dry-run   # sends only GETs and prints each write it would make
   python3 scripts/apply_repo_policy.py $R             # makes those writes
   ```
   On a public repository the script skips the push ruleset, turns on private vulnerability reporting, and never changes visibility. Check:
   ```bash
   gh api repos/$R/rulesets --jq '.[]|"\(.name) \(.target) \(.enforcement)"'
   gh api repos/$R/rules/branches/main --jq '.[]|select(.type=="required_status_checks").parameters.required_status_checks[].context'
   gh api repos/$R/actions/permissions --jq '"\(.enabled) \(.allowed_actions) \(.sha_pinning_required)"'
   gh api repos/$R/actions/permissions/workflow --jq '"\(.default_workflow_permissions) \(.can_approve_pull_request_reviews)"'
   ```
   `Protect default branch` and `Protect release tags` must say `active`, and no `push` ruleset is listed. The contexts must be `python`, `scripts` and `check-forbidden`; if one is missing, stop. The last two lines must print `true selected true` and `read false`. The ruleset read shows what is required, not that the check ran; step 6 is what proved that.
8. Make fork pull requests wait for approval before their workflows run ([endpoint](https://docs.github.com/en/rest/actions/permissions)):
   ```bash
   gh api -X PUT repos/$R/actions/permissions/fork-pr-contributor-approval -f approval_policy=all_external_contributors
   gh api repos/$R/actions/permissions/fork-pr-contributor-approval --jq .approval_policy
   ```
   The read must print `all_external_contributors`.
9. Secret scanning and push protection, which now do the work the push ruleset did for secrets:
   ```bash
   gh api -X PATCH repos/$R \
     -f 'security_and_analysis[secret_scanning][status]=enabled' \
     -f 'security_and_analysis[secret_scanning_push_protection][status]=enabled'
   gh api repos/$R --jq '.security_and_analysis|"\(.secret_scanning.status) \(.secret_scanning_push_protection.status)"'
   ```
   The read must print `enabled enabled`.
10. Private vulnerability reporting (step 7 already asked for it):
    ```bash
    gh api repos/$R/private-vulnerability-reporting --jq .enabled
    ```
    It must print `true`. Then open `https://github.com/Electivus/pstack-hermes/security/advisories/new` signed in as a user who is not an admin and see that the form opens.
11. Dependabot. The version updates come from `.github/dependabot.yml` (GitHub Actions, weekly), which came with `main`. Alerts and security updates come from the policy:
    ```bash
    gh api repos/$R/vulnerability-alerts -i | head -1
    gh api repos/$R/automated-security-fixes --jq .enabled
    ```
    The first must say `204`, the second `true`.

Then read `gh api repos/$R --jq '.visibility'`, which must print `public`, and open a test pull request from a fork account to see the workflows wait for approval and `check-forbidden` run after it.

## Run it again

`python3 scripts/apply_repo_policy.py $R` is idempotent: it replaces each ruleset by name and sets the settings to the values in `.github/repository-policy.json`. It writes as soon as it runs, so run it with `--dry-run` first, as in step 7. On a private repository it also applies the push ruleset and leaves private vulnerability reporting alone, because the API accepts it only on a public one. Rename a required job and the policy must change in the same pull request.
