import contextlib
import io
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch, Mock

from kefir import config, experience, onboarding
from test_experience import ENV


class OnboardingTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'policy with spaces.json'
        self.output=contextlib.redirect_stdout(io.StringIO())
        self.output.__enter__()
        self.addCleanup(self.output.__exit__,None,None,None)

    def test_device_wizard_hands_saved_policy_to_installer(self):
        with patch('kefir.cli.yes',side_effect=[True,False,True,True]), \
             patch.object(onboarding,'check_change'), patch.object(onboarding,'device_setup') as setup:
            experience.setup_mac(self.path,ENV)
        self.assertEqual(config.read(self.path)['backend'],'mac-routes')
        self.assertEqual(config.read(self.path)['vpn_service'],ENV['vpn_service'])
        setup.assert_called_once()
        self.assertEqual(setup.call_args.args[0],self.path)

    def test_unknown_vpn_identity_never_writes_device_policy(self):
        with patch('kefir.cli.yes',side_effect=[True,False]):
            with self.assertRaises(ValueError):
                experience.setup_mac(self.path,ENV|{'vpn_service':None})
        self.assertFalse(self.path.exists())

    def test_declining_install_neither_downloads_nor_escalates(self):
        with patch.object(onboarding.service,'matches',return_value=False), \
             patch.object(onboarding,'archive') as archive, patch.object(onboarding.subprocess,'run') as run:
            onboarding.device_setup(self.path,Mock(return_value=False))
            archive.assert_not_called()
            run.assert_not_called()

    def test_runtime_prepared_before_sudo_and_no_start_when_declined(self):
        events=[]
        def prepared():
            events.append('prepared')
            return Path('/tmp/runtime archive.tar.gz')
        def sudo(args,**kwargs):
            events.append('sudo')
            self.assertEqual(args[:2],['/usr/bin/sudo',onboarding.sys.executable])
            self.assertIn(str(self.path.resolve()),args)
            self.assertIn('/tmp/runtime archive.tar.gz',args)
        with patch.object(onboarding.service,'matches',side_effect=[False,True]), \
             patch.object(onboarding,'archive',side_effect=prepared), patch.object(onboarding.subprocess,'run',side_effect=sudo), \
             patch.object(onboarding.service,'control') as control:
            onboarding.device_setup(self.path,Mock(side_effect=[True,False]))
            control.assert_not_called()
        self.assertEqual(events,['prepared','sudo'])

    def test_failed_preparation_does_not_escalate(self):
        with patch.object(onboarding.service,'matches',return_value=False), \
             patch.object(onboarding,'archive',side_effect=ValueError('bad checksum')), \
             patch.object(onboarding.subprocess,'run') as run:
            with self.assertRaises(ValueError):
                onboarding.device_setup(self.path,Mock(return_value=True))
            run.assert_not_called()

    def test_existing_installation_is_not_replaced(self):
        with patch.object(onboarding.service,'matches',return_value=True), \
             patch.object(onboarding,'archive') as archive, patch.object(onboarding.service,'control') as control, \
             patch.object(onboarding,'readiness') as ready:
            onboarding.device_setup(self.path,Mock(return_value=True))
            archive.assert_not_called()
            control.assert_called_once_with(self.path,'start')
            ready.assert_called_once_with(self.path)

    def test_installed_identity_change_refused(self):
        record=dict(config=str(self.path.resolve()),vpn_service=ENV['vpn_service'])
        with patch.object(Path,'exists',return_value=True), patch.object(onboarding.service,'registration',return_value=record):
            with self.assertRaises(ValueError):
                onboarding.check_change(self.path,dict(backend='mac-browser',vpn_service=ENV['vpn_service']))
            with self.assertRaises(ValueError):
                onboarding.check_change(self.path,dict(backend='mac-routes',vpn_service=ENV['vpn_service']|{'id':'changed'}))

    def test_installer_failure_does_not_start_service(self):
        with patch.object(onboarding.service,'matches',return_value=False), \
             patch.object(onboarding,'archive',return_value=Path('/tmp/runtime')), \
             patch.object(onboarding.subprocess,'run',side_effect=subprocess.CalledProcessError(1,['sudo'])), \
             patch.object(onboarding.service,'control') as control:
            with self.assertRaises(subprocess.CalledProcessError):
                onboarding.device_setup(self.path,Mock(return_value=True))
            control.assert_not_called()


    def test_upgrade_download_precedes_administrator_call(self):
        events = []
        with patch('kefir.device_upgrade.transaction', return_value=self.path.parent/'absent'), \
             patch.object(onboarding.service, 'matches', return_value=True), \
             patch.object(onboarding.service, 'registration', return_value={}), \
             patch.object(onboarding, 'archive', side_effect=lambda: events.append('prepare') or Path('/tmp/runtime')), \
             patch.object(onboarding.subprocess, 'run', side_effect=lambda *a, **k: events.append('sudo')):
            onboarding.upgrade(self.path)
        self.assertEqual(events, ['prepare', 'sudo'])

    def test_upgrade_recovery_skips_download_even_without_registration(self):
        with patch('kefir.device_upgrade.transaction', return_value=self.path.parent), \
             patch.object(onboarding, 'archive') as archive, \
             patch.object(onboarding.service, 'matches') as matches, \
             patch.object(onboarding.subprocess, 'run') as run:
            onboarding.upgrade(self.path)
        archive.assert_not_called()
        matches.assert_not_called()
        self.assertNotIn('--runtime-archive', run.call_args.args[0])

    def test_upgrade_current_copy_neither_downloads_nor_requests_sudo(self):
        with patch('kefir.device_upgrade.transaction', return_value=self.path.parent/'absent'), \
             patch.object(onboarding.service, 'matches', return_value=True), \
             patch.object(onboarding.service, 'registration', return_value={'helper_revision':'same'}), \
             patch.object(onboarding.service, 'revision', return_value='same'), \
             patch.object(onboarding, 'archive') as archive, \
             patch.object(onboarding.subprocess, 'run') as run:
            onboarding.upgrade(self.path)
        archive.assert_not_called()
        run.assert_not_called()
