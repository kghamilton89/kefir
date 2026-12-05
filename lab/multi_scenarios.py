"""Real packet assertions for two simultaneous encrypted outbound paths."""
import json
import os
from pathlib import Path
import sys
import unittest
import time
import signal
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kefir import linux
from kefir.config import validate as config_validate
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

    def test_live_move_and_remove_domain_without_another_dns_query(self):
        from kefir.linux_live import reload_policy
        self.policy['routes']={'selected.test':'a'}
        self.start()
        for record in ('A','AAAA'):
            lab_command(['dig','@203.0.113.53','selected.test',record,'+short','+time=2','+tries=1'])
        self.ping('198.18.0.10','a')
        self.ping('2001:db8:100::10','a')
        self.policy['routes']={'selected.test':'b'}
        self.engine=reload_policy(self.engine,self.policy)
        self.ping('198.18.0.10','b')
        self.ping('2001:db8:100::10','b')
        self.policy['routes']={}
        self.engine=reload_policy(self.engine,self.policy)
        self.ping('198.18.0.10','direct')
        self.ping('2001:db8:100::10','direct')

    def test_live_reload_failure_retains_previous_destination(self):
        from kefir.linux_live import reload_policy
        self.start()
        updated=dict(self.policy,routes={'198.18.0.10':'b'})
        real=linux.command
        def fail(args,**kwargs):
            if args[:3]==['nft','-f','-']:
                raise RuntimeError('Injected atomic commit failure')
            return real(args,**kwargs)
        with patch.object(linux,'command',side_effect=fail):
            with self.assertRaisesRegex(RuntimeError,'Injected'):
                reload_policy(self.engine,updated)
        self.ping('198.18.0.10','a')

    def test_resolver_failure_after_commit_restores_cached_old_policy(self):
        from kefir import linux_live
        self.policy['routes']={'selected.test':'a'}
        self.start()
        lab_command(['dig','@203.0.113.53','selected.test','+short','+time=2','+tries=1'])
        self.ping('198.18.0.10','a')
        updated=dict(self.policy,routes={})
        real=linux_live.start_dns
        calls=[]
        def fail_candidate(engine):
            calls.append(engine)
            if len(calls)==1:raise RuntimeError('Injected resolver startup failure')
            return real(engine)
        with patch.object(linux_live,'start_dns',side_effect=fail_candidate):
            with self.assertRaisesRegex(RuntimeError,'Injected'):
                linux_live.reload_policy(self.engine,updated)
        self.ping('198.18.0.10','a')
        self.assertEqual(json.loads((self.engine.directory/'journal.json').read_text())['policy'],self.engine.policy)

    def test_restart_adopts_firewall_and_cached_domains(self):
        from kefir.linux_live import resume,topology
        self.policy['routes']={'selected.test':'a','direct.test':'b'}
        worker,directory=self.worker()
        for domain in ('selected.test','direct.test'):
            lab_command(['dig','@203.0.113.53',domain,'+short','+time=2','+tries=1'])
        self.ping('198.18.0.10','a')
        worker.kill()
        worker.wait(timeout=5)
        # A fail-closed route must stay protected throughout adoption.
        before_token=json.loads((directory/'journal.json').read_text())['token']
        self.engine=resume(directory,topology(config_validate(self.policy)))
        self.addCleanup(lambda: self.engine.stop() if self.engine and self.engine.active else None)
        self.assertEqual(self.engine.token,before_token)
        self.ping('198.18.0.10','a')
        self.ping('198.18.0.20','b')

    @unittest.skipUnless(Path('/run/systemd/system').exists(),'Requires the isolated systemd lab')
    def test_systemd_install_live_edits_crash_restart_and_uninstall(self):
        from kefir import linux_service as service, config, linux_live
        path=TMP/'systemd-policy.json'
        self.policy['routes']={'selected.test':'a','direct.test':'b'}
        config.write(path,self.policy)
        self.options.interval=1
        dropin=Path('/run/systemd/system/kefir.service.d')
        dropin.mkdir(parents=True)
        (dropin/'lab.conf').write_text('[Service]\nNetworkNamespacePath=/run/netns/'+os.environ['KEFIR_LAB_CLIENT']+'\n')
        installed=False
        def wait(predicate,timeout=40):
            deadline=time.monotonic()+timeout
            while time.monotonic()<deadline:
                if predicate():return
                time.sleep(.2)
            logs=linux.command(['systemctl','status',service.LABEL],check=False)
            self.fail('Service state timeout: '+logs.stdout+logs.stderr)
        try:
            service.install(path,self.options)
            installed=True
            self.assertEqual(linux.command(['systemctl','is-enabled','--quiet',service.LABEL],check=False).returncode,0)
            service.control(path,'start')
            wait(lambda: service.status(path)['state']=='running')
            for domain in ('selected.test','direct.test'):
                lab_command(['dig','@203.0.113.53',domain,'+short','+time=2','+tries=1'])
            self.ping('198.18.0.10','a')
            self.ping('198.18.0.20','b')
            self.policy['routes']['selected.test']='b'
            config.write(path,self.policy)
            wait(lambda: service.status(path).get('saved_policy_matches_runtime'))
            self.ping('198.18.0.10','b')
            previous=json.loads((service.RUNTIME/'journal.json').read_text())
            os.kill(previous['pid'],signal.SIGKILL)
            linux.command(['ip','link','set','wg1','down'])
            self.ping('198.18.0.10','blocked')
            wait(lambda: service.status(path)['state']=='running' and
                 json.loads((service.RUNTIME/'journal.json').read_text())['pid']!=previous['pid'])
            current=json.loads((service.RUNTIME/'journal.json').read_text())
            self.assertEqual(current['token'],previous['token'])
            self.ping('198.18.0.10','blocked')
            linux.command(['ip','link','set','wg1','up'])
            linux.command(['ip','-6','addr','replace','fd98::2/128','dev','wg1','nodad'])
            wait(lambda: linux.command(['ping','-c','1','-W','1','198.18.0.10'],check=False).returncode==0)
            self.ping('198.18.0.10','b')
            # Malformed policy retains the last valid rules instead of failing open.
            path.write_text('{')
            wait(lambda: json.loads((service.ROOT/'status.json').read_text()).get('message'))
            self.ping('198.18.0.10','b')
            config.write(path,self.policy)
            service.control(path,'stop')
            self.ping('198.18.0.10','direct')
            service.uninstall(path)
            installed=False
            self.assertEqual(config.read(path)['routes'],self.policy['routes'])
        finally:
            if installed:
                service.uninstall(path)
            (dropin/'lab.conf').unlink(missing_ok=True)
            dropin.rmdir()
            service.systemctl('daemon-reload')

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
