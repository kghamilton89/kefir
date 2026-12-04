import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from kefir import lifecycle_smoke as test


def record():
    return dict(uid=501, config='/tmp/policy.json', vpn_service={'id':'test'},
                target='1.1.1.1', control='8.8.8.8', vpn_exit='9.9.9.9',
                expires_at=time.time()+3600, phase='testing', events=[])


class LifecycleTests(unittest.TestCase):
    def test_checkpoint_saved_atomically_with_private_permissions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(test, 'ROOT', root), patch.object(test, 'CHECKPOINT', root/'checkpoint.json'):
                test.save(record())
                self.assertEqual((root/'checkpoint.json').stat().st_mode & 0o777, 0o600)
                self.assertFalse((root/'checkpoint.tmp').exists())
                self.assertEqual(json.loads((root/'checkpoint.json').read_text())['phase'], 'testing')

    def test_registration_mismatch_refused(self):
        r = record()
        with patch.object(test.service, 'registration', return_value=dict(r, uid=502)):
            with self.assertRaises(ValueError): test.check_registration(r)

    def test_expired_run_cannot_pass(self):
        with self.assertRaisesRegex(ValueError, 'expired'):
            test.evidence(dict(record(), expires_at=0))

    def test_reboot_requires_actual_new_boot(self):
        r = dict(record(), phase='awaiting-reboot', reboot_from='boot1')
        with patch.object(test, 'boot_id', return_value='boot1'), patch.object(test, 'recover') as recover:
            with self.assertRaises(ValueError): test.resume(r)
            recover.assert_not_called()
            self.assertEqual(r['events'], [])

    def test_resume_observes_without_starting_and_cleans_up(self):
        r = dict(record(), phase='awaiting-reboot', reboot_from='boot1')
        with patch.object(test, 'boot_id', return_value='boot2'), patch.object(test, 'recover', return_value={'pid':123}), patch.object(test, 'save'), patch.object(test, 'cleanup') as cleanup, patch.object(test.service, 'control') as control:
            test.resume(r)
            control.assert_not_called()
            cleanup.assert_called_once_with(r)
            self.assertEqual(r['events'][0]['status'], 'passed')

    def test_failed_resume_retains_failure_and_cleans_up(self):
        r = dict(record(), phase='awaiting-reboot', reboot_from='boot1')
        with patch.object(test, 'boot_id', return_value='boot2'), patch.object(test, 'recover', side_effect=RuntimeError('no route')), patch.object(test, 'save'), patch.object(test, 'cleanup') as cleanup:
            with self.assertRaises(RuntimeError): test.resume(r)
            self.assertEqual(r['events'][0]['status'], 'failed')
            cleanup.assert_called_once_with(r)

    def test_unchanged_network_cannot_pass(self):
        r = record()
        evidence = dict(physical='en0', gateway='192.168.1.1', direct_exit='2.2.2.2')
        with patch.object(test, 'check_registration'), patch.object(test, 'evidence', return_value=evidence), patch.object(test, 'recover', return_value=evidence), patch.object(test, 'prompt'), patch.object(test, 'save'), patch.object(test, 'cleanup') as cleanup:
            with self.assertRaisesRegex(ValueError, 'inconclusive'): test.step(r, 'network')
            self.assertEqual(r['events'][0]['status'], 'failed')
            cleanup.assert_called_once()

    def test_sleep_is_explicitly_user_reported(self):
        r = record()
        with patch.object(test, 'check_registration'), patch.object(test, 'evidence', return_value={}), patch.object(test, 'recover', return_value={}), patch.object(test, 'prompt'), patch.object(test, 'save'), patch.object(test.service, 'control') as control:
            test.step(r, 'sleep')
            self.assertEqual(r['events'][0]['action_evidence'], 'user-reported')
            control.assert_not_called()

    def test_reconnect_cannot_pass_without_disruption(self):
        r = record()
        with patch.object(test, 'check_registration'), patch.object(test, 'evidence', return_value={}), patch.object(test, 'PinnedVPN'), patch.object(test, 'prompt'), patch.object(test, 'save'), patch.object(test, 'cleanup'), patch.object(test, 'recover') as recover:
            with self.assertRaisesRegex(ValueError, 'still owns'): test.step(r, 'reconnect')
            recover.assert_not_called()
            self.assertEqual(r['events'][0]['status'], 'failed')

    def test_traffic_requires_correct_routes_and_distinct_exits(self):
        r = record()
        with patch.object(test, 'check_registration'), patch.object(test, 'PinnedVPN') as pinned, patch.object(test, 'journal', return_value={'phase':'running','routes':{'1.1.1.1':{}},'pid':42}), patch.object(test, 'route', side_effect=[{'interface':'en0'}, {'interface':'utun10'}]), patch.object(test, 'source_ip', side_effect=['9.9.9.9','9.9.9.9']):
            pinned.return_value.return_value = {'direct':('en0',1),'vpn':('utun10',2)}
            with self.assertRaisesRegex(ValueError, 'HTTPS exits'): test.evidence(r)

    def test_traffic_pass_records_both_exits(self):
        r = record()
        with patch.object(test, 'check_registration'), patch.object(test, 'PinnedVPN') as pinned, patch.object(test, 'journal', return_value={'phase':'running','routes':{'1.1.1.1':{}},'pid':42}), patch.object(test, 'route', side_effect=[{'interface':'en0','gateway':'192.168.1.1'}, {'interface':'utun10'}]), patch.object(test, 'source_ip', side_effect=['2.2.2.2','9.9.9.9']):
            pinned.return_value.return_value = {'direct':('en0',1),'vpn':('utun10',2)}
            self.assertEqual(test.evidence(r)['direct_exit'],'2.2.2.2')

    def test_prompt_eof_is_failure(self):
        with patch.object(test.select, 'select', return_value=([test.sys.stdin],[],[])), patch.object(test.sys, 'stdin') as stdin:
            stdin.readline.return_value=''
            with self.assertRaises(RuntimeError): test.prompt('Test')


class PreflightTests(unittest.TestCase):
    def test_transient_timeout_is_retained_before_success(self):
        r = record()
        with patch.object(test, 'evidence', side_effect=[RuntimeError('curl timeout'), {'pid':42}]), patch.object(test, 'save'), patch.object(test.time, 'sleep'), patch.object(test.service, 'control') as control:
            self.assertEqual(test.preflight(r), {'pid':42})
            self.assertEqual(r['preflights'][0]['status'], 'passed')
            self.assertEqual(len(r['preflights'][0]['attempts']), 1)
            self.assertEqual(r['events'], [])
            control.assert_not_called()

    def test_persistent_probe_failure_is_bounded_and_not_event_pass(self):
        r = record()
        with patch.object(test, 'evidence', side_effect=RuntimeError('timeout')) as probe, patch.object(test, 'save'), patch.object(test.time, 'sleep'):
            with self.assertRaisesRegex(RuntimeError, '3 attempts'):
                test.preflight(r)
            self.assertEqual(probe.call_count, 3)
            self.assertEqual(r['preflights'][0]['status'], 'failed')
            self.assertEqual(r['events'], [])

    def test_wrong_route_is_not_retried_as_transient_timeout(self):
        r = record()
        with patch.object(test, 'evidence', side_effect=ValueError('wrong route')) as probe, patch.object(test, 'save'), patch.object(test.time, 'sleep') as sleep:
            with self.assertRaisesRegex(ValueError, 'wrong route'):
                test.preflight(r)
            probe.assert_called_once()
            sleep.assert_not_called()
            self.assertEqual(r['preflights'][0]['status'], 'failed')
