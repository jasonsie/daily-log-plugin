# daily-log plugin: maintainer notes

A plugin: one skill, `daily-log`, and the `daily-log` command. `CLAUDE.md` links to this file.

## Map

| Path | What |
|---|---|
| `.claude-plugin/plugin.json` | The plugin and its one `version` |
| `.antigravity-plugin/plugin.json` | Antigravity's manifest; `name`, `version`, `description` and `author` equal `plugin.json`'s (`PackagingTest`) |
| `.claude-plugin/marketplace.json` | `daily-log-marketplace`; its entry carries no `version` |
| `bin/daily-log` | The command; runs `daily_log.py` with the same arguments, through a symlink too |
| `skills/daily-log/SKILL.md` | How an agent logs, and the day pass's instructions (the "Day pass" section) |
| `skills/daily-log/LOG-FORMAT.md` | The journal's grammar, the one every writer follows |
| `skills/daily-log/TUTOR-DAILY.md` | The template `daily-log tutor-daily` renders for each learning key's morning task |
| `skills/daily-log/scripts/daily_log.py` | The writer: `add`, `show`, `path`, `day`, `tutor-daily` |
| `skills/daily-log/scripts/day_pass.py` | The day pass: the evidence, and with `--write` the headless session that writes from it |
| `skills/daily-log/scripts/schedule.py` | `daily-log schedule`: the 04:00 LaunchAgent `com.daily-log.day`, marked by its `daily-log` key |
| `skills/daily-log/scripts/agent_sessions.py` | The Claude Code, Codex and Pi session stores behind one interface |
| `skills/daily-log/agents/openai.yaml` | Codex display metadata |
| `tests/` | Offline unit tests; `support.py` puts the scripts on `sys.path` |

## Rules for changes

- Callers run the bare `daily-log`. A path into the plugin breaks, except the contracts below.
- One version, in both manifests. Release: bump them, merge, then `claude plugin tag --push`
  (tag `daily-log--vX.Y.Z`). agent-setup pins that tag, installs the plugin and links the command.
- Every script is Python 3.11+, standard library only.
- The day pass's session may only run `daily-log add` (`CLAUDE_ARGS`); widening that is a
  security change, not a refactor.

## Interface contracts

- `skills/daily-log/scripts/agent_sessions.py` is loaded by path from outside this repository:
  agent-flow's herdr-title follows the `~/.local/bin/daily-log` link to the plugin and loads it
  from there. Keep it one file, standard library only, and keep its path, the place of
  `bin/daily-log` in the plugin, and its public interface (`window`, `sessions`, `read`,
  `last_reply`, `note_since_prompt`, `is_temp`, `Session`, `Turn`, `STORES`, `CLIS`); moving or
  renaming it is a breaking change for herdr-title.
- `skills/daily-log/scripts/daily_log.py` is vendored by learning-tutor as its sandbox
  fallback, and its drift test compares bytes. Keep the writer one file that imports nothing else
  of the plugin.

## Verify

```bash
python3 -m unittest discover -s tests -v   # Python 3.11+
claude plugin validate .
agy plugin validate .                      # it warns that AGENTS.md is never loaded: expected
# by hand, it opens a session: claude --plugin-dir .   (this checkout instead of the installed copy)
```
