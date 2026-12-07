"""The plugin's packaging: the `daily-log` command in bin/, the manifests, and a writer another repo can copy.

Run: python3 -m unittest discover -s tests -p 'test_packaging.py' -v
"""
import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from support import ROOT, SCRIPTS

BIN = ROOT / 'bin/daily-log'


def manifest(path):
    return json.loads((ROOT / path).read_text(encoding='utf-8'))


class CommandTest(unittest.TestCase):
    def test_the_command_is_executable(self):
        self.assertTrue(os.access(BIN, os.X_OK), BIN)

    def test_the_command_runs_the_writer_through_a_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            link = Path(tmp, 'bin/daily-log')
            link.parent.mkdir()
            link.symlink_to(BIN)
            root = Path(tmp, 'journal')
            done = subprocess.run([str(link), 'path', '--root', str(root), '--date', '2026-10-01'],
                                  capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), str(root / '2026/Oct/week-1'))


class PackagingTest(unittest.TestCase):
    def test_the_manifests_agree_on_the_plugin(self):
        claude, agy = manifest('.claude-plugin/plugin.json'), manifest('.antigravity-plugin/plugin.json')
        self.assertEqual(claude['name'], 'daily-log')
        for key in ('name', 'version', 'description', 'author'):
            self.assertEqual(agy[key], claude[key], key)

    def test_the_marketplace_lists_the_plugin_without_a_version(self):
        (entry,) = manifest('.claude-plugin/marketplace.json')['plugins']
        self.assertEqual((entry['name'], entry['source']), ('daily-log', './'))
        self.assertNotIn('version', entry)

    def test_the_writer_imports_only_the_standard_library(self):
        tree = ast.parse((SCRIPTS / 'daily_log.py').read_text(encoding='utf-8'))
        names = {alias.name.split('.')[0] for node in ast.walk(tree) if isinstance(node, ast.Import)
                 for alias in node.names}
        names |= {node.module.split('.')[0] for node in ast.walk(tree)
                  if isinstance(node, ast.ImportFrom) and node.module}
        self.assertLessEqual(names, set(sys.stdlib_module_names) | {'__future__'})
