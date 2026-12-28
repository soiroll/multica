"""Offline tests against the supported upstream Git objects; no checkout is modified."""
import contextlib
import importlib.util
import io
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('telemetry_patch', ROOT / 'apply_multica_no_telemetry.py')
tool = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tool)

TARGETS = (
    'server/cmd/server/main.go', 'server/internal/analytics/client.go',
    'server/internal/analytics/client_test.go', 'server/internal/analytics/posthog.go',
    'server/internal/handler/config.go', 'server/internal/handler/config_test.go',
    'packages/core/analytics/index.ts', 'packages/core/analytics/index.test.ts',
    'packages/core/ai-traffic/index.ts', 'packages/core/ai-traffic/index.test.ts',
    'packages/core/platform/auth-initializer.tsx', 'packages/core/platform/auth-initializer.test.tsx',
    'packages/core/package.json', 'pnpm-workspace.yaml', 'pnpm-lock.yaml', '.env.example',
    'SELF_HOSTING.md',
)
GO_FILES = ('client.go', 'client_test.go', 'collector.go', 'config.go', 'event.go',
            'event_test.go', 'postgres_test.go', 'store.go', 'worker.go', 'worker_test.go')


def original(path):
    return subprocess.run(['git', 'show', f'{tool.SUPPORTED_REVISION}:{path}'], cwd=ROOT,
                          capture_output=True, text=True, check=True).stdout


class TelemetryPatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='multica-telemetry-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for name in TARGETS + tuple('server/internal/selfhosttelemetry/' + n for n in GO_FILES):
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(original(name), encoding='utf-8')

    def run_tool(self, *args, revision=None, status=''):
        def fake_git(cmd, **kwargs):
            if cmd[1:3] == ['rev-parse', '--show-toplevel']:
                return subprocess.CompletedProcess(cmd, 0, f'{self.root}\n{revision or tool.SUPPORTED_REVISION}\n', '')
            if cmd[1:3] == ['status', '--porcelain']:
                return subprocess.CompletedProcess(cmd, 0, status, '')
            raise AssertionError(f'Unexpected Git invocation: {cmd}')

        with patch.object(tool.subprocess, 'run', side_effect=fake_git), \
             patch.object(sys, 'argv', ['patch', '--repo', str(self.root), *args]), \
             contextlib.redirect_stdout(io.StringIO()):
            return tool.main()

    def test_preview_apply_and_repeat(self):
        main = self.root / 'server/cmd/server/main.go'
        old = main.read_bytes()
        self.assertEqual(self.run_tool(), 0)
        self.assertEqual(main.read_bytes(), old)
        self.assertEqual(self.run_tool('--apply'), 0)
        self.assertIn('analytics.NoopClient{}', main.read_text())
        self.assertNotIn('selfhosttelemetry', main.read_text())
        self.assertFalse((self.root / 'server/internal/analytics/posthog.go').exists())
        self.assertFalse((self.root / 'server/internal/selfhosttelemetry').exists())
        auth = (self.root / 'packages/core/platform/auth-initializer.tsx').read_text()
        self.assertIn('}, [qc]);', auth)
        self.assertIn('setPasskeySignInAvailable', auth)
        self.assertNotIn('initAnalytics', auth)
        traffic = (self.root / 'packages/core/ai-traffic/index.ts').read_text()
        self.assertNotIn('await fetchImpl(', traffic)
        self.assertIn('return null;', traffic)
        with self.assertRaises(SystemExit):
            self.run_tool('--apply')

    def test_reject_changed_target_before_writing(self):
        target = self.root / 'server/cmd/server/main.go'
        old = target.read_bytes()
        with self.assertRaisesRegex(SystemExit, 'Refusing to overwrite'):
            self.run_tool('--apply', status=' M server/cmd/server/main.go\n')
        self.assertEqual(target.read_bytes(), old)

    def test_reject_unexpected_test_and_unsupported_revision(self):
        test_file = self.root / 'server/internal/analytics/client_test.go'
        test_file.write_text(test_file.read_text() + '\n// changed\n')
        with self.assertRaisesRegex(SystemExit, 'changed test file'):
            self.run_tool()
        with self.assertRaisesRegex(SystemExit, 'Unsupported HEAD'):
            self.run_tool(revision='123456')

    def test_reject_unexpected_deletion_target(self):
        extra = self.root / 'server/internal/selfhosttelemetry/extra.go'
        extra.write_text('package selfhosttelemetry\n')
        with self.assertRaisesRegex(SystemExit, 'Unexpected first-party Go files'):
            self.run_tool('--apply')
        self.assertTrue(extra.exists())

    def test_unsafe_source_changes_fail_closed(self):
        main = original('server/cmd/server/main.go')
        modified = tool.patch_main(main)
        self.assertIn('analytics.NoopClient{}', modified)
        with self.assertRaises(ValueError):
            tool.patch_main(modified)
        self.assertIn('return NoopClient{}', tool.patch_client(original('server/internal/analytics/client.go')))
        self.assertIn('Analytics egress', tool.patch_hosting(original('SELF_HOSTING.md')))

    def test_full_upstream_snapshot_scan(self):
        with tempfile.TemporaryDirectory(prefix='multica-telemetry-snapshot-') as snapshot:
            with subprocess.Popen(['git', 'archive', tool.SUPPORTED_REVISION], cwd=ROOT,
                                  stdout=subprocess.PIPE) as proc:
                with tarfile.open(fileobj=proc.stdout, mode='r|') as archive:
                    archive.extractall(snapshot, filter='data')
                proc.stdout.close()
                self.assertEqual(proc.wait(), 0)
            self.root = Path(snapshot)
            self.assertEqual(self.run_tool(), 0)
            self.assertEqual(self.run_tool('--apply'), 0)
            lock = (self.root / 'pnpm-lock.yaml').read_text(encoding='utf-8')
            self.assertNotIn('posthog-js', lock)
            self.assertIn('pinyin-pro:', lock)


if __name__ == '__main__':
    unittest.main()
