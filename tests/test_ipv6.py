import subprocess
import unittest
from unittest.mock import patch
from kefir.ipv6 import classify, coverage, probe


class IPv6Tests(unittest.TestCase):
    def test_ipv4_mapped_curl_success_is_not_ipv6_evidence(self):
        result = classify('8.8.8.8\n::ffff:8.8.4.4\n::ffff:10.0.0.2\n')
        self.assertFalse(result['ipv6_connectivity_verified'])

    def test_native_public_ipv6_requires_all_three_addresses(self):
        self.assertTrue(classify('2606:4700::1111\n2606:4700::1001\n2001:4860::8888\n')['ipv6_connectivity_verified'])
        for local in ('fe80::1', '::1', '::ffff:8.8.8.8'):
            self.assertFalse(classify(f'2606:4700::1111\n2606:4700::1001\n{local}\n')['ipv6_connectivity_verified'])

    def test_ula_tunnel_source_is_real_ipv6_not_ipv4_mapping(self):
        self.assertTrue(classify('2606:4700::1111\n2606:4700::1001\nfd42:78::3\n')['ipv6_connectivity_verified'])

    def test_invalid_endpoint_body_rejected(self):
        for output in ('error\n::1\n::1', '8.8.8.8', '8.8.8.8\n::1\n::1\nextra'):
            with self.assertRaises(ValueError): classify(output)

    def test_failed_endpoint_is_inconclusive_not_no_ipv6(self):
        with patch('kefir.ipv6.subprocess.run', side_effect=subprocess.TimeoutExpired('curl',10)):
            result = probe('utun10')
            self.assertEqual(result['result'], 'inconclusive')
            self.assertFalse(result['ipv6_connectivity_verified'])

    def test_mapped_result_does_not_claim_vpn_ipv6_path(self):
        response = subprocess.CompletedProcess([], 0, '8.8.8.8\n::ffff:8.8.4.4\n::ffff:10.0.0.2\n')
        with patch('kefir.ipv6.subprocess.run', return_value=response) as run:
            self.assertEqual(probe('utun10')['path'], 'unknown')
            run.assert_called_once()

    def test_native_route_outside_vpn_is_identified(self):
        responses = [subprocess.CompletedProcess([],0,'2606:4700::1111\n2606:4700::1001\n2001:4860::8888\n'),
                     subprocess.CompletedProcess([],0,'interface: en0\n')]
        with patch('kefir.ipv6.subprocess.run', side_effect=responses):
            result = probe('utun10')
            self.assertTrue(result['ipv6_connectivity_verified'])
            self.assertEqual(result['path'], 'outside_selected_vpn_interface')

    def test_capabilities_do_not_imply_ipv6_rules(self):
        self.assertEqual(coverage('mac-routes')['ipv6'], 'unmanaged')
        self.assertEqual(coverage('mac-browser')['ipv6'], 'unsupported in proxy')
