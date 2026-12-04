"""Real packet assertions for two simultaneous encrypted outbound paths."""
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kefir import linux
from kefir.linux_multi import MultiEngine
from scenarios import RoutingTests, TMP, SERVER, LAN, command as lab_command


class MultiTests(unittest.TestCase):
    worker = RoutingTests.worker

    def setUp(self):
        self.engine = None
        for interface, address in (('wg0','fd99::2/128'), ('wg1','fd98::2/128')):
            linux.command(['ip','link','set',interface,'up'])
            linux.command(['ip','-6','addr','replace',address,'dev',interface,'nodad'])
        self.policy = dict(schema=1, mode='device', interface='', routing='listed-vpn', subdomains=True,
                           on_disconnect='block', autostart=False, sites=[],
                           tunnels={name: dict(interface=interface,dns=dns,probe='198.18.0.99',
                                               probe6='2001:db8:100::99',on_disconnect='block')
                                    for name,interface,dns in (('a','wg0','198.18.0.53'),('b','wg1','198.18.0.54'))},
                           routes={'198.18.0.10':'a','2001:db8:100::10':'a','198.18.0.20':'b','2001:db8:100::20':'b'})
        self.options = linux.Options(dns_direct='192.0.2.1')
        self.addCleanup(self.cleanup)

    def cleanup(self):
        if self.engine and self.engine.active:
            self.engine.stop()
        self.assertEqual(linux.command(['nft','list','table','inet','sentinel'],check=False).returncode,0)
        self.assertNotEqual(linux.command(['nft','list','table','inet','kefir'],check=False).returncode,0)
        for family in (4,6):
            rules = linux.ipjson(f'-{family}','rule','show')
            self.assertFalse(any(x.get('priority') in (linux.PRIORITY,linux.PRIORITY+1) for x in rules))
        for interface in ('wg0','wg1'):
            tool = 'awg' if os.environ.get('KEFIR_LAB_PROTOCOL')=='awg' else 'wg'
            self.assertEqual(linux.command([tool,'show',interface,'fwmark']).stdout.strip(),'off')

    def start(self):
        self.engine = MultiEngine(self.policy, TMP/self._testMethodName, self.options)
        self.engine.start()

    def counters(self):
        result = linux.command(['ip','netns','exec',SERVER,'nft','-j','list','table','inet','multi_observations'])
        return {x['counter']['name']:x['counter']['packets'] for x in json.loads(result.stdout)['nftables'] if 'counter' in x}

    def ping(self, address, expected, lan=False):
        family = '6' if ':' in address else '4'
        before = self.counters()
        args = ['ping','-'+family,'-n','-c','1','-W','1',address]
        result = linux.command((['ip','netns','exec',LAN]+args) if lan else args,check=False)
        after = self.counters()
        if expected=='blocked':
            self.assertNotEqual(result.returncode,0)
            self.assertEqual(before,after,'Blocked traffic escaped on another path')
        else:
            self.assertEqual(result.returncode,0,result.stderr+result.stdout)
            for name in ('a','b','direct'):
                self.assertEqual(after[name+family]-before[name+family],int(name==expected),(address,expected,before,after))

    def test_two_exits_and_direct_ipv4_ipv6(self):
        self.start()
        for prefix in ('198.18.0.','2001:db8:100::'):
            for last, via in (('10','a'),('20','b'),('30','direct')):
                self.ping(prefix+last,via)

    def test_gateway_nat_across_both_tunnels(self):
        self.policy['mode']='gateway'
        self.options.lan=('clan',)
        self.start()
        for prefix in ('198.18.0.','2001:db8:100::'):
            for last,via in (('10','a'),('20','b'),('30','direct')):
                self.ping(prefix+last,via,lan=True)

    def test_independent_failure_and_reconnect(self):
        self.start()
        linux.command(['ip','link','set','wg1','down'])
        self.engine.reconcile()
        for prefix in ('198.18.0.','2001:db8:100::'):
            self.ping(prefix+'10','a')
            self.ping(prefix+'20','blocked')
            self.ping(prefix+'30','direct')
        linux.command(['ip','link','set','wg1','up'])
        linux.command(['ip','-6','addr','replace','fd98::2/128','dev','wg1','nodad'])
        self.engine.reconcile()
        self.ping('198.18.0.20','b')
        self.ping('2001:db8:100::20','b')

    def test_direct_fallback_only_for_failed_tunnel(self):
        self.policy['tunnels']['b']['on_disconnect']='direct'
        self.start()
        linux.command(['ip','link','set','wg1','down'])
        self.engine.reconcile()
        self.ping('198.18.0.10','a')
        self.ping('198.18.0.20','direct')
        self.ping('2001:db8:100::20','direct')

    def test_bad_probe_does_not_disable_healthy_exit(self):
        self.policy['tunnels']['b']['probe']='198.18.0.250'
        self.start()
        self.ping('198.18.0.10','a')
        self.ping('198.18.0.20','blocked')
        self.ping('2001:db8:100::20','b')

    def test_dns_classification_and_shared_ip_conflict(self):
        self.policy['routes']={'selected.test':'a','direct.test':'b','conflict.test':'b'}
        self.start()
        for domain, expected, via in (('selected.test','198.18.0.10','a'),('direct.test','198.18.0.20','b')):
            result=lab_command(['dig','@203.0.113.53',domain,'+short','+time=2','+tries=1'])
            self.assertIn(expected,result.stdout)
            self.ping(expected,via)
        lab_command(['dig','@203.0.113.53','conflict.test','+short','+time=2','+tries=1'])
        self.ping('198.18.0.10','blocked')
        self.ping('198.18.0.20','b')

    def test_missing_ipv6_probe_only_blocks_its_tunnel(self):
        self.policy['tunnels']['b'].pop('probe6')
        self.start()
        self.ping('2001:db8:100::10','a')
        self.ping('2001:db8:100::20','blocked')

    def test_partial_apply_rolls_back_all_tunnels(self):
        real=linux.command
        def fail(args,**kwargs):
            if args[:3]==['nft','-f','-']:
                raise RuntimeError('Injected commit failure')
            return real(args,**kwargs)
        with patch.object(linux,'command',side_effect=fail):
            with self.assertRaisesRegex(RuntimeError,'Injected'):
                self.start()

    def test_crash_recovery_restores_both_marks_and_routes(self):
        worker,directory=self.worker()
        self.ping('198.18.0.10','a')
        self.ping('198.18.0.20','b')
        worker.kill()
        worker.wait(timeout=5)
        linux.command(['ip','link','set','wg1','down'])
        self.ping('198.18.0.20','blocked')
        linux.recover(directory)
        self.ping('198.18.0.10','direct')
        self.ping('198.18.0.20','direct')


if __name__=='__main__':
    unittest.main(defaultTest='MultiTests',verbosity=2)
