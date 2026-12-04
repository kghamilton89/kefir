import json
import errno
import os
from pathlib import Path
import tempfile
import unittest
import subprocess
from unittest.mock import patch

from kefir import device_service as service, macos

IDENTITY = dict(id='00000000-0000-0000-0000-000000000001', provider='org.example.vpn', name='test')
POLICY = dict(schema=1, mode='device', backend='mac-routes', routing='listed-direct',
              interface='utun1', physical_interface='en0', on_disconnect='direct',
              subdomains=False, autostart=False, sites=['example.com'], vpn_service=IDENTITY)


class DeviceServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.path = self.folder/'policy.json'
        self.path.write_text(json.dumps(POLICY))
        self.path.chmod(0o600)

    def read(self):
        return service.read_policy(self.path, os.getuid(), IDENTITY)

    def test_live_site_updates_with_fixed_identity(self):
        self.assertEqual(self.read()['sites'], ['example.com'])
        self.path.write_text(json.dumps(dict(POLICY, sites=['other.example'])))
        self.assertEqual(self.read()['sites'], ['other.example'])

    def test_identity_and_backend_changes_rejected(self):
        for change in (dict(vpn_service=dict(IDENTITY, provider='other')), dict(backend=None)):
            self.path.write_text(json.dumps(dict(POLICY, **change)))
            with self.assertRaises(ValueError):
                self.read()

    def test_symlink_rejected(self):
        target = self.folder/'other.json'
        self.path.rename(target)
        self.path.symlink_to(target)
        with self.assertRaises(OSError):
            self.read()

    def test_fifo_rejected_without_blocking(self):
        self.path.unlink()
        os.mkfifo(self.path)
        with self.assertRaises(ValueError):
            self.read()

    def test_owner_and_write_permissions(self):
        with self.assertRaises(ValueError):
            service.read_policy(self.path, os.getuid()+1, IDENTITY)
        self.path.chmod(0o666)
        with self.assertRaises(ValueError):
            self.read()

    def test_input_and_route_limits(self):
        for content in (' '*(service.LIMIT+1), json.dumps(dict(POLICY, sites=['10.0.0.1'])),
                        json.dumps(dict(POLICY, sites=[f'a{i}.example' for i in range(65)]))):
            self.path.write_text(content)
            with self.assertRaises(ValueError):
                self.read()

    def test_no_command_or_path_from_policy_reaches_launchd(self):
        spec = service.specification(Path('/protected/python'))
        self.assertEqual(spec['ProgramArguments'], ['/protected/python', '-I', '-S', str(service.ROOT/'entry.py'), 'serve'])
        self.assertTrue(spec['AbandonProcessGroup'])
        self.assertGreaterEqual(spec['ThrottleInterval'], 45)
        self.assertNotIn(str(self.path), repr(spec))

    def test_user_owned_runtime_rejected_before_execution(self):
        if os.getuid() == 0:
            self.skipTest('Requires unprivileged test user')
        with patch.object(service.subprocess, 'run') as run:
            with self.assertRaises(ValueError):
                service.runtime_check(self.path)
            run.assert_not_called()

    def test_root_owned_but_writable_path_is_rejected(self):
        with patch.object(Path, 'lstat') as info:
            info.return_value.st_uid = 0
            info.return_value.st_mode = 0o100666
            with self.assertRaises(ValueError):
                service.protected('/fake/python')

    def test_public_status_omits_destinations(self):
        state = dict(phase='running', routes={'1.1.1.1':{}}, mapping={'private.example':['1.1.1.1']},
                     lease=123, pid=42, config_path=str(self.path), message='secret hostname', policy_hash='hash')
        public = self.folder/'public.json'
        with patch.object(macos, 'PUBLIC_STATUS', public):
            macos.save(self.folder, state)
        report = json.loads(public.read_text())
        self.assertEqual(report['routes'], ['pending'])
        self.assertNotIn('private.example', public.read_text())
        self.assertNotIn('1.1.1.1', public.read_text())
        self.assertNotIn('secret hostname', public.read_text())
        self.assertEqual(public.stat().st_mode & 0o777, 0o644)

    def test_entry_allows_only_fixed_actions(self):
        self.assertIn('sys.argv[1:] == ["serve"]', service.ENTRY)
        self.assertIn('sys.argv[1:] == ["watchdog"]', service.ENTRY)
        self.assertNotIn('run_module', service.ENTRY)

    def test_uninstall_preserves_helper_when_cleanup_fails(self):
        with patch.object(service, 'require_admin'), patch.object(service, 'control', side_effect=RuntimeError('pending')), \
             patch.object(service.shutil, 'rmtree') as remove:
            with self.assertRaises(RuntimeError):
                service.uninstall(self.path)
            remove.assert_not_called()

    def test_stop_does_not_claim_success_on_pending_routes(self):
        import plistlib
        plist = self.folder/'service.plist'
        plist.write_bytes(plistlib.dumps(service.specification(Path('/protected/python'))))
        (self.folder/'status.json').write_text(json.dumps(dict(phase='recovering', routes=['pending'])))
        with patch.object(service, 'ROOT', self.folder), patch.object(service, 'PLIST', plist), \
             patch.object(service, 'matches', return_value=True), patch.object(service, 'protected'), \
             patch.object(service, 'specification', return_value=plistlib.loads(plist.read_bytes())), \
             patch.object(service, 'registration', return_value=dict(python='/protected/python')), \
             patch.object(service, 'launch', return_value=subprocess.CompletedProcess([], 0)), \
             patch.object(service.subprocess, 'run'), patch.object(service.time, 'monotonic', side_effect=[0, 66]):
            with self.assertRaisesRegex(RuntimeError, 'cleanup is not verified'):
                service.control(self.path, 'stop')

    def test_wait_unloaded_waits_for_launchd_removal(self):
        results = [subprocess.CompletedProcess([], code) for code in (0, 0, 113)]
        with patch.object(service, 'launch', side_effect=results) as launch, \
             patch.object(service.time, 'sleep') as sleep:
            service.wait_unloaded()
        self.assertEqual(launch.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    def test_wait_unloaded_refuses_persistent_registration(self):
        with patch.object(service, 'launch', return_value=subprocess.CompletedProcess([], 0)), \
             patch.object(service.time, 'monotonic', side_effect=[0, 66]):
            with self.assertRaisesRegex(RuntimeError, 'launchd still lists'):
                service.wait_unloaded()

    def test_stopped_journal_does_not_skip_launchd_and_lock_checks(self):
        import plistlib
        plist = self.folder/'service.plist'
        spec = service.specification(Path('/protected/python'))
        plist.write_bytes(plistlib.dumps(spec))
        (self.folder/'status.json').write_text(json.dumps(dict(phase='stopped', routes=[])))
        events = []
        with patch.object(service, 'ROOT', self.folder), patch.object(service, 'PLIST', plist), \
             patch.object(service, 'matches', return_value=True), patch.object(service, 'protected'), \
             patch.object(service, 'specification', return_value=spec), \
             patch.object(service, 'registration', return_value=dict(python='/protected/python')), \
             patch.object(service, 'launch', return_value=subprocess.CompletedProcess([], 0)), \
             patch.object(service.subprocess, 'run'), \
             patch.object(service, 'wait_unloaded', side_effect=lambda: events.append('unloaded')), \
             patch.object(service, 'recover_after_stop', side_effect=lambda **k: events.append('recovered')):
            service.control(self.path, 'stop')
        self.assertEqual(events, ['unloaded', 'recovered'])

    def test_old_protected_runtime_is_rejected(self):
        result = subprocess.CompletedProcess([], 0, json.dumps(dict(version=[3,9], paths=[], prefix='/protected')))
        with patch.object(service, 'protected', return_value=Path('/protected/python')), \
             patch.object(service.subprocess, 'run', return_value=result) as run:
            with self.assertRaisesRegex(ValueError, '3.11'):
                service.runtime_check(Path('/protected/python'))
            self.assertEqual(run.call_args.args[0][1:3], ['-I', '-S'])

    def test_expired_trial_never_applies_routes(self):
        record = dict(config=str(self.path), uid=os.getuid(), vpn_service=IDENTITY, expires_at=1)
        with patch.object(service, 'require_admin'), patch.object(service, 'registration', return_value=record), \
             patch.object(macos, 'RUNTIME', self.folder/'absent'), patch.object(macos, 'PUBLIC_STATUS'), \
             patch.object(macos, 'WATCHDOG_COMMAND'), patch.object(service.signal, 'signal'), \
             patch.object(macos, 'run') as run:
            service.serve()
            run.assert_not_called()

    def test_running_trial_checks_wall_clock_after_wake(self):
        record = dict(config=str(self.path), uid=os.getuid(), vpn_service=IDENTITY, expires_at=100)
        def running(*args, **kwargs):
            with patch.object(service.time, 'time', return_value=101):
                with self.assertRaisesRegex(ValueError, 'expired'):
                    kwargs['policy_loader']()
        with patch.object(service, 'require_admin'), patch.object(service, 'registration', return_value=record), \
             patch.object(macos, 'RUNTIME', self.folder/'absent'), patch.object(macos, 'PUBLIC_STATUS'), \
             patch.object(macos, 'WATCHDOG_COMMAND'), patch.object(service.signal, 'signal'), \
             patch.object(service.time, 'time', return_value=50), patch.object(macos, 'run', side_effect=running) as run:
            service.serve()
            run.assert_called_once()

    def test_uninstall_waits_for_watchdog_lock_release(self):
        busy = BlockingIOError(errno.EAGAIN, 'busy')
        with patch.object(macos, 'recover', side_effect=[busy, busy, None]) as recover, \
             patch.object(service.time, 'sleep') as sleep:
            service.recover_after_stop()
            self.assertEqual(recover.call_count, 3)
            self.assertEqual(sleep.call_count, 2)

    def test_busy_lock_timeout_preserves_installation(self):
        (self.folder/'state.json').write_text('{}')
        busy = BlockingIOError(errno.EAGAIN, 'busy')
        with patch.object(service, 'require_admin'), patch.object(service, 'control'), \
             patch.object(macos, 'RUNTIME', self.folder), patch.object(macos, 'recover', side_effect=busy), \
             patch.object(service.time, 'monotonic', side_effect=[0, 66]), \
             patch.object(service.shutil, 'rmtree') as remove, patch.object(Path, 'unlink') as unlink:
            with self.assertRaisesRegex(RuntimeError, 'still holds the recovery lock'):
                service.uninstall(self.path)
            remove.assert_not_called()
            unlink.assert_not_called()

    def test_never_started_upgrade_checks_lock_without_missing_journal(self):
        fd = os.open(self.path, os.O_RDONLY)
        with patch.object(macos, 'RUNTIME', self.folder/'no-state'), \
             patch.object(macos, 'runtime'), patch.object(macos, 'lock_owner', return_value=fd), \
             patch.object(macos, 'recover') as recover:
            service.recover_after_stop(allow_missing=True)
            recover.assert_not_called()
        with self.assertRaises(OSError):
            os.fstat(fd)

    def test_recovery_errors_are_not_retried_as_lock_contention(self):
        with patch.object(macos, 'recover', side_effect=PermissionError('denied')), \
             patch.object(service.time, 'sleep') as sleep:
            with self.assertRaises(PermissionError):
                service.recover_after_stop()
            sleep.assert_not_called()


if __name__ == '__main__':
    unittest.main()
