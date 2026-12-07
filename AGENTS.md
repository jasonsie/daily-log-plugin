# daily-log plugin

## Interface contracts

- `skills/daily-log/scripts/agent_sessions.py` is loaded by path from outside this repository:
  ai-dotfiles' herdr-title loads it from the pinned plugin's checkout. Keep it one file, standard
  library only, and keep its path and its public interface (`window`, `sessions`, `read`,
  `last_reply`, `note_since_prompt`, `is_temp`, `Session`, `Turn`, `STORES`, `CLIS`); moving or
  renaming it is a breaking change for that pin.
