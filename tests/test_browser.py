import json
from pathlib import Path
import socket
import struct
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch, MagicMock

from kefir import browser, config


def policy(**updates):
    return dict(schema=1, mode='device', interface='', routing='listed-direct', on_disconnect='block',
                subdomains=True, autostart=False, sites=['example.com']) | updates


class BrowserPolicyTests(unittest.TestCase):
    def test_parent_and_arbitrarily_deep_subdomain_match(self):
        for host in ['example.com','a.example.com','a.b.c.example.com','EXAMPLE.COM.']:
            with self.subTest(host=host):
                self.assertEqual(browser.decision(host, policy()), 'direct')

    def test_suffix_lookalikes_do_not_match(self):
        for host in ['notexample.com','example.com.attacker.test','aexample.com']:
            with self.subTest(host=host):
                self.assertEqual(browser.decision(host, policy()), 'vpn')

    def test_exact_mode_excludes_subdomains(self):
        self.assertEqual(browser.decision('a.example.com', policy(subdomains=False)), 'vpn')

    def test_inverse_policy(self):
        self.assertEqual(browser.decision('a.example.com', policy(routing='listed-vpn')), 'vpn')
        self.assertEqual(browser.decision('unlisted.test', policy(routing='listed-vpn')), 'direct')

    def test_idna(self):
        self.assertEqual(browser.decision('www.bücher.de', policy(sites=['xn--bcher-kva.de'])), 'direct')

    def test_cidr_only_matches_literal_not_resolved_hostname(self):
        self.assertEqual(browser.decision('1.1.1.1', policy(sites=['1.1.1.0/24'])), 'direct')
        self.assertEqual(browser.decision('one.one.one.one', policy(sites=['1.1.1.0/24'])), 'vpn')

    def test_shared_address_does_not_merge_hostname_policy(self):
        # Matching never consults resolved addresses: co-hosted names stay distinct.
        with patch.object(socket, 'getaddrinfo', side_effect=AssertionError('No DNS in policy matching')):
            self.assertEqual(browser.decision('a.example.com', policy()), 'direct')
            self.assertEqual(browser.decision('other.test', policy()), 'vpn')

    def test_policy_requires_no_protected_direct_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'config.json'
            config.write(path,policy(on_disconnect='direct'))
            with self.assertRaises(ValueError):
                browser.read_policy(path)


class BoundSocketTests(unittest.TestCase):
    def test_ipv6_only_name_does_not_trigger_unbound_or_ipv6_fallback(self):
        with patch.object(socket, 'if_nametoindex', return_value=7), patch.object(socket, 'getaddrinfo', side_effect=socket.gaierror('No IPv4 address')) as dns, patch.object(socket, 'socket') as create:
            with self.assertRaises(socket.gaierror):
                browser.connect_bound('ipv6-only.example',443,'utun10',7)
            dns.assert_called_once_with('ipv6-only.example',443,socket.AF_INET,socket.SOCK_STREAM)
            create.assert_not_called()


    def test_interface_is_bound_before_connect(self):
        sock=MagicMock()
        with patch.object(socket, 'if_nametoindex', return_value=7), patch.object(socket, 'getaddrinfo', return_value=[(2,1,6,'',('1.1.1.1',443))]), patch.object(socket, 'socket', return_value=sock):
            self.assertIs(browser.connect_bound('example.com',443,'utun10',7),sock)
        self.assertLess(sock.method_calls.index(unittest.mock.call.setsockopt(socket.IPPROTO_IP,25,7)),sock.method_calls.index(unittest.mock.call.connect(('1.1.1.1',443))))

    def test_changed_interface_refuses_before_dns(self):
        with patch.object(socket, 'if_nametoindex', return_value=8), patch.object(socket,'getaddrinfo') as dns:
            with self.assertRaises(OSError):
                browser.connect_bound('example.com',443,'utun10',7)
            dns.assert_not_called()

    def test_private_or_mixed_dns_answers_refused(self):
        for values in [('127.0.0.1',),('1.1.1.1','192.168.1.1')]:
            with self.subTest(values=values), patch.object(socket,'if_nametoindex',return_value=7), patch.object(socket,'getaddrinfo',return_value=[(2,1,6,'',(ip,443)) for ip in values]), patch.object(socket,'socket') as create:
                with self.assertRaises(ValueError):
                    browser.connect_bound('example.com',443,'utun10',7)
                create.assert_not_called()

    def test_binding_failure_never_uses_unbound_connection(self):
        sock=MagicMock()
        sock.setsockopt.side_effect=OSError('interface gone')
        with patch.object(socket,'if_nametoindex',return_value=7), patch.object(socket,'getaddrinfo',return_value=[(2,1,6,'',('1.1.1.1',443))]), patch.object(socket,'socket',return_value=sock):
            with self.assertRaises(OSError):
                browser.connect_bound('example.com',443,'utun10',7)
        sock.connect.assert_not_called()
        sock.close.assert_called_once()


class ProxyProtocolTests(unittest.TestCase):
    def exchange(self, host='a.example.com', port=443, operation=1):
        client, accepted=socket.socketpair()
        client.settimeout(3)
        upstream, origin=socket.socketpair()
        origin.settimeout(3)
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path=Path(tmp.name)/'config.json'
        config.write(path,policy())
        server=SimpleNamespace(path=path,interfaces={'direct':('en0',7),'vpn':('utun10',9)})
        def handler():
            try:
                browser.Handler(accepted,('127.0.0.1',123),server)
            finally:
                accepted.close()
        with patch.object(browser,'connect_bound',return_value=upstream) as connect:
            worker=threading.Thread(target=handler,daemon=True)
            worker.start()
            try:
                client.sendall(b'\x05\x01\x00')
                self.assertEqual(browser.recv_exact(client,2),b'\x05\x00')
                encoded=host.encode('ascii')
                client.sendall(bytes([5,operation,0,3,len(encoded)])+encoded+struct.pack('!H',port))
                reply=browser.recv_exact(client,10)
                if reply[1]==0:
                    # Opaque binary payload survives unmodified in both directions.
                    client.sendall(b'\x16\x03\x01opaque\x00tls')
                    self.assertEqual(browser.recv_exact(origin,13),b'\x16\x03\x01opaque\x00tls')
                    origin.sendall(b'response')
                    self.assertEqual(browser.recv_exact(client,8),b'response')
                return reply,connect.call_args
            finally:
                client.close();origin.close()
                worker.join(timeout=3)
                upstream.close()
                self.assertFalse(worker.is_alive())

    def test_subdomain_uses_direct_socket_and_preserves_bytes(self):
        reply, call=self.exchange()
        self.assertEqual(reply[1],0)
        self.assertEqual(call.args,('a.example.com',443,'en0',7))

    def test_unlisted_name_uses_vpn_socket(self):
        reply,call=self.exchange('other.test')
        self.assertEqual(reply[1],0)
        self.assertEqual(call.args,('other.test',443,'utun10',9))

    def test_ssh_port_is_rejected(self):
        reply,call=self.exchange(port=22)
        self.assertNotEqual(reply[1],0)
        self.assertIsNone(call)

    def test_udp_association_is_rejected(self):
        reply,call=self.exchange(operation=3)
        self.assertNotEqual(reply[1],0)
        self.assertIsNone(call)


if __name__ == '__main__':
    unittest.main()
