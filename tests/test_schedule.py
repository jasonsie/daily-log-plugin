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

    def test_a_command_only_in_a_versioned_plugin_cache_is_refused(self):
        self.command.unlink()
        self.on_path = str(self.home / '.claude/plugins/cache/daily-log-marketplace/daily-log/1.0.0/bin/daily-log')
        with self.assertRaisesRegex(ValueError, 'versioned plugin cache.*~/.local/bin'):
            self.install(apply=True)
        self.assertFalse(self.library().exists())

    def test_no_command_at_all_is_refused(self):
        self.command.unlink()
        with self.assertRaisesRegex(ValueError, 'daily-log not found'):
            self.install(apply=True)
        self.assertFalse(self.library().exists())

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

    def test_the_real_home_comes_from_the_user_database_not_the_environment(self):
        with patch.dict(os.environ, {'HOME': str(self.home)}):
            self.assertNotEqual(schedule.real_home(), self.home)
            self.assertFalse(schedule.load(self.home, self.plist, False))
        self.assertEqual(self.calls, [])

    # --- install ---------------------------------------------------------------------------

    def test_preview_writes_nothing_and_counts_one(self):
        self.assertEqual(self.install(), 1)
        self.assertFalse(self.library().exists())
        self.assertIn(f'Would write: {self.plist}', self.output)
        self.assertEqual(self.calls, [])

    def test_preview_prints_the_plist_it_would_write(self):
        self.install()
        self.assertIn('<string>com.daily-log.day</string>', self.output)
        self.assertIn('<key>ProgramArguments</key>', self.output)
        self.install(apply=True)
        self.assertNotIn('<key>ProgramArguments</key>', self.output)  # a write names the file only
        self.assertEqual(self.install(), 0)
        self.assertEqual(self.output, '')  # nothing to change, nothing to show

    def test_apply_writes_the_agent_and_a_second_apply_changes_nothing(self):
        self.assertEqual(self.install(apply=True), 1)
        self.assertIn(f'Write: {self.plist}', self.output)
        self.assertNotIn('Backup', self.output)
        self.assertEqual(self.plist.stat().st_mode & 0o777, 0o644)
        log = str(self.logs / 'day.log')
        self.assertEqual(self.data(), {
            'Label': LABEL,
            'daily-log': 'day',
            'ProgramArguments': [str(self.command), 'day', '--write'],
            'StartCalendarInterval': {'Hour': 4, 'Minute': 0},
            'RunAtLoad': False,
            'WorkingDirectory': str(self.home),
            'EnvironmentVariables': {'HOME': str(self.home),
                                     'PATH': schedule.search_path(self.home, CLAUDE, str(self.command))},
            'StandardOutPath': log,
            'StandardErrorPath': log,
        })
        self.assertEqual(self.logs.stat().st_mode & 0o777, 0o700)  # launchd will not make the folder
        self.assertEqual(self.calls, [])  # a temp home is not the user's: launchctl never runs
        written = self.plist.read_bytes()
        self.assertEqual(self.install(apply=True), 0)
        self.assertEqual(self.install(), 0)
        self.assertEqual(self.plist.read_bytes(), written)
        self.assertEqual(self.backups(), [])

    def test_another_claude_rewrites_the_file_in_place_and_the_old_one_is_backed_up(self):
        self.install(apply=True)
        old = self.plist.read_bytes()
        self.claude = '/elsewhere/claude'
        self.assertEqual(self.install(), 1)
        self.assertEqual(self.plist.read_bytes(), old)
        self.assertEqual(self.install(apply=True), 1)
        self.assertIn('/elsewhere', self.data()['EnvironmentVariables']['PATH'].split(':'))
        (backup,) = self.backups()
        self.assertEqual((backup / 'Library/LaunchAgents' / self.plist.name).read_bytes(), old)
        self.assertIn(f'Update: {self.plist}', self.output)
        self.assertIn(f'Backup: {backup}', self.output)

    def test_a_plist_others_can_write_is_put_right(self):
        self.install(apply=True)
        self.plist.chmod(0o666)
        self.assertEqual(self.install(apply=True), 1)
        self.assertEqual(self.plist.stat().st_mode & 0o777, 0o644)

    def test_refuses_a_plist_it_did_not_write(self):
        self.plist.parent.mkdir(parents=True)
        for what, data in FOREIGN.items():
            with self.subTest(what):
                self.plist.write_bytes(data)
                for uninstall in (False, True):
                    for apply in (False, True):
                        with self.assertRaisesRegex(ValueError, 'refusing'):
                            self.install(apply, uninstall)
                self.assertEqual(self.plist.read_bytes(), data)
        self.assertFalse((self.home / 'Library/Logs').exists())
        self.assertFalse((self.home / schedule.STATE).exists())
        self.assertEqual(self.calls, [])

    def test_refuses_a_symlink_or_a_folder_in_its_place(self):
        real = self.home / 'elsewhere.plist'
        real.write_bytes(schedule.content(self.home, CLAUDE, str(self.command)))
        self.plist.parent.mkdir(parents=True)
        self.plist.symlink_to(real)
        for uninstall in (False, True):
            with self.assertRaisesRegex(ValueError, 'symlink.*refusing'):
                self.install(apply=True, uninstall=uninstall)
        self.assertEqual(self.plist.readlink(), real)
        self.plist.unlink()
        self.plist.mkdir()
        for uninstall in (False, True):
            with self.assertRaisesRegex(ValueError, 'not a file.*refusing'):
                self.install(apply=True, uninstall=uninstall)
        self.assertTrue(self.plist.is_dir())
        self.assertEqual(self.calls, [])

    def test_refuses_while_ai_dotfiles_old_agent_is_installed(self):
        self.old_plist.parent.mkdir(parents=True)
        self.old_plist.write_bytes(plistlib.dumps({'Label': OLD_LABEL, 'ai-dotfiles': 'daily-log day'}))
        for apply in (False, True):
            with self.assertRaisesRegex(ValueError, f'{OLD_LABEL}.*two day passes.*launchd.py --uninstall'):
                self.install(apply)
        self.assertFalse(self.plist.exists())
        self.assertEqual(self.install(uninstall=True), 0)  # removing ours is never in the way
        self.assertEqual(self.calls, [])

    def test_without_claude_scheduling_is_refused(self):
        self.claude = None
        for apply in (False, True):
            with self.assertRaisesRegex(ValueError, 'claude not on PATH'):
                self.install(apply)
        self.assertFalse(self.library().exists())
        self.assertEqual(self.calls, [])

    def test_off_macos_nothing_is_scheduled_or_removed(self):
        with patch.object(schedule.sys, 'platform', 'linux'):
            for apply, uninstall in ((False, False), (True, False), (True, True)):
                self.assertEqual(self.install(apply, uninstall), 0)
                self.assertEqual(self.output, 'schedule: not macOS; nothing scheduled\n')
        self.assertFalse(self.library().exists())

    # --- uninstall -------------------------------------------------------------------------

    def test_uninstall_removes_the_file_keeps_the_log_and_needs_no_claude(self):
        self.install(apply=True)
        old = self.plist.read_bytes()
        (self.logs / 'day.log').write_text('yesterday\n')
        self.claude = None
        self.assertEqual(self.install(uninstall=True), 1)
        self.assertEqual(self.output, f'Would remove: {self.plist}\n')
        self.assertTrue(self.plist.exists())
        self.assertEqual(self.install(apply=True, uninstall=True), 1)
        self.assertFalse(self.plist.exists())
        (backup,) = self.backups()
        self.assertEqual((backup / 'Library/LaunchAgents' / self.plist.name).read_bytes(), old)
        self.assertEqual((self.logs / 'day.log').read_text(), 'yesterday\n')
        self.assertEqual(self.install(apply=True, uninstall=True), 0)

    def test_uninstall_leaves_a_plist_without_its_marker_alone(self):
        self.plist.parent.mkdir(parents=True)
        self.plist.write_bytes(FOREIGN['our label, no marker'])
        with self.assertRaisesRegex(ValueError, 'refusing'):
            self.install(apply=True, uninstall=True)
        self.assertEqual(self.plist.read_bytes(), FOREIGN['our label, no marker'])

    # --- launchctl -------------------------------------------------------------------------

    def test_installing_into_the_real_home_boots_out_then_bootstraps_once(self):
        self.real_home()
        domain = f'gui/{os.getuid()}'
        self.assertEqual(self.install(apply=True), 1)
        self.assertEqual(self.calls, [['launchctl', 'bootout', f'{domain}/{LABEL}'],
                                      ['launchctl', 'bootstrap', domain, str(self.plist)]])
        self.assertEqual(self.plist_there, [True, True])  # written before it is loaded
        self.assertEqual(self.install(apply=True), 0)
        self.assertEqual(len(self.calls), 2)

    def test_uninstalling_from_the_real_home_boots_the_job_out_before_the_file_goes(self):
        self.install(apply=True)
        self.real_home()
        self.assertEqual(self.install(apply=True, uninstall=True), 1)
        self.assertEqual(self.calls, [['launchctl', 'bootout', f'gui/{os.getuid()}/{LABEL}']])
        self.assertEqual(self.plist_there, [True])

    def test_a_preview_never_runs_launchctl(self):
        self.real_home()
        self.assertEqual(self.install(), 1)
        self.assertEqual(self.calls, [])

    def test_a_job_that_was_not_loaded_is_no_error_but_a_failed_bootstrap_is(self):
        self.real_home()
        self.statuses = {'bootout': 3}
        self.assertEqual(self.install(apply=True), 1)
        self.claude = '/elsewhere/claude'
        self.statuses = {'bootstrap': 5}
        with self.assertRaisesRegex(ValueError, r'launchctl bootstrap failed \(exit 5\).* is written'):
            self.install(apply=True)

    # --- check -----------------------------------------------------------------------------

    def test_check_reports_not_scheduled_then_written_then_loaded(self):
        status, out, _ = self.run_main('--check')
        self.assertEqual(status, 1)
        self.assertIn(f'not scheduled: {self.plist} missing (run: daily-log schedule)', out)
        self.install(apply=True)
        status, out, _ = self.run_main('--check')  # a temp home: launchd is not asked
        self.assertEqual(status, 0)
        self.assertIn(f'{LABEL} written', out)
        self.real_home()
        status, out, _ = self.run_main('--check')
        self.assertEqual((status, self.calls[-1]), (0, ['launchctl', 'print', f'gui/{os.getuid()}/{LABEL}']))
        self.assertIn(f'{LABEL} loaded', out)
        self.statuses = {'print': 113}
        status, out, _ = self.run_main('--check')
        self.assertEqual(status, 1)
        self.assertIn(f'{LABEL} not loaded (run: daily-log schedule)', out)

    def test_check_names_the_old_agent_when_it_is_still_there(self):
        self.old_plist.parent.mkdir(parents=True)
        self.old_plist.write_bytes(b'')
        status, out, _ = self.run_main('--check')
        self.assertEqual(status, 1)
        self.assertIn(OLD_LABEL, out)

    # --- the command line ------------------------------------------------------------------

    def test_main_ends_with_the_count_and_writes_only_without_dry_run(self):
        for args, count, written in ((['--dry-run'], 1, False), ([], 1, True), (['--dry-run'], 0, True),
                                     (['--uninstall', '--dry-run'], 1, True), (['--uninstall'], 1, False)):
            with self.subTest(args, written=written):
                status, out, err = self.run_main(*args)
                self.assertEqual((status, err, out.splitlines()[-1]), (0, '', f'schedule: {count} changes'))
                self.assertEqual(self.plist.exists(), written)
        self.assertEqual(self.calls, [])

    def test_main_reports_a_refusal_on_stderr(self):
        self.claude = None
        status, out, err = self.run_main()
        self.assertEqual((status, out), (1, ''))
        self.assertRegex(err, r'^schedule: claude not on PATH')

    def test_the_source_names_no_machine_path_and_imports_only_the_standard_library(self):
        import ast
        import sys
        source = (SCRIPTS / 'schedule.py').read_text()
        self.assertNotRegex(source, r'/Users/[A-Za-z]|/opt/homebrew|/usr/local/Cellar')
        tree = ast.parse(source)
        names = {alias.name.split('.')[0] for node in ast.walk(tree) if isinstance(node, ast.Import)
                 for alias in node.names}
        names |= {node.module.split('.')[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertLessEqual(names, set(sys.stdlib_module_names) | {'__future__'})
