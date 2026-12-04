import json
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest.mock import patch
from kefir import service

class ServiceTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.root=Path(self.tmp.name)
  self.home=patch.object(Path,'home',return_value=self.root);self.home.start();self.addCleanup(self.home.stop)
  self.path=self.root/'policy with spaces.json'
 def test_label_is_stable_per_config(self):
  self.assertEqual(service.paths(self.path)['label'],service.paths(self.path)['label'])
  self.assertNotEqual(service.paths(self.path)['label'],service.paths(self.root/'other.json')['label'])
 def test_launch_arguments_do_not_use_shell(self):
  spec=service.paths(self.path);data=service.payload(spec)
  self.assertIn(str(self.path.resolve()),data['ProgramArguments'])
  self.assertNotIn('/bin/sh',data['ProgramArguments'])
  self.assertTrue(data['KeepAlive'])
 def test_startup_file_ownership_checked(self):
  spec=service.paths(self.path)
  service.write_plist(spec['persistent'],spec)
  self.assertTrue(service.installed(self.path))
  self.assertFalse(service.owned(spec['persistent'],service.paths(self.root/'other.json')))
 def test_foreign_plist_not_overwritten(self):
  spec=service.paths(self.path);p=spec['persistent'];p.parent.mkdir(parents=True);p.write_bytes(plistlib.dumps({'Label':'someone.else'}))
  before=p.read_bytes()
  with self.assertRaises(ValueError):service.write_plist(p,spec)
  self.assertEqual(p.read_bytes(),before)
 def test_stop_does_not_read_broken_configuration(self):
  spec=service.paths(self.path);service.write_plist(spec['transient'],spec)
  self.path.write_text('broken json')
  result=type('Result',(),{'returncode':0})()
  with patch.object(service,'environment'),patch.object(service,'call',return_value=result) as call,patch('builtins.print'):
   self.assertEqual(service.stop(self.path),0)
  self.assertIn(unittest.mock.call(['bootout',spec['target']]),call.call_args_list)
  self.assertFalse(spec['transient'].exists())
 def test_disable_preserves_record_to_stop_running_job(self):
  spec=service.paths(self.path);service.write_plist(spec['persistent'],spec)
  result=type('Result',(),{'returncode':0})()
  with patch.object(service,'environment'),patch.object(service,'call',return_value=result),patch('builtins.print'):
   service.startup(self.path,False)
  self.assertFalse(spec['persistent'].exists())
  self.assertTrue(service.owned(spec['transient'],spec))
