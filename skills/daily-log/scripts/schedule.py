#!/usr/bin/env python3
"""schedule: run the day pass every day at 04:00 as a macOS LaunchAgent; writes unless --dry-run.

  daily-log schedule [--dry-run] [--uninstall] [--check] [--home DIR]

At 04:00, when the journal's day closes, launchd runs `daily-log day --write`: the evidence of the
day's work, piped into one headless Claude Code session that writes the journal entries
(day_pass.py). A Mac asleep at 04:00 runs it at its next wake. This command only schedules that
run. It writes one file, ~/Library/LaunchAgents/com.daily-log.day.plist, and loads it with
`launchctl bootstrap gui/<uid>`, booting out a copy that is already loaded first, so a changed
plist takes effect at once. Output and errors go to ~/Library/Logs/daily-log/day.log.

The job runs the `daily-log` command at ~/.local/bin/daily-log when it is there, else the one on
PATH, as found (a link is not resolved, so the job follows the link's updates). A command found only
inside a plugin cache folder named for its version is refused: the next plugin update would remove
it. launchd starts a job with a minimal PATH, so the plist sets one: ~/.local/bin; the command's
folder; the folder of the `claude` found on PATH, as found; the folder of the python running this
(daily-log needs 3.11+, and the system python3 is older; a pyenv shim folder stays valid across
versions); then /usr/bin and /bin, for git. Run it again after any of them moves.

Refused: no `claude` on PATH (the job would fail every night); ai-dotfiles' own LaunchAgent for the
day pass still installed (two passes would run); a file at the plist's path that this command did
not write (it carries a `daily-log` key), a symlink or a folder there, on install and on uninstall.
The old plist is backed up under ~/.local/state/daily-log/launchd before it is replaced or removed.
launchctl runs only when --home is the account's home folder by the user database (not $HOME), so a
run against another folder (a test, a trial) never touches launchd. --uninstall boots the job out
and removes the plist; the log stays. --check reports whether the job is written and loaded.
Off macOS nothing is scheduled. Python 3.11+, stdlib only.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import plistlib
import pwd
import shutil
import subprocess
import sys
import tempfile
from xml.parsers.expat import ExpatError

LABEL = 'com.daily-log.day'
PLIST = f'Library/LaunchAgents/{LABEL}.plist'
LOG = 'Library/Logs/daily-log/day.log'
MARKER = {'daily-log': 'day'}  # a key only this command writes: how it knows its own plist
OLD_LABEL = 'com.ai-dotfiles.daily-log-day'  # ai-dotfiles' LaunchAgent for the same pass, before this plugin
OLD_PLIST = f'Library/LaunchAgents/{OLD_LABEL}.plist'
OLD_REMOVAL = ("in the ai-dotfiles checkout run `python3 lib/install/launchd.py --uninstall`, "
               "or a full ai-dotfiles install once it pins this plugin")
HOUR, MINUTE = 4, 0  # the hour the journal's day closes (day_pass.CUTOFF)
STATE = '.local/state/daily-log'
BACKUP = 'launchd'  # folder name under STATE
LINKED = '.local/bin/daily-log'  # where an installer links the plugin's command
PLUGIN_CACHE = '.claude/plugins/'  # Claude Code keeps installed plugins here, a folder per version


# --- files, as one change each ------------------------------------------------------------

def state(path):
    if path.is_symlink():
        return ('link', os.readlink(path))
    if path.is_file():
        return ('file', path.read_bytes(), path.stat().st_mode & 0o777)
    return ('other',) if path.exists() else ('absent',)


def put(path, wanted):
    """Set one path to a state atomically: build it beside the path, then rename it over."""
    if wanted == ('absent',):
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        new = Path(temp) / 'new'
        new.write_bytes(wanted[1])
        new.chmod(wanted[2])
        os.replace(new, path)


def apply(home, changes):
    """Write every change or none; each file about to be replaced is first copied into a new
    backup-* folder under STATE, which is returned."""
    for path, before, _ in changes:
        if state(path) != before:
            raise ValueError(f'Concurrent edit detected: {path}')
    saved = None
    files = [(path, before) for path, before, _ in changes if before[0] == 'file']
    if files:
        root = home / STATE / BACKUP
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        saved = Path(tempfile.mkdtemp(prefix='backup-', dir=root))
        for path, before in files:
            put(saved / (path.relative_to(home) if path.is_relative_to(home) else path.name), before)
    done = []
    try:
        for path, before, after in changes:
            done.append((path, before))
            put(path, after)
    except BaseException:
        for path, before in reversed(done):
            put(path, before)
        raise
    return saved


def show(changes, write):
    for path, before, after in changes:
        verb = 'remove' if after == ('absent',) else 'update' if before[0] == 'file' else 'write'
        print(f'{verb.capitalize()}: {path}' if write else f'Would {verb}: {path}')


# --- the job ------------------------------------------------------------------------------

def arguments(command):
    """What launchd runs: the day pass, evidence and writing session both (day_pass.py)."""
    return [command, 'day', '--write']


def command_path(home):
    """The `daily-log` the job runs, as found: the linked one, else the one on PATH. Refused when
    missing, or when only a plugin cache folder named for its version holds it."""
    linked = home / LINKED
    if linked.is_file():
        return str(linked)
    found = shutil.which('daily-log')
    if not found:
        raise ValueError(f'daily-log not found at {linked} or on PATH; link the plugin\'s bin/daily-log there')
    found = os.path.abspath(found)
    if PLUGIN_CACHE in found:
        raise ValueError(f'daily-log is only in a versioned plugin cache ({found}), which the next plugin update '
                         f'removes; link the plugin\'s bin/daily-log into ~/.local/bin first')
    return found


def python_folder():
    """The folder the job finds python3 in: that of the python running this. A pyenv version
    folder changes with the version, so there pyenv's shims folder stands in, which stays valid."""
    folder = os.path.dirname(sys.executable or '')
    root = os.environ.get('PYENV_ROOT') or os.path.expanduser('~/.pyenv')  # pyenv's default root
    if folder and Path(folder).is_relative_to(Path(root) / 'versions'):
        shims = Path(root) / 'shims'
        if (shims / 'python3').is_file():
            return str(shims)
    return folder


def search_path(home, claude, command):
    """The job's PATH, without repeats or an empty entry (which would mean the current folder)."""
    folders = [str(home / '.local/bin'), os.path.dirname(command), os.path.dirname(claude or ''),
               python_folder(), '/usr/bin', '/bin']
    return ':'.join(dict.fromkeys(folder for folder in folders if folder))


def content(home, claude, command):
    """The plist as bytes; its keys are sorted, so a run on the same machine writes the same bytes."""
    log = str(home / LOG)
    return plistlib.dumps({
        'Label': LABEL,
        **MARKER,
        'ProgramArguments': arguments(command),
        'StartCalendarInterval': {'Hour': HOUR, 'Minute': MINUTE},
        'RunAtLoad': False,
        'WorkingDirectory': str(home),
        'EnvironmentVariables': {'HOME': str(home), 'PATH': search_path(home, claude, command)},
        'StandardOutPath': log,
        'StandardErrorPath': log,
    })


def ours(data):
    """True when `data` is a property list this command wrote: its Label and its marker."""
    try:
        found = plistlib.loads(data)
    except (ValueError, ExpatError):
        return False
    return (isinstance(found, dict) and found.get('Label') == LABEL
            and all(found.get(key) == value for key, value in MARKER.items()))


def plan(home, wanted):
    """[(path, before, after)] to set the plist to `wanted` (bytes, or None to remove it); empty when
    it is already so, mode included (launchd refuses a plist others can write). What is there and is
    not our plist is refused, a symlink or a folder too."""
    path = home / PLIST
    before = state(path)
    if before[0] == 'link':
        raise ValueError(f'Not written by daily-log schedule (a symlink); refusing to write through it: {path}')
    if before[0] == 'other':
        raise ValueError(f'Not written by daily-log schedule (not a file); refusing to replace: {path}')
    if before[0] == 'file' and not ours(before[1]):
        raise ValueError(f'Not written by daily-log schedule; refusing to replace: {path}')
    after = ('absent',) if wanted is None else ('file', wanted, 0o644)
    return [] if after == before else [(path, before, after)]


def real_home():
    """The account's home folder from the user database, whatever $HOME says: a run with HOME
    pointed at a test folder must never reach the user's launchd."""
    return Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()


def load(home, plist, uninstall):
    """Have launchd run the job from `plist` (a loaded copy goes first), or on `uninstall` only drop
    it. Does nothing unless `home` is the real home folder. Returns whether launchctl ran."""
    if home != real_home():
        return False
    domain = f'gui/{os.getuid()}'
    print(f'Run: launchctl bootout {domain}/{LABEL}')
    subprocess.run(['launchctl', 'bootout', f'{domain}/{LABEL}'], capture_output=True)  # not loaded: fine
    if not uninstall:
        print(f'Run: launchctl bootstrap {domain} {plist}')
        try:
            subprocess.run(['launchctl', 'bootstrap', domain, str(plist)], check=True, capture_output=True, text=True)
        except subprocess.CalledProcessError as error:
            raise ValueError(f'launchctl bootstrap failed (exit {error.returncode}): {(error.stderr or "").strip()}; '
                             f'{plist} is written, and launchd loads it at the next login') from error
    return True


def install(home, apply_changes=False, uninstall=False):
    """Write the plist and load it, or boot the job out and remove the plist; the number of changes."""
    if sys.platform != 'darwin':
        print('schedule: not macOS; nothing scheduled')
        return 0
    wanted = None
    if not uninstall:
        if state(home / OLD_PLIST) != ('absent',):
            raise ValueError(f'ai-dotfiles still schedules the day pass ({home / OLD_PLIST}); two day passes would '
                             f'run each night. Remove it first: {OLD_REMOVAL}')
        found = shutil.which('claude')
        if not found:
            raise ValueError('claude not on PATH; the day pass needs it, so nothing is scheduled')
        wanted = content(home, os.path.abspath(found), command_path(home))
    changes = plan(home, wanted)
    show(changes, apply_changes)
    if changes and wanted and not apply_changes:
        print(wanted.decode(), end='')
    if apply_changes and changes:
        plist = home / PLIST
        if uninstall:
            load(home, plist, True)  # the job goes before its file
        else:
            (home / LOG).parent.mkdir(parents=True, exist_ok=True, mode=0o700)  # launchd will not make it
        saved = apply(home, changes)
        if saved:
            print(f'Backup: {saved}')
        if not uninstall:
            load(home, plist, False)
    return len(changes)


def check(home):
    """[(status, line)]: whether the job is written and, in the real home, loaded."""
    plist = home / PLIST
    lines = []
    if state(home / OLD_PLIST) != ('absent',):
        lines.append(('FAIL', f'{OLD_LABEL} still installed: two day passes run ({OLD_REMOVAL})'))
    if not plist.is_file():
        return lines + [('FAIL', f'not scheduled: {plist} missing (run: daily-log schedule)')]
    if home != real_home():
        return lines + [('ok', f'{LABEL} written (launchd not asked: not the account\'s home)')]
    loaded = subprocess.run(['launchctl', 'print', f'gui/{os.getuid()}/{LABEL}'], capture_output=True)
    if loaded.returncode == 0:
        return lines + [('ok', f'{LABEL} loaded')]
    return lines + [('FAIL', f'{LABEL} not loaded (run: daily-log schedule)')]


def main(argv=None):
    options = argparse.ArgumentParser(prog='daily-log schedule', description=__doc__,
                                      formatter_class=argparse.RawDescriptionHelpFormatter)
    options.add_argument('--home', type=lambda p: Path(p).expanduser().resolve(), default=Path.home().resolve(),
                         help='home folder to schedule in (default: ~)')
    action = options.add_mutually_exclusive_group()
    action.add_argument('--uninstall', action='store_true', help='boot the job out and remove its plist')
    action.add_argument('--check', action='store_true', help='report whether the job is written and loaded')
    options.add_argument('--dry-run', action='store_true', help='preview only; write nothing')
    args = options.parse_args(argv)
    if args.check:
        lines = check(args.home)
        for status, line in lines:
            print(f'{status}: {line}')
        return 0 if all(status == 'ok' for status, _ in lines) else 1
    try:
        count = install(args.home, not args.dry_run, args.uninstall)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f'schedule: {error}', file=sys.stderr)
        return 1
    print(f'schedule: {count} changes')
    return 0


if __name__ == '__main__':
    sys.exit(main())
