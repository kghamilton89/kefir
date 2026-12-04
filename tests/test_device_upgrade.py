"""Exercise actual directory/plist replacement with networking and privilege mocked."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest.mock import patch

from kefir import device_service as service, device_upgrade as upgrade
from test_device_service import POLICY


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.root = self.base/'device'
        self.root.mkdir()
        self.plist = self.base/'device.plist'
        self.policy = self.base/'policy.json'
        self.policy.write_text(json.dumps(POLICY))
        self.policy.chmod(0o600)
        self.original_policy = self.policy.read_bytes()
        self.record = dict(schema=1, uid=os.getuid(), config=str(self.policy),
                           vpn_service=POLICY['vpn_service'], python='/old/python', helper_revision='old')
        (self.root/'registration.json').write_text(json.dumps(self.record))
        (self.root/'old-code').write_text('previous helper')
        self.patches = [patch.object(service, 'ROOT', self.root), patch.object(service, 'PLIST', self.plist),
                        patch.object(service, 'require_admin'), patch.object(service, 'protected'),
                        patch.object(service, 'runtime_check'),
                        patch.object(upgrade, 'locked', side_effect=nullcontext),
                        patch.dict(os.environ, SUDO_UID=str(os.getuid()))]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)
        self.plist.write_bytes(plistlib.dumps(service.specification('/old/python')))
        self.original_plist = self.plist.read_bytes()
        self.loaded = patch.object(upgrade, 'loaded', return_value=True).start()
        self.stop = patch.object(upgrade, 'quiesce').start()
        self.start = patch.object(service, 'control').start()
        self.ready = patch.object(upgrade, 'ready').start()
        self.stage = patch.object(upgrade, 'prepare', side_effect=self.prepare).start()
        self.addCleanup(patch.stopall)

    def prepare(self, folder, record, archive):
        new = folder/'next'
        new.mkdir()
        record = dict(record, python=str(self.root/'runtime/bin/python3'))
        service.write_snapshot(new, record)
        return new, record

    def run_upgrade(self):
        return upgrade.upgrade(self.policy, self.base/'archive')

    def assert_previous(self):
        self.assertEqual((self.root/'old-code').read_text(), 'previous helper')
        self.assertEqual(self.plist.read_bytes(), self.original_plist)
        self.assertEqual(self.policy.read_bytes(), self.original_policy)
        self.assertFalse(upgrade.transaction().exists())

    def test_running_upgrade_preserves_identity_and_policy(self):
        self.run_upgrade()
        new = service.registration()
        self.assertEqual(new['helper_revision'], service.revision())
        self.assertEqual(new['uid'], self.record['uid'])
        self.assertEqual(new['vpn_service'], self.record['vpn_service'])
        self.assertEqual(new['config'], self.record['config'])
        self.assertEqual(self.policy.read_bytes(), self.original_policy)
        self.assertFalse((self.root/'old-code').exists())
        self.start.assert_called_once_with(self.policy, 'start', maintenance=True)
        self.ready.assert_called_once_with(self.policy)
        self.assertFalse(upgrade.transaction().exists())

    def test_stopped_upgrade_does_not_start_service(self):
        self.loaded.return_value = False
        self.run_upgrade()
        self.start.assert_not_called()
        self.ready.assert_not_called()

    def test_preparation_failure_never_stops_live_helper(self):
        self.stage.side_effect = ValueError('bad runtime archive')
        with self.assertRaisesRegex(RuntimeError, 'previous helper was retained'):
            self.run_upgrade()
        self.stop.assert_not_called()
        self.start.assert_not_called()
        self.assert_previous()

    def test_readiness_failure_rolls_back_and_restarts_old_helper(self):
        self.ready.side_effect = [RuntimeError('no heartbeat'), None]
        with self.assertRaisesRegex(RuntimeError, 'previous helper was retained'):
            self.run_upgrade()
        self.assertEqual(self.start.call_count, 2)
        self.assert_previous()

    def test_cleanup_failure_keeps_backup_until_retry(self):
        self.ready.side_effect = RuntimeError('no heartbeat')
        self.stop.side_effect = [None, RuntimeError('watchdog busy')]
        with self.assertRaisesRegex(RuntimeError, 'recovery is incomplete'):
            self.run_upgrade()
        self.assertTrue((upgrade.transaction()/'previous/old-code').exists())
        with self.assertRaisesRegex(ValueError, 'needs recovery'):
            upgrade.ensure_idle()
        self.stop.side_effect = None
        self.ready.side_effect = None
        upgrade.upgrade(self.policy)  # Recovery needs no runtime archive.
        self.assert_previous()

    def test_policy_identity_changed_during_preparation_is_rejected(self):
        def change(*args):
            result = self.prepare(*args)
            policy = dict(POLICY, vpn_service=dict(POLICY['vpn_service'], provider='changed'))
            self.policy.write_text(json.dumps(policy))
            return result
        self.stage.side_effect = change
        with self.assertRaisesRegex(RuntimeError, 'previous helper was retained'):
            self.run_upgrade()
        self.stop.assert_not_called()
        self.assertEqual(json.loads(self.policy.read_text())['vpn_service']['provider'], 'changed')
        self.assertTrue((self.root/'old-code').exists())

    def test_current_revision_is_noop(self):
        record = dict(self.record, helper_revision=service.revision())
        (self.root/'registration.json').write_text(json.dumps(record))
        self.run_upgrade()
        self.stage.assert_not_called()
        self.stop.assert_not_called()

    def test_foreign_user_and_config_refused(self):
        with patch.dict(os.environ, SUDO_UID=str(os.getuid()+1)):
            with self.assertRaisesRegex(ValueError, 'registered user'):
                self.run_upgrade()
        with self.assertRaisesRegex(ValueError, 'registered user'):
            upgrade.upgrade(self.base/'other-policy')
        self.stop.assert_not_called()

    def test_bounded_trial_deadline_preserved(self):
        deadline = 9999999999
        (self.root/'registration.json').write_text(json.dumps(dict(self.record, expires_at=deadline)))
        self.run_upgrade()
        self.assertEqual(service.registration()['expires_at'], deadline)

    def test_expired_trial_rejected(self):
        (self.root/'registration.json').write_text(json.dumps(dict(self.record, expires_at=123)))
        with self.assertRaisesRegex(ValueError, 'bounded smoke test'):
            self.run_upgrade()
        self.stage.assert_not_called()

    def interrupted(self, phase='switching', was_loaded=True):
        folder = upgrade.transaction()
        folder.mkdir()
        (folder/'previous.plist').write_bytes(self.original_plist)
        upgrade.save(folder, dict(schema=1, config=str(self.policy), uid=os.getuid(),
                                 was_loaded=was_loaded, phase=phase))
        return folder

    def test_interrupted_before_first_rename(self):
        self.interrupted()
        upgrade.upgrade(self.policy)
        self.assert_previous()

    def test_interrupted_between_directory_renames(self):
        folder = self.interrupted()
        self.root.rename(folder/'previous')
        upgrade.upgrade(self.policy)
        self.assert_previous()

    def test_interrupted_after_new_directory_before_plist(self):
        folder = self.interrupted(was_loaded=False)
        self.root.rename(folder/'previous')
        self.root.mkdir()
        (self.root/'partial-new').write_text('candidate')
        upgrade.upgrade(self.policy)
        self.start.assert_not_called()
        self.assert_previous()

    def test_interrupted_preparation_does_not_stop_service(self):
        self.interrupted(phase='preparing')
        upgrade.upgrade(self.policy)
        self.stop.assert_not_called()
        self.assert_previous()

    def test_committed_cleanup_does_not_roll_back(self):
        folder = self.interrupted(phase='committed')
        (folder/'previous').mkdir()
        upgrade.upgrade(self.policy)
        self.stop.assert_not_called()
        self.assertFalse(folder.exists())

    def test_relocated_runtime_failure_restores_old_helper(self):
        with patch.object(service, 'runtime_check', side_effect=ValueError('invalid relocated runtime')):
            with self.assertRaisesRegex(RuntimeError, 'previous helper was retained'):
                self.run_upgrade()
        self.assert_previous()

    def test_committed_cleanup_failure_can_be_retried(self):
        with patch.object(upgrade, 'discard', side_effect=OSError('cleanup interrupted')):
            with self.assertRaises(OSError):
                self.run_upgrade()
        folder = upgrade.transaction()
        self.assertEqual(json.loads((folder/'journal.json').read_text())['phase'], 'committed')
        calls = self.stop.call_count
        upgrade.upgrade(self.policy)
        self.assertEqual(self.stop.call_count, calls)
        self.assertEqual(service.registration()['helper_revision'], service.revision())
        self.assertFalse(folder.exists())

    def test_prepared_snapshot_imports_without_checkout(self):
        import subprocess
        import sys
        folder = self.base/'snapshot'
        folder.mkdir()
        service.write_snapshot(folder, self.record)
        result = subprocess.run([sys.executable, '-I', '-S', '-c',
            'import sys; sys.path.insert(0, sys.argv[1]); from kefir import device_service, macos; '
            'print(device_service.revision())', str(folder/'code')],
            capture_output=True, text=True, check=True)
        self.assertEqual(result.stdout.strip(), service.revision())

    def test_fingerprint_detects_changed_source_without_version_bump(self):
        original = service.revision()
        with patch.object(service, 'ENTRY', service.ENTRY+'\n# changed'):
            self.assertNotEqual(service.revision(), original)


class MaintenanceLockTests(unittest.TestCase):
    def test_mutation_and_upgrade_locks_exclude_each_other(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as temp, \
             patch.object(service, 'ROOT', Path(temp)/'device'), \
             patch.object(service, 'protected'), \
             patch.object(upgrade.os, 'fstat', return_value=SimpleNamespace(st_mode=0o100644, st_uid=0)):
            with upgrade.locked():
                with self.assertRaisesRegex(RuntimeError, 'upgrade is running'):
                    with upgrade.operation():
                        self.fail('Concurrent mutation allowed')
            with upgrade.operation():
                with self.assertRaisesRegex(RuntimeError, 'Another helper upgrade'):
                    with upgrade.locked():
                        self.fail('Concurrent upgrade allowed')

    def test_symlink_lock_refused(self):
        with tempfile.TemporaryDirectory() as temp, \
             patch.object(service, 'ROOT', Path(temp)/'device'), \
             patch.object(service, 'protected'):
            target = Path(temp)/'target'
            target.touch()
            (Path(temp)/'device-upgrade.lock').symlink_to(target)
            with self.assertRaises(OSError):
                with upgrade.locked():
                    self.fail('Symlink lock accepted')


if __name__ == '__main__':
    unittest.main()
