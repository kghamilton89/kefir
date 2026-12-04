import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from kefir import macos_smoke


class RecoveryEvidenceTests(unittest.TestCase):
    def check(self, state):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory/'state.json').write_text(json.dumps(state))
            with patch.object(macos_smoke, 'RUNTIME', directory):
                macos_smoke.wait_recovery(123)

    def test_completed_watchdog_recovery_is_accepted(self):
        self.check(dict(pid=123, phase='stopped', routes={}, recovery_actor='watchdog'))

    def test_normal_shutdown_cannot_count_as_crash_recovery(self):
        with self.assertRaises(RuntimeError):
            self.check(dict(pid=123, phase='stopped', routes={}))

    def test_leftover_routes_cannot_count_as_recovery(self):
        with self.assertRaises(RuntimeError):
            self.check(dict(pid=123, phase='stopped', routes={'1.1.1.1':{}}, recovery_actor='watchdog'))

    def test_another_run_cannot_supply_evidence(self):
        with self.assertRaises(RuntimeError):
            self.check(dict(pid=456, phase='stopped', routes={}, recovery_actor='watchdog'))

    def test_cleanup_failure_is_reported(self):
        with self.assertRaisesRegex(RuntimeError, 'ownership changed'):
            self.check(dict(pid=123, phase='recovery_failed', message='ownership changed'))

    def test_timeout_does_not_claim_success(self):
        with patch.object(macos_smoke.time, 'monotonic', side_effect=[0, 66]):
            with self.assertRaisesRegex(RuntimeError, 'timed out'):
                macos_smoke.wait_recovery(123)

class HostnameEvidenceTests(unittest.TestCase):
    def test_each_record_and_unpinned_hostname_are_checked(self):
        state = dict(mapping={macos_smoke.DESTINATION:['1.1.1.1','8.8.8.8']}, routes={'1.1.1.1':{},'8.8.8.8':{}})
        with patch.object(macos_smoke, 'source_ip', side_effect=['9.9.9.9','9.9.9.9','9.9.9.9','4.2.2.2']) as source, patch('builtins.print'):
            self.assertEqual(macos_smoke.check_hostname(state, '4.2.2.2', '4.2.2.1'), ('1.1.1.1','9.9.9.9'))
        self.assertEqual(source.call_args_list[2].args, (macos_smoke.DESTINATION,))

    def test_one_record_still_using_vpn_fails(self):
        state = dict(mapping={macos_smoke.DESTINATION:['1.1.1.1','8.8.8.8']}, routes={'1.1.1.1':{},'8.8.8.8':{}})
        with patch.object(macos_smoke, 'source_ip', side_effect=['9.9.9.9','4.2.2.2']):
            with self.assertRaises(RuntimeError):
                macos_smoke.check_hostname(state, '4.2.2.2', '4.2.2.1')

    def test_missing_record_route_fails_before_https(self):
        state = dict(mapping={macos_smoke.DESTINATION:['1.1.1.1']}, routes={})
        with patch.object(macos_smoke, 'source_ip') as source:
            with self.assertRaises(RuntimeError):
                macos_smoke.check_hostname(state, '4.2.2.2', '4.2.2.1')
        source.assert_not_called()

    def test_unpinned_hostname_using_vpn_fails(self):
        state = dict(mapping={macos_smoke.DESTINATION:['1.1.1.1']}, routes={'1.1.1.1':{}})
        with patch.object(macos_smoke, 'source_ip', side_effect=['9.9.9.9', '4.2.2.2']):
            with self.assertRaisesRegex(RuntimeError, 'ordinary system-resolved'):
                macos_smoke.check_hostname(state, '4.2.2.2', '4.2.2.1')
