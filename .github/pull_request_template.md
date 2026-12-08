## Why

<!-- The problem this solves. One concern per pull request. -->

## What changed

-

## Verification

<!-- The commands you ran and their results. Name any check you skipped and why. -->

```text

```

- [ ] `python3 scripts/check_port.py --base origin/main` and `python3 -m unittest discover -s tests` pass
- [ ] A change to what the plugin loads bumps `plugin.yaml`'s version and adds its "Port changes" entry in `PORTING.md`
- [ ] No key, token, transcript, local path or host name in the diff, tests or fixtures
