import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from kefir import config, macos


class MacCompanionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state = dict(routes={}, phase='running', lease=time.monotonic()+45)
        self.routes = {}
        self.gateway = '192.168.1.1'
        self.manager = macos.Routes(self.root, self.state)
        self.calls = []
        self.read = patch.object(macos, 'current_route', side_effect=lambda ip: self.routes.get(ip, {'interface':'utun10'}))
        self.exec = patch.object(macos, 'command', side_effect=self.command)
        self.read.start(); self.exec.start()
        self.addCleanup(self.read.stop); self.addCleanup(self.exec.stop)

    def command(self, args):
        self.calls.append(args)
        ip, gateway = args[-2:]
        if 'add' in args:
            # Verify durable ownership intent precedes the mutation.
            saved = json.loads((self.root/'state.json').read_text())
            self.assertIn(ip, saved['routes'])
            self.routes[ip] = dict(destination=ip, gateway=gateway, interface='en0', flags='<UP,HOST,STATIC,GATEWAY>')
        else:
            del self.routes[ip]
        return ''

    def apply(self, addresses, gateway=None):
        self.manager.reconcile(set(addresses), gateway or self.gateway, 'en0', 'utun10')

    def test_list_edit_removes_only_deleted_destination(self):
        self.apply(['1.1.1.1', '8.8.8.8'])
        self.apply(['8.8.8.8'])
        self.assertEqual(set(self.routes), {'8.8.8.8'})
        self.assertEqual(len(self.calls), 3)

    def test_gateway_change_removes_old_before_installing_new(self):
        self.apply(['1.1.1.1'])
        self.apply(['1.1.1.1'], '192.168.2.1')
        self.assertEqual([x[2] for x in self.calls], ['add','delete','add'])
        self.assertEqual(self.routes['1.1.1.1']['gateway'], '192.168.2.1')

    def test_sleep_or_reconnect_deleted_route_is_recreated(self):
        self.apply(['1.1.1.1'])
        self.routes.clear()
        self.apply(['1.1.1.1'])
        self.assertIn('1.1.1.1', self.routes)

    def test_disconnect_pause_clears_owned_routes(self):
        self.apply(['1.1.1.1'])
        self.apply([])
        self.assertEqual(self.routes, {})
        self.assertEqual(self.state['routes'], {})

    def test_repeated_refresh_does_not_rewrite_routes(self):
        self.apply(['1.1.1.1'])
        self.apply(['1.1.1.1'])
        self.assertEqual(len(self.calls), 1)

    def test_foreign_static_route_is_never_adopted(self):
        self.routes['1.1.1.1'] = dict(destination='1.1.1.1', interface='utun10', flags='<HOST,STATIC>')
        with self.assertRaises(ValueError):
            self.apply(['1.1.1.1'])
        self.assertEqual(self.state['routes'], {})
        self.assertEqual(self.calls, [])

    def test_changed_interface_prevents_cleanup(self):
        self.apply(['1.1.1.1'])
        self.routes['1.1.1.1']['interface'] = 'en1'
        with self.assertRaises(RuntimeError):
            self.manager.clear()
        self.assertIn('1.1.1.1', self.state['routes'])
        self.assertEqual(len(self.calls), 1)

    def test_journal_recovers_crash_after_add(self):
        self.apply(['1.1.1.1'])
        state = json.loads((self.root/'state.json').read_text())
        macos.Routes(self.root, state).clear()
        self.assertEqual(self.routes, {})

    def test_expired_lease_watchdog_cleans_and_stops(self):
        self.apply(['1.1.1.1'])
        self.state['lease'] = time.monotonic()-1
        macos.save(self.root, self.state)
        with patch.object(macos, 'RUNTIME', self.root), patch.object(macos, 'runtime'):
            macos.watchdog()
        self.assertEqual(self.routes, {})
        self.assertEqual(json.loads((self.root/'state.json').read_text())['phase'], 'stopped')

    def test_unsupported_policies_are_refused(self):
        base=dict(schema=1,mode='device',interface='',routing='listed-direct',on_disconnect='direct',subdomains=False,autostart=False,sites=[])
        path=self.root/'config.json'
        for change in ({'routing':'listed-vpn'}, {'on_disconnect':'block'}, {'subdomains':True}, {'autostart':True}, {'sites':['10.0.0.1']}, {'sites':['1.1.1.0/24']}, {'sites':['2001:4860:4860::8888']}):
            with self.subTest(change=change):
                config.write(path, base|change)
                with self.assertRaises(ValueError):
                    macos.policy(path)

    def test_dns_private_answers_are_rejected(self):
        result=type('Result',(),dict(returncode=0,stdout='{"example.com":["127.0.0.1"]}'))()
        with patch.object(macos.subprocess, 'run', return_value=result):
            with self.assertRaises(ValueError):
                macos.resolve_sites(['example.com'])

    def test_cleanup_continues_past_a_conflicting_route(self):
        self.apply(['1.1.1.1', '8.8.8.8'])
        self.routes['1.1.1.1']['interface'] = 'en1'
        with self.assertRaises(RuntimeError):
            self.manager.clear()
        self.assertEqual(set(self.routes), {'1.1.1.1'})
        self.assertEqual(set(self.state['routes']), {'1.1.1.1'})

    def test_watchdog_records_incomplete_recovery(self):
        self.apply(['1.1.1.1'])
        self.routes['1.1.1.1']['interface'] = 'en1'
        self.state['lease'] = time.monotonic()-1
        macos.save(self.root, self.state)
        with patch.object(macos, 'RUNTIME', self.root), patch.object(macos, 'runtime'):
            with self.assertRaises(RuntimeError):
                macos.watchdog()
        state = json.loads((self.root/'state.json').read_text())
        self.assertEqual(state['phase'], 'recovery_failed')
        self.assertEqual(state['recovery_actor'], 'watchdog')
        self.assertIn('1.1.1.1', state['routes'])

class DNSRefreshTests(unittest.TestCase):
    def test_periodic_refresh_replaces_changed_answers(self):
        cache = macos.DNSCache()
        with patch.object(macos, 'resolve_sites', side_effect=[{'example.com':['1.1.1.1']}, {'example.com':['8.8.8.8']}]) as resolver:
            with patch.object(macos.time, 'monotonic', return_value=100):
                self.assertEqual(cache.update(['example.com']), {'example.com':['1.1.1.1']})
            with patch.object(macos.time, 'monotonic', return_value=159):
                self.assertEqual(cache.update(['example.com']), {'example.com':['1.1.1.1']})
            with patch.object(macos.time, 'monotonic', return_value=160):
                self.assertEqual(cache.update(['example.com']), {'example.com':['8.8.8.8']})
        self.assertEqual(resolver.call_count, 2)
        self.assertEqual(cache.generation, 2)

    def test_failed_refresh_invalidates_old_answers_and_retries(self):
        cache = macos.DNSCache()
        with patch.object(macos, 'resolve_sites', side_effect=[{'example.com':['1.1.1.1']}, ValueError('DNS failed'), {'example.com':['8.8.8.8']}]):
            with patch.object(macos.time, 'monotonic', return_value=100):
                cache.update(['example.com'])
            with patch.object(macos.time, 'monotonic', return_value=161):
                with self.assertRaises(ValueError):
                    cache.update(['example.com'])
                self.assertEqual(cache.mapping, {})
                self.assertIsNone(cache.sites)
                self.assertEqual(cache.update(['example.com']), {'example.com':['8.8.8.8']})

    def test_list_edit_refreshes_without_waiting_a_minute(self):
        cache = macos.DNSCache()
        with patch.object(macos, 'resolve_sites', side_effect=[{'a.example':['1.1.1.1']}, {}]), patch.object(macos.time, 'monotonic', return_value=100):
            cache.update(['a.example'])
            self.assertEqual(cache.update([]), {})
            self.assertEqual(cache.generation, 2)

    def test_shared_ip_retained_until_last_hostname_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = dict(routes={})
            routes = {}
            def get(ip):
                return routes.get(ip, {'interface':'utun10'})
            def cmd(args):
                ip = args[-2]
                if 'add' in args:
                    routes[ip] = dict(destination=ip, gateway=args[-1], interface='en0', flags='<HOST,STATIC,GATEWAY>')
                else:
                    del routes[ip]
            manager = macos.Routes(Path(tmp), state)
            with patch.object(macos, 'current_route', side_effect=get), patch.object(macos, 'command', side_effect=cmd) as command:
                for mapping in ({'a.example':['1.1.1.1'], 'b.example':['1.1.1.1']}, {'b.example':['1.1.1.1']}):
                    manager.reconcile({ip for values in mapping.values() for ip in values}, '192.168.1.1', 'en0', 'utun10')
                self.assertEqual(command.call_count, 1)
                manager.reconcile(set(), '192.168.1.1', 'en0', 'utun10')
                self.assertEqual(routes, {})
                self.assertEqual(command.call_count, 2)


if __name__ == '__main__':
    unittest.main()
