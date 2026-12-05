import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from kefir import config, linux, linux_live, linux_service
from test_tunnels import policy


class LinuxServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder=Path(self.temp.name)
        self.path=self.folder/'policy.json'
        config.write(self.path,policy())

    def test_policy_owner_size_and_symlink_checks(self):
        linux_service.read_policy(self.path,os.getuid())
        with self.assertRaises(ValueError):
            linux_service.read_policy(self.path,os.getuid()+1)
        self.path.chmod(0o666)
        with self.assertRaises(ValueError):linux_service.read_policy(self.path,os.getuid())
        self.path.unlink();self.path.symlink_to(self.folder/'other')
        with self.assertRaises(OSError):linux_service.read_policy(self.path,os.getuid())

    def test_fifo_is_rejected_without_blocking(self):
        self.path.unlink();os.mkfifo(self.path)
        with self.assertRaises(ValueError):linux_service.read_policy(self.path,os.getuid())

    def test_destinations_editable_but_tunnel_identity_pinned(self):
        data=config.read(self.path)
        pinned=linux_live.topology(data)
        data['routes']={'other.test':'usa'}
        config.write(self.path,data)
        self.assertEqual(linux_service.read_policy(self.path,os.getuid(),pinned)['routes'],data['routes'])
        data['tunnels']['usa']['interface']='wg9'
        config.write(self.path,data)
        with self.assertRaisesRegex(ValueError,'setup changed'):
            linux_service.read_policy(self.path,os.getuid(),pinned)

    def test_nonfinite_poll_interval_rejected(self):
        for interval in (float('nan'),float('inf'),-1):
            with self.assertRaises(ValueError):linux.Options(interval=interval).validate()

    def test_unit_runs_only_protected_code_and_restarts_abnormal_exit(self):
        text=linux_service.unit_text()
        self.assertIn('ExecStart=/usr/bin/python3 -I -S /opt/kefir-service/entry.py serve',text)
        self.assertIn('Restart=on-failure',text)
        self.assertIn('KillMode=control-group',text)
        self.assertNotIn('ExecStartPre=',text) # No fail-open recovery before restart.
        self.assertNotIn(str(self.path),text)
        self.assertNotIn('/work',text)

    def test_explicit_stop_waits_for_manager_then_recovers(self):
        (self.folder/'journal.json').write_text('{}')
        events=[]
        with patch.object(linux_service,'admin'),patch.object(linux_service,'RUNTIME',self.folder), \
             patch.object(linux_service,'systemctl',side_effect=lambda *a:events.append('manager')), \
             patch.object(linux,'recover',side_effect=lambda *a:events.append('cleanup')), \
             patch.object(linux_service,'publish'):
            linux_service.stop()
        self.assertEqual(events,['manager','cleanup'])

    def test_failed_cleanup_prevents_uninstall(self):
        with patch.object(linux_service,'admin'),patch.object(linux_service,'matches',return_value=True), \
             patch.object(linux_service,'stop',side_effect=RuntimeError('busy')), \
             patch.object(linux_service.shutil,'rmtree') as remove,patch.object(linux_service,'systemctl') as ctl:
            with self.assertRaises(RuntimeError):linux_service.uninstall(self.path)
        remove.assert_not_called();ctl.assert_not_called()


class LivePolicyTests(unittest.TestCase):
    def engine(self):
        return linux_live.create(policy(),'/tmp/kefir-test',linux.Options(dns_direct='1.0.0.1'))

    def test_moved_domain_keeps_address_and_changes_aggregate(self):
        old=self.engine()
        domain='example.com'
        name=linux_live.domain_set(domain,4)
        saved=[{'set':{'name':name,'elem':['203.0.113.8']}}]
        data=policy();data['routes'][domain]='usa'
        new=linux_live.create(data,'/tmp/kefir-test',old.options)
        script=linux_live.replacement(new,saved)
        self.assertTrue(script.startswith('delete table inet kefir\ncreate table inet kefir'))
        self.assertIn(f'add element inet kefir {name} {{ 203.0.113.8 }}',script)
        self.assertIn('add element inet kefir t1dns4 { 203.0.113.8 }',script)
        self.assertNotIn('add element inet kefir t0dns4',script)

    def test_removed_domain_does_not_repopulate_previous_aggregate(self):
        data=policy();data['routes']={}
        engine=linux_live.create(data,'/tmp/kefir-test',linux.Options(dns_direct='1.0.0.1'))
        name=linux_live.domain_set('example.com',4)
        script=linux_live.replacement(engine,[{'set':{'name':name,'elem':['203.0.113.8']}}])
        self.assertNotIn('add element',script)

    def test_cached_addresses_cannot_inject_nft_statements(self):
        name=linux_live.domain_set('example.com',4)
        with self.assertRaises(ValueError):
            linux_live.replacement(self.engine(),[{'set':{'name':name,'elem':['1.1.1.1; delete table inet other']}}])

    def test_topology_change_rejected_before_mutation(self):
        engine=self.engine();data=policy();data['tunnels']['usa']['interface']='wg9'
        with patch.object(linux,'command') as command:
            with self.assertRaisesRegex(ValueError,'reinstallation'):
                linux_live.reload_policy(engine,data)
        command.assert_not_called()

    def test_recovery_refuses_another_topology_without_mutation(self):
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp)
            (folder/'journal.json').write_text(json.dumps(dict(live_schema=1,policy=policy())))
            from types import SimpleNamespace
            fd=os.open(folder/'journal.json',os.O_RDONLY)
            with patch.object(Path,'stat',return_value=SimpleNamespace(st_uid=0,st_mode=0o40700)), \
                 patch.object(linux,'namespace_lock',return_value=fd), \
                 patch.object(linux,'command') as command:
                with self.assertRaisesRegex(ValueError,'another service topology'):
                    linux_live.resume(folder,{'different':True})
                command.assert_not_called()
            with self.assertRaises(OSError):os.fstat(fd)
