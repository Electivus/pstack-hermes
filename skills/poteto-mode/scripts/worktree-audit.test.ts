import { spawnSync } from "node:child_process";
import {
  chmodSync,
  mkdirSync,
  mkdtempSync,
  realpathSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterAll, beforeAll, expect, test } from "bun:test";

const script = join(import.meta.dir, "worktree-audit.sh");
const DAY = 86_400_000;

let root = "";
let repo = "";
let bin = "";

const run = (command: string, args: readonly string[], cwd: string) => {
  const result = spawnSync(command, args, { cwd, encoding: "utf8" });
  if (result.status !== 0)
    throw new Error(`${command} ${args.join(" ")}: ${result.stderr}`);
  return result.stdout;
};
const git = (cwd: string, ...args: string[]) => run("git", args, cwd);

const isoSeconds = (ms: number) =>
  new Date(ms).toISOString().replace(/\.\d{3}Z$/, "Z");
const localDay = (ms: number) => {
  const d = new Date(ms);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
};

const now = Date.now();
const worktree = (name: string) => join(root, "trees", name);

beforeAll(() => {
  root = realpathSync(mkdtempSync(join(tmpdir(), "worktree-audit-test-")));
  repo = join(root, "repo");
  bin = join(root, "bin");
  mkdirSync(repo);
  mkdirSync(bin);

  git(root, "init", "--quiet", "--bare", "-b", "main", "remote.git");
  git(repo, "init", "--quiet", "-b", "main");
  git(repo, "config", "user.email", "test@example.com");
  git(repo, "config", "user.name", "test");
  git(repo, "commit", "--quiet", "--allow-empty", "-m", "root");
  git(repo, "remote", "add", "origin", join(root, "remote.git"));
  git(repo, "push", "--quiet", "-u", "origin", "main");

  git(repo, "worktree", "add", "--quiet", "-b", "recent", worktree("recent"));
  git(worktree("recent"), "commit", "--quiet", "--allow-empty", "-m", "wip");
  git(repo, "worktree", "add", "--quiet", "-b", "recent-r37", worktree("recent-r37"));
  git(repo, "worktree", "add", "--quiet", "-b", "old", worktree("old"));
  git(repo, "worktree", "add", "--quiet", "-b", "live", worktree("live"));
  git(repo, "worktree", "lock", "--reason", `hermes pid=${process.pid}`, worktree("live"));
  const exited = spawnSync("true");
  git(repo, "worktree", "add", "--quiet", "-b", "dead", worktree("dead"));
  git(repo, "worktree", "lock", "--reason", `hermes pid=${exited.pid}`, worktree("dead"));

  const prompts = [
    { cwd: worktree("recent"), at: now - DAY },
    { cwd: join(worktree("recent"), "src"), at: now - 2 * DAY },
    { cwd: worktree("old"), at: now - 30 * DAY },
    { cwd: worktree("old"), at: now - 40 * DAY },
  ].map(({ cwd, at }, index) =>
    JSON.stringify({
      cwd,
      session_id: `session-${index}`,
      index: 1,
      created_at: isoSeconds(at),
      role: "user",
      text: "prompt",
    })
  );
  const fixture = join(root, "prompts.jsonl");
  writeFileSync(fixture, `${prompts.join("\n")}\n`);

  // Mirrors `hermes sessions export - --cwd <path> --only user-prompts`:
  // records whose session cwd is the path or under it, without the cwd field.
  const stubs = {
    hermes: `#!/usr/bin/env bash
[ "$1 $2 $3" = "sessions export -" ] || exit 2
case " $* " in *" --only user-prompts "*) ;; *) exit 2 ;; esac
cwd=""
while [ $# -gt 0 ]; do case "$1" in --cwd) cwd="$2"; shift 2 ;; *) shift ;; esac; done
jq -c --arg p "$cwd" 'select(.cwd == $p or (.cwd | startswith($p + "/"))) | del(.cwd)' "${fixture}"
`,
    gh: "#!/bin/sh\nexit 1\n",
    origin: "#!/bin/sh\nexit 1\n",
  };
  for (const [name, body] of Object.entries(stubs)) {
    writeFileSync(join(bin, name), body);
    chmodSync(join(bin, name), 0o755);
  }
});

afterAll(() => {
  if (root) rmSync(root, { recursive: true, force: true });
});

const audit = () => {
  const result = spawnSync("bash", [script, "-b", "origin/main", repo], {
    encoding: "utf8",
    env: { ...process.env, HOME: root, PATH: `${bin}:${process.env.PATH}` },
  });
  expect(result.status).toBe(0);
  const rows = result.stdout
    .trim()
    .split("\n")
    .filter((line) => !line.startsWith("# ") && !line.startsWith("SIZE\t"))
    .map((line) => line.split("\t"));
  return Object.fromEntries(
    rows.map((cells) => [cells[8], { lastChat: cells[6], bucket: cells[7] }])
  );
};

test("reads LAST_CHAT from Hermes sessions and live hermes -w locks", () => {
  expect(audit()).toEqual({
    [worktree("recent")]: {
      lastChat: localDay(now - DAY),
      bucket: "verify-recent-chat",
    },
    [worktree("recent-r37")]: { lastChat: "-", bucket: "safe" },
    [worktree("old")]: { lastChat: localDay(now - 30 * DAY), bucket: "safe" },
    [worktree("live")]: { lastChat: "live", bucket: "verify-recent-chat" },
    [worktree("dead")]: { lastChat: "-", bucket: "safe" },
  });
});
