"""schedule: `daily-log schedule` installs, checks and removes the LaunchAgent that runs the day pass.

Run: python3 -m unittest discover -s tests -p 'test_schedule.py' -v
"""
from contextlib import redirect_stderr, redirect_stdout
import io
import os
from pathlib import Path
import plistlib
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from support import ROOT, SCRIPTS

import day_pass  # noqa: E402
import schedule  # noqa: E402

CLAUDE = '/fake/bin/claude'
LABEL = 'com.daily-log.day'
OLD_LABEL = 'com.ai-dotfiles.daily-log-day'  # ai-dotfiles' own LaunchAgent, before the plugin
FOREIGN = {  # what may sit at the plist's path and is not ours
    'another label, no marker': plistlib.dumps({'Label': 'com.example.other', 'ProgramArguments': ['/bin/true']}),
    'our label, no marker': plistlib.dumps({'Label': LABEL, 'ProgramArguments': ['/bin/true']}),
    'our marker, another label': plistlib.dumps({'Label': 'com.example.other', 'daily-log': 'day'}),
    'another marker value': plistlib.dumps({'Label': LABEL, 'daily-log': 'something else'}),
    'a list': plistlib.dumps([LABEL]),
    'an empty file': b'',
    'text': b'hello',
    'truncated xml': b'<?xml version="1.0" encoding="UTF-8"?>\n<plist version="1.0"><dict>',
}


class ScheduleTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='schedule 空間 ')
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name).resolve()
        self.plist = self.home / 'Library/LaunchAgents' / f'{LABEL}.plist'
        self.old_plist = self.home / 'Library/LaunchAgents' / f'{OLD_LABEL}.plist'
        self.logs = self.home / 'Library/Logs/daily-log'
        self.command = self.home / '.local/bin/daily-log'  # where an installer links the plugin's command
        self.command.parent.mkdir(parents=True)
        self.command.symlink_to(ROOT / 'bin/daily-log')
        self.claude = CLAUDE  # what `which claude` finds; None for no claude
        self.on_path = None  # what `which daily-log` finds
        self.calls = []  # every command handed to subprocess.run: none may reach the real launchctl
        self.plist_there = []  # whether the plist existed at each call
        self.statuses = {}  # launchctl verb -> the exit status to fake
        self.output = ''
        for patcher in (patch.object(schedule.shutil, 'which', self.which),
                        patch.object(schedule.subprocess, 'run', self.launchctl),
                        patch.object(schedule.sys, 'platform', 'darwin')):
            patcher.start()
            self.addCleanup(patcher.stop)

    def which(self, name, *_):
        return {'claude': self.claude, 'daily-log': self.on_path}.get(name)

    def launchctl(self, command, **kwargs):
        self.calls.append(command)
        self.plist_there.append(self.plist.exists())
        status = self.statuses.get(command[1], 0)
        if status and kwargs.get('check'):
            raise subprocess.CalledProcessError(status, command, '', 'Bootstrap failed: 5: Input/output error\n')
        return subprocess.CompletedProcess(command, status, '', '')

    def install(self, apply=False, uninstall=False):
        out = io.StringIO()
        try:
            with redirect_stdout(out):
                return schedule.install(self.home, apply, uninstall)
        finally:
            self.output = out.getvalue()

    def data(self):
        return plistlib.loads(self.plist.read_bytes())

    def backups(self):
        return sorted((self.home / schedule.STATE / 'launchd').glob('backup-*'))

    def library(self):
        return self.home / 'Library'

    def real_home(self):
        patcher = patch.object(schedule, 'real_home', return_value=self.home)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = schedule.main(['--home', str(self.home), *args])
        return status, out.getvalue(), err.getvalue()

    # --- what the job runs -----------------------------------------------------------------

    def test_the_job_runs_the_day_pass_when_the_journals_day_closes(self):
        self.assertEqual(schedule.arguments(str(self.command)), [str(self.command), 'day', '--write'])
        self.assertEqual((schedule.HOUR, schedule.MINUTE), (day_pass.CUTOFF, 0))

    def test_the_command_is_the_linked_one_as_found(self):
        self.assertEqual(schedule.command_path(self.home), str(self.command))  # the link, not its target

    def test_without_a_link_the_command_on_path_is_used(self):
        self.command.unlink()
        self.on_path = '/opt/tools/bin/daily-log'
        self.assertEqual(schedule.command_path(self.home), '/opt/tools/bin/daily-log')

    def test_a_pyenv_version_folder_gives_way_to_the_shims_folder(self):
        root = self.home / 'pyenv'
        (root / 'shims').mkdir(parents=True)
        (root / 'shims/python3').write_text('')
        shims = str(root / 'shims')
        versions = [str(root / 'versions' / name / 'bin/python3') for name in ('3.12.8', '3.11.9')]
        for executable, wanted in [*((v, shims) for v in versions), ('/opt/py/bin/python3', '/opt/py/bin')]:
            with self.subTest(executable), patch.dict(os.environ, {'PYENV_ROOT': str(root)}):
                with patch.object(schedule.sys, 'executable', executable):
                    self.assertEqual(schedule.python_folder(), wanted)
        with patch.object(schedule.sys, 'executable', versions[0]):
            (root / 'shims/python3').unlink()
            with patch.dict(os.environ, {'PYENV_ROOT': str(root)}):  # nothing to stand in
                self.assertEqual(schedule.python_folder(), os.path.dirname(versions[0]))

    def test_the_job_path_has_no_repeats_and_no_empty_entry(self):
        with patch.object(schedule.sys, 'executable', '/opt/py/bin/python3'):
            self.assertEqual(schedule.search_path(self.home, CLAUDE, str(self.command)),
                             ':'.join([f'{self.home}/.local/bin', '/fake/bin', '/opt/py/bin', '/usr/bin', '/bin']))
            self.assertEqual(schedule.search_path(self.home, CLAUDE, '/opt/tools/bin/daily-log'),
                             ':'.join([f'{self.home}/.local/bin', '/opt/tools/bin', '/fake/bin', '/opt/py/bin',
                                       '/usr/bin', '/bin']))
        with patch.object(schedule.sys, 'executable', ''):
            self.assertEqual(schedule.search_path(self.home, f'{self.home}/.local/bin/claude', str(self.command)),
                             ':'.join([f'{self.home}/.local/bin', '/usr/bin', '/bin']))

    # --- uninstall -------------------------------------------------------------------------

    # --- check -----------------------------------------------------------------------------

    # --- the command line ------------------------------------------------------------------



