import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from kefir import cli, config, experience, linux, tunnels
from kefir.linux_multi import MultiEngine, MASK


def policy():
    return dict(tunnels.initial(), tunnels={
        'france':dict(interface='wg0',dns='9.9.9.9',probe='1.1.1.1',on_disconnect='block'),
        'usa':dict(interface='wg1',dns='8.8.8.8',probe='1.1.1.1',on_disconnect='direct')},
        routes={'example.com':'france','203.0.113.0/24':'usa'})


class TunnelPolicyTests(unittest.TestCase):
    def test_normalization(self):
        data=policy()
        data['routes']={'EXAMPLE.COM.':'france','203.0.113.7/24':'usa'}
        self.assertEqual(config.validate(data)['routes'],{'example.com':'france','203.0.113.0/24':'usa'})

    def test_ambiguous_configuration_rejected(self):
        for edit in (
            lambda p:p['tunnels']['usa'].update(interface='wg0'),
            lambda p:p['tunnels']['usa'].update(dns='9.9.9.9'),
            lambda p:p['tunnels']['usa'].update(probe='::1'),
            lambda p:p['tunnels']['usa'].update(probe6='fe80::1%eth0'),
            lambda p:p['tunnels']['usa'].update(interface='-bad'),
            lambda p:p['routes'].update({'other.test':'missing'}),
            lambda p:p['routes'].update({'sub.example.com':'usa'}),
            lambda p:p['routes'].update({'203.0.113.1':'france'}),
            lambda p:p.update(sites=['old.test']),
            lambda p:p.update(routing='listed-direct'),
            lambda p:p.update(autostart=True),
            lambda p:p.update(tunnels={}),
        ):
            with self.subTest(edit=edit):
                data=policy();edit(data)
                with self.assertRaises(ValueError):config.validate(data)

    def test_limit_and_no_orphan_routes(self):
        data=policy()
        data.pop('tunnels')
        with self.assertRaises(ValueError):config.validate(data)
        data=policy()
        data['tunnels']={f't{i}':dict(interface=f'wg{i}',dns=f'192.0.2.{i+1}',probe='1.1.1.1') for i in range(9)}
        with self.assertRaises(ValueError):config.validate(data)

    def test_same_exit_overlaps_are_allowed(self):
        data=policy();data['routes']['sub.example.com']='france'
        config.validate(data)

    def test_engine_assigns_distinct_tables_and_exact_mark_masks(self):
        engine=MultiEngine(policy(),'/tmp/kefir-unit',linux.Options(dns_direct='1.0.0.1'))
        a,b=engine.children
        self.assertNotEqual(a.table,b.table)
        self.assertNotEqual(a.mark,b.mark)
        self.assertEqual(a.mask,MASK)
        self.assertEqual(b.mask,MASK)
        self.assertTrue(engine.fail_closed)
        with patch.object(linux,'command') as command:
            b.route(4,True)
        self.assertIn(str(b.table), command.call_args.args[0])

    def test_resolver_and_guards_select_correct_tunnels(self):
        engine=MultiEngine(policy(),'/tmp/kefir-unit',linux.Options(dns_direct='1.0.0.1'))
        self.assertIn('server=/example.com/9.9.9.9',engine.dns_config())
        nft=engine.nft_config()
        self.assertIn('oifname != "wg0" drop',nft)
        self.assertNotIn('oifname != "wg1" drop',nft)
        self.assertIn('ip daddr @t0dns4 ip daddr @t1dns4 drop',nft)
        self.assertIn('ip6 daddr @t0static6 ip6 daddr @t1dns6 drop',nft)

    def test_invalid_later_recovery_entry_never_partially_cleans(self):
        state=dict(token='kefir-'+'a'*32,tunnels=[dict(interface='wg0',wg='wg',original_mark=0),
                                               dict(interface='wg1',wg='/tmp/evil',original_mark=0)])
        with patch.object(linux,'command') as command:
            with self.assertRaises(ValueError):linux.cleanup(state)
        command.assert_not_called()


class TunnelCLITests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'policy.json'

    def call(self,*args):
        out=io.StringIO()
        with contextlib.redirect_stdout(out),contextlib.redirect_stderr(out):
            result=cli.main(['--config',str(self.path),*args])
        return result,out.getvalue()

    def test_end_to_end_saved_rules_and_explanation(self):
        self.assertEqual(self.call('tunnel','add','france','--interface','wg0','--dns','9.9.9.9')[0],0)
        self.assertEqual(self.call('tunnel','add','usa','--interface','wg1','--dns','8.8.8.8')[0],0)
        self.assertEqual(self.call('add','example.com','--via','france','--json')[0],0)
        self.assertEqual(self.call('add','203.0.113.8','--via','usa')[0],0)
        listing=json.loads(self.call('list','--json')[1])
        self.assertEqual(listing['routes'],{'example.com':'france','203.0.113.8/32':'usa'})
        self.assertEqual(experience.explain(self.path,'sub.example.com')['configured_path'],'france')
        self.assertEqual(experience.explain(self.path,'203.0.113.8')['configured_path'],'usa')
        self.assertEqual(experience.explain(self.path,'other.test')['configured_path'],'direct')
        self.assertEqual(self.call('tunnel','remove','france')[0],1)
        self.assertEqual(self.call('remove','example.com')[0],0)
        self.assertEqual(self.call('tunnel','remove','france')[0],0)
        self.assertEqual(self.call('status','--json')[0],0)
        self.assertEqual(json.loads(self.call('plan')[1])['routes'], config.read(self.path)['routes'])
        self.assertIn('usa', json.loads(self.call('tunnel','list','--json')[1])['tunnels'])

    def test_invalid_batch_and_missing_via_preserve_file(self):
        config.write(self.path,policy());before=self.path.read_bytes()
        for args in [('add','other.test'),('add','other.test','--via','missing'),
                     ('add','safe.test','sub.example.com','--via','usa')]:
            self.assertEqual(self.call(*args)[0],1)
            self.assertEqual(self.path.read_bytes(),before)

    def test_existing_single_tunnel_policy_is_not_silently_converted(self):
        data=tunnels.initial();data['sites']=['old.test']
        config.write(self.path,data);before=self.path.read_bytes()
        self.assertEqual(self.call('tunnel','add','france','--interface','wg0','--dns','9.9.9.9')[0],1)
        self.assertEqual(self.path.read_bytes(),before)

    def test_setup_cannot_discard_named_rules(self):
        config.write(self.path,policy());before=self.path.read_bytes()
        self.assertEqual(self.call('setup')[0],1)
        self.assertEqual(self.path.read_bytes(),before)
