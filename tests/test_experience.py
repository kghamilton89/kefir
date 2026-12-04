import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from kefir import config, experience, session
from kefir.cli import main

ENV = dict(system='Darwin', apple_apps=[dict(name='AmneziaWG',version='3.1.4')],
           default_tunnel='utun10', physical_interface='en0', chrome_available=True,
           vpn_service=dict(id='11111111-2222-3333-4444-555555555555',provider='org.amnezia.awg',name='Test VPN'))


def browser_policy():
    return dict(schema=1,mode='device',backend='mac-browser',interface='utun10',physical_interface='en0',
                routing='listed-direct',on_disconnect='block',subdomains=True,autostart=False,sites=['example.com'])


class ExperienceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'config.json'
        # Unit tests must not depend on a real installed acceptance-test helper.
        for name, value in (('ROOT', Path(self.tmp.name)/'device'),
                            ('PLIST', Path(self.tmp.name)/'device.plist')):
            isolated = patch('kefir.device_service.'+name, value)
            isolated.start()
            self.addCleanup(isolated.stop)

    def cli(self,*args):
        out,err=io.StringIO(),io.StringIO()
        with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
            code=main(['--config',str(self.path),*args])
        return code,out.getvalue(),err.getvalue()

    def test_setup_detects_interfaces_without_typing_names(self):
        with patch('kefir.cli.inspect',return_value=ENV),patch('builtins.input',side_effect=['y','y','y','y']):
            self.assertEqual(self.cli('setup')[0],0)
        data=config.read(self.path)
        self.assertEqual(data['backend'],'mac-browser')
        self.assertEqual(data['interface'],'utun10')
        self.assertFalse(data['autostart'])

    def test_ambiguous_route_does_not_overwrite_existing_policy(self):
        config.write(self.path,browser_policy())
        before=self.path.read_bytes()
        with patch('kefir.cli.inspect',return_value=ENV|{'default_tunnel':None}),patch('builtins.input',return_value='y'):
            self.assertEqual(self.cli('setup')[0],1)
        self.assertEqual(self.path.read_bytes(),before)

    def test_setup_decline_writes_nothing(self):
        with patch('kefir.cli.inspect',return_value=ENV),patch('builtins.input',side_effect=['y','y','y','n']):
            self.assertEqual(self.cli('setup')[0],0)
        self.assertFalse(self.path.exists())

    def test_json_add_remove_list_share_selected_policy(self):
        config.write(self.path,browser_policy())
        code,out,_=self.cli('add','another.example','--json')
        self.assertEqual(code,0)
        self.assertEqual(json.loads(out)['backend'],'mac-browser')
        self.assertFalse(json.loads(out)['active_application_verified'])
        self.assertEqual(self.cli('remove','another.example','--json')[0],0)
        self.assertEqual(json.loads(self.cli('list','--json')[1])['sites'],['example.com'])

    def test_json_error_has_nonzero_exit_and_leaves_policy_unchanged(self):
        config.write(self.path,browser_policy())
        before=self.path.read_bytes()
        code,out,err=self.cli('add','https://invalid.example','--json')
        self.assertEqual(code,1)
        self.assertEqual(out,'')
        self.assertIn('error',json.loads(err))
        self.assertEqual(before,self.path.read_bytes())

    def test_ipv6_explanation_does_not_promise_a_supported_path(self):
        config.write(self.path,browser_policy())
        info=json.loads(self.cli('explain','2606:4700::1111','--json')[1])
        self.assertEqual(info['configured_path'],'unsupported')
        self.assertEqual(info['address_families']['ipv6'],'unsupported in proxy')
        data=browser_policy() | dict(backend='mac-routes',subdomains=False,on_disconnect='direct')
        config.write(self.path,data)
        info=json.loads(self.cli('explain','2606:4700::1111','--json')[1])
        self.assertEqual(info['configured_path'],'unmanaged')

    def test_explain_separates_policy_from_actual_path(self):
        config.write(self.path,browser_policy())
        info=json.loads(self.cli('explain','deep.a.example.com','--json')[1])
        self.assertEqual(info['configured_path'],'direct')
        self.assertEqual(info['matched_rules'],['example.com'])
        self.assertFalse(info['actual_path_verified'])
        self.assertEqual(info['runtime'],'not_running')

    def state(self,**changes):
        config.write(self.path,browser_policy())
        state=dict(pid=os.getpid(),config_path=str(self.path.resolve()),phase='running',lease=time.monotonic()+10,
                   policy_hash=session.fingerprint(browser_policy()))|changes
        session.write(session.runtime_path(self.path),state)

    def test_fresh_process_is_not_connectivity_proof(self):
        self.state()
        info=experience.status(self.path)
        self.assertEqual(info['state'],'running')
        self.assertTrue(info['saved_policy_matches_runtime'])
        self.assertFalse(info['connectivity_verified'])

    def test_expired_heartbeat_is_stale_even_when_pid_alive(self):
        self.state(lease=time.monotonic()-1)
        self.assertEqual(experience.status(self.path)['state'],'stale')

    def test_different_config_cannot_count_as_running(self):
        self.state(config_path='/some/other/config.json')
        self.assertEqual(experience.status(self.path)['state'],'other_configuration')

    def test_saved_change_can_be_pending(self):
        self.state(policy_hash='old')
        self.assertFalse(experience.status(self.path)['saved_policy_matches_runtime'])

    def test_unreadable_state_is_unknown_not_stopped(self):
        config.write(self.path,browser_policy())
        with patch.object(Path,'read_text',side_effect=[json.dumps(browser_policy()),PermissionError()]):
            self.assertEqual(experience.status(self.path)['state'],'unknown')

    def test_start_uses_one_config_and_stored_interfaces(self):
        config.write(self.path,browser_policy())
        with patch('kefir.browser.main',return_value=0) as browser:
            self.assertEqual(self.cli('start','--foreground')[0],0)
        self.assertEqual(browser.call_args.args[0],['--config',str(self.path.resolve()),'launch','--tunnel','utun10','--interface','en0'])


if __name__=='__main__':
    unittest.main()
