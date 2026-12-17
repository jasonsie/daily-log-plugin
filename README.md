# daily-log

A plugin for Claude Code, Codex, Pi and Antigravity that keeps a daily work journal in one
grammar. The journal is a folder of plain week files, one per week, such as `2026/Oct/week-5`.
Three writers share it: you by hand, agents through the `daily-log` command, and the day pass.
The day pass is a job that runs at 04:00, reads yesterday's sessions, and logs the work no entry
covers yet.

```
- [X] my-project: worktree flow, build and verify
	- keyword: hooks
	- description: guard moves a clashing session to a linked worktree; merged
```

## Install

In Claude Code, add the marketplace and install the plugin:

```bash
claude plugin marketplace add jasonsie/daily-log-plugin
claude plugin install daily-log@daily-log-marketplace
```

While the plugin is enabled, Claude Code puts its `daily-log` command on the Bash tool's PATH.
For a shell, link `bin/daily-log` into a folder on your PATH, such as `~/.local/bin`.
[agent-setup](https://github.com/jasonsie/agent-setup) installs the plugin in all four agents and links
the command. By hand, in Codex, Pi or Antigravity: add this repo with the agent's own plugin command,
then link `bin/daily-log` as above.

The command needs Python 3.11 or later and nothing else.

## Use

```bash
daily-log add --done "<project>: <what>" "keyword: <tags>" "description: <one line>"
daily-log show                 # today's block
daily-log path                 # today's week file
daily-log day --date today     # the evidence the day pass reads, for today
```

The journal root is `--root`, else `$DAILY_LOGGER_ROOT`, else the default in
[LOG-FORMAT.md](skills/daily-log/LOG-FORMAT.md), which holds the whole grammar. In an agent,
say "log it" and the `daily-log` skill writes the entry.

## The day pass

`daily-log day --write` gathers the evidence for yesterday and the three days before it: each
day's sessions from Claude Code, Codex and Pi, and the repositories they worked in. It pipes that
evidence into one headless `claude -p` session, which may only run `daily-log add`. A day without
sessions starts no session.

Schedule it once on a Mac; `daily-log schedule` installs the LaunchAgent `com.daily-log.day`,
which runs the pass every day at 04:00, or at the next wake when the Mac was asleep:

```bash
daily-log schedule --dry-run   # show the plist, write nothing
daily-log schedule             # install and load it
daily-log schedule --check     # written and loaded?
daily-log schedule --uninstall
```

It needs `claude` on PATH, and refuses while an older LaunchAgent for the same pass is installed.

## Develop

```bash
python3 -m unittest discover -s tests -v
claude plugin validate .
```

See [AGENTS.md](AGENTS.md) for the layout and the rules for changes.
