import json
from pathlib import Path
import socket
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

from kefir import macos, browser, config
from kefir.macos_trial import owned_route

IP = '2606:4700:4700::1111'

class DualStackRoutes(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.state=dict(routes={},phase='running',lease=time.monotonic()+45)
        self.routes={};self.calls=[]
        self.manager=macos.Routes(self.root,self.state)
        def command(args):
            self.calls.append(args)
            ip,gateway=args[-2:]
            if 'add' in args:
                self.assertIn(ip,json.loads((self.root/'state.json').read_text())['routes'])
                self.routes[ip]=dict(destination=ip,gateway=gateway,interface='en0',flags='<HOST,STATIC,GATEWAY>')
            else: del self.routes[ip]
        for target,kwargs in [('current_route',dict(side_effect=lambda ip:self.routes.get(ip,{'interface':'utun10'}))),('command',dict(side_effect=command))]:
            p=patch.object(macos,target,**kwargs);p.start();self.addCleanup(p.stop)

    def apply(self, ips, gateway6='fe80::1%en0'):
        self.manager.reconcile(set(ips),'192.168.1.1','en0','utun10',gateway6)

    def test_mixed_families_install_and_cleanup_with_correct_commands(self):
        self.apply(['1.1.1.1',IP]);self.manager.clear()
        self.assertEqual(self.state['routes'],{})
        for call in self.calls:
            self.assertEqual('-inet6' in call, ':' in call[-2])

    def test_ipv6_gateway_change_replaces_only_ipv6(self):
        self.apply(['1.1.1.1',IP]);self.apply(['1.1.1.1',IP],'fe80::2%en0')
        self.assertEqual(len(self.calls),4)
        self.assertEqual(self.routes[IP]['gateway'],'fe80::2%en0')

    def test_missing_gateway_refuses_before_mutating(self):
        with self.assertRaises(ValueError):self.apply([IP],None)
        self.assertEqual(self.calls,[])

    def test_equivalent_ipv6_foreign_static_route_is_not_adopted(self):
        self.routes[IP]=dict(destination='2606:4700:4700:0:0:0:0:1111',interface='utun10',flags='<HOST,STATIC>')
        with self.assertRaises(ValueError):self.apply([IP])
        self.assertEqual(self.calls,[])

    def test_ipv6_crash_journal_cleans_owned_route(self):
        self.apply([IP])
        self.state['lease']=time.monotonic()-1;macos.save(self.root,self.state)
        with patch.object(macos,'RUNTIME',self.root),patch.object(macos,'runtime'):
            macos.watchdog()
        self.assertEqual(self.routes,{})

    def test_changed_ipv6_owner_is_preserved(self):
        self.apply([IP]);self.routes[IP]['interface']='en1'
        with self.assertRaises(RuntimeError):self.manager.clear()
        self.assertIn(IP,self.state['routes'])

class DualStackDiscovery(unittest.TestCase):
    def test_gateway_linklocal_scope_is_explicit(self):
        with patch.object(macos,'route',return_value={'gateway':'fe80::1','interface':'en0'}):
            self.assertEqual(macos.physical_ipv6_gateway('en0'),'fe80::1%en0')

    def test_wrong_interface_or_gateway_scope_refused(self):
        for data in ({'gateway':'fe80::1%en1','interface':'en0'}, {'gateway':'fe80::1','interface':'utun10'}, {'gateway':'::ffff:192.168.1.1','interface':'en0'}):
            with patch.object(macos,'route',return_value=data),self.assertRaises(ValueError):macos.physical_ipv6_gateway('en0')

    def test_public_v6_requires_explicit_opt_in(self):
        data=dict(schema=1,mode='device',backend='mac-routes',interface='utun10',physical_interface='en0',routing='listed-direct',on_disconnect='direct',subdomains=False,autostart=False,sites=[IP])
        with self.assertRaises(ValueError):config.validate(data)
        macos.validate_policy(config.validate(dict(data,dual_stack=True)))
        for value in ('fd42::1','fe80::1','::ffff:8.8.8.8','2606:4700::/64'):
            with self.assertRaises(ValueError):config.validate(dict(data,dual_stack=True,sites=[value]))

    def test_dns_dual_family_answers_retained(self):
        response=MagicMock(returncode=0,stdout=json.dumps({'test.example':['1.1.1.1',IP]}))
        with patch.object(macos.subprocess,'run',return_value=response):
            self.assertEqual(macos.resolve_sites(['test.example'],True)['test.example'],['1.1.1.1',IP])
            with self.assertRaises(ValueError):macos.resolve_sites(['test.example'])

    def test_ipv6_socket_bound_before_connection(self):
        sock=MagicMock()
        with patch.object(socket,'if_nametoindex',return_value=7),patch.object(socket,'getaddrinfo',return_value=[(socket.AF_INET6,1,6,'',(IP,443,0,0))]),patch.object(socket,'socket',return_value=sock) as create:
            browser.connect_bound('test.example',443,'utun10',7,True)
            create.assert_called_once_with(socket.AF_INET6,socket.SOCK_STREAM)
            self.assertLess(sock.method_calls.index(unittest.mock.call.setsockopt(socket.IPPROTO_IPV6,125,7)),sock.method_calls.index(unittest.mock.call.connect((IP,443))))

    def test_ipv6_binding_failure_has_no_unbound_fallback(self):
        sock=MagicMock();sock.setsockopt.side_effect=OSError('gone')
        with patch.object(socket,'if_nametoindex',return_value=7),patch.object(socket,'getaddrinfo',return_value=[(socket.AF_INET6,1,6,'',(IP,443,0,0))]),patch.object(socket,'socket',return_value=sock):
            with self.assertRaises(OSError):browser.connect_bound('test.example',443,'utun10',7,True)
            sock.connect.assert_not_called();sock.close.assert_called_once()
