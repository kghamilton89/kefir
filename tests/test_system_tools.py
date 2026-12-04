import os
from pathlib import Path
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from kefir import system_tools, linux, config


class SystemToolTests(unittest.TestCase):
    def test_user_path_is_never_searched(self):
        with patch.dict(os.environ, {'PATH':'/attacker/bin'}), patch.object(system_tools,'DIRECTORIES',('/usr/bin',)), patch.object(Path,'exists',return_value=True), patch.object(system_tools,'trusted',return_value='/usr/bin/ip') as trust:
            self.assertEqual(system_tools.executable('ip'),'/usr/bin/ip')
            trust.assert_called_once_with(Path('/usr/bin/ip'))

    def test_journal_cannot_select_arbitrary_executable(self):
        for name in ('/bin/sh','../ip','python3','-ip'):
            with self.assertRaises(ValueError):system_tools.executable(name)

    def test_untrusted_candidate_does_not_fall_through(self):
        with patch.object(Path,'exists',return_value=True),patch.object(system_tools,'trusted',side_effect=ValueError('untrusted')) as trust:
            with self.assertRaises(ValueError):system_tools.executable('ip')
            trust.assert_called_once()

    def test_nonroot_owner_and_writable_ancestor_refused(self):
        for mode,uid in ((stat.S_IFREG|0o755,501),(stat.S_IFREG|0o777,0)):
            with patch.object(Path,'lstat',return_value=SimpleNamespace(st_mode=mode,st_uid=uid)):
                with self.assertRaises(ValueError):system_tools.trusted('/usr/bin/ip')
        safe=SimpleNamespace(st_mode=stat.S_IFREG|0o755,st_uid=0)
        unsafe=SimpleNamespace(st_mode=stat.S_IFDIR|0o777,st_uid=0)
        with patch.object(Path,'lstat',side_effect=[safe,unsafe]):
            with self.assertRaises(ValueError):system_tools.trusted('/usr/bin/ip')

    def test_symlink_target_is_also_checked(self):
        safe=SimpleNamespace(st_mode=stat.S_IFLNK|0o777,st_uid=0)
        with patch.object(Path,'lstat',return_value=safe),patch.object(Path,'resolve',return_value=Path('/unsafe/ip')),patch.object(system_tools,'trusted',wraps=system_tools.trusted) as trust:
            # The recursive target check is observable without depending on host ownership.
            with patch.object(Path,'is_file',return_value=False):
                with self.assertRaises(ValueError):system_tools.trusted('/usr/bin/ip')
            self.assertGreaterEqual(trust.call_count,2)

    def test_command_uses_resolved_path_and_clean_environment(self):
        with patch.object(linux,'executable',return_value='/usr/bin/ip'),patch.object(linux.subprocess,'run') as run,patch.dict(os.environ,{'LD_PRELOAD':'evil','PATH':'evil'}):
            run.return_value.returncode=0
            linux.command(['ip','link','show','dev','wg0'])
            self.assertEqual(run.call_args.args[0][0],'/usr/bin/ip')
            self.assertNotIn('LD_PRELOAD',run.call_args.kwargs['env'])
            self.assertNotIn('evil',run.call_args.kwargs['env']['PATH'])
            self.assertFalse(run.call_args.kwargs.get('shell',False))

    def test_option_like_interfaces_and_scoped_policy_values_rejected(self):
        for name in ('-help','--all','wg0\nanything'):
            with self.assertRaises(ValueError):linux.valid_interface(name)
        for address in ('fe80::1%eth0','fe80::1%eth0\nserver=evil'):
            with self.assertRaises(ValueError):linux.Options(dns_direct=address).validate()
            with self.assertRaises(ValueError):linux.Options(probe6=address).validate()
            with self.assertRaises(ValueError):config.target(address)
        self.assertEqual(linux.valid_interface('wg-test.1'),'wg-test.1')

    def test_invalid_recovery_state_refused_before_commands(self):
        state=dict(interface='wg0',wg='/bin/sh',token='kefir-'+'a'*32,original_mark=0)
        with patch.object(linux,'command') as command:
            with self.assertRaises(ValueError):linux.cleanup(state)
            command.assert_not_called()
