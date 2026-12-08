"""Stands in for the `hermes` CLI in test_verify_helper.py.

It answers the commands pstack-verify runs, with the output shapes that gave that helper false results:

- `plugins list` without `--plain` is a table that cuts the Version column to 12 characters and an ellipsis
  once a plugin with a long Source is installed.
- A command named in `long` keeps printing after its first lines, so a `grep -q` reader that stops early
  breaks the pipe. Hermes then exits 120, as Python does when its last flush finds the pipe closed.
- `-p <name>` and `profile show <name>` fail for a missing profile even when another profile's name starts
  with it.

State lives in the JSON file named by $FAKE_HERMES_STATE: `home` (each profile gets <home>/<name>/config.yaml),
`profiles`, `plugins` as [status, source, version, name] rows, and `long`.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

LONG_SOURCE = 30


def pad(lines: int = 300_000) -> None:
    try:
        for i in range(lines):
            sys.stdout.write(f"filler {i}\n")
        sys.stdout.flush()
    except BrokenPipeError:
        os._exit(120)


def plugins_table(rows: list[list[str]]) -> None:
    cut = any(len(source) > LONG_SOURCE for _status, source, _version, _name in rows)
    for status, source, version, name in rows:
        shown = version[:12] + "…" if cut and len(version) > 12 else version
        print(f"│ {name:<20} │ {status:<11} │ {shown:<13} │ {source} │")


def main(argv: list[str]) -> int:
    path = Path(os.environ["FAKE_HERMES_STATE"])
    state = json.loads(path.read_text(encoding="utf-8"))
    home = Path(state["home"])
    profile = None
    if argv[:1] == ["-p"]:
        profile, argv = argv[1], argv[2:]
        if profile not in state["profiles"]:
            print(f"Profile '{profile}' does not exist", file=sys.stderr)
            return 1
    command = " ".join(argv[:2])
    names = [arg for arg in argv[2:] if not arg.startswith("-")]

    if command == "profile list":
        for name in state["profiles"]:
            print(f" {'◆' if name == 'default' else ' '}{name}")
    elif command == "profile show":
        if not names or names[0] not in state["profiles"]:
            print(f"Profile '{names[0] if names else ''}' does not exist", file=sys.stderr)
            return 1
        print(f"Profile: {names[0]}")
    elif command == "profile create":
        if names[0] in state["profiles"]:
            print(f"Profile '{names[0]}' already exists", file=sys.stderr)
            return 1
        state["profiles"].append(names[0])
        (home / names[0]).mkdir(parents=True)
        (home / names[0] / "config.yaml").write_text("{}\n", encoding="utf-8")
        path.write_text(json.dumps(state), encoding="utf-8")
    elif command == "config path" and profile:
        print(home / profile / "config.yaml")
    elif command in ("config set", "plugins enable", "plugins disable") and profile:
        pass
    elif command == "plugins list" and profile:
        if "--plain" in argv:
            for status, source, version, name in state["plugins"]:
                print(f"{status:12} {source:8} {version:8} {name}")
        else:
            plugins_table(state["plugins"])
    elif command == "auth list" and profile:
        print("xai-oauth (1 credentials):")
        print("  #1  oauth  shared root")
    elif command == "pstack roles" and profile:
        print("{}")
    elif command == "pstack skills" and profile:
        print("pstack skills: plugin skills (read-only)")
    else:
        print(f"fake hermes: no answer for {' '.join(argv)!r}", file=sys.stderr)
        return 2
    if command in state.get("long", []):
        pad()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
