import unittest
from unittest.mock import patch
from kefir.connection import services,tunnel_interface,defaults,PinnedVPN

ID='11111111-2222-3333-4444-555555555555'
LIST=f'* (Connected) {ID} VPN (org.amnezia.awg) "test" [VPN:org.amnezia.awg]\n'
STATUS='Connected\nExtended Status <dictionary> {\n  IPv4 : <dictionary> {\n    ExcludedRoutes : <array> {\n        InterfaceName : en0\n    }\n    InterfaceName : utun12\n  }\n}\n'
ROUTES='default link#30 UCSg utun12\ndefault 192.168.1.1 UGScIg en0\n'

class ConnectionTests(unittest.TestCase):
 def test_service_identity_is_parsed(self):
  self.assertEqual(services(LIST)[0]['id'],ID)
  self.assertTrue(services(LIST)[0]['connected'])
 def test_nested_physical_interface_is_not_tunnel(self):
  self.assertEqual(tunnel_interface(STATUS),'utun12')
 def test_disconnect_refused(self):
  with self.assertRaises(ValueError):tunnel_interface('Disconnected\n')
 def test_ambiguous_defaults_refused(self):
  with self.assertRaises(ValueError):defaults(ROUTES+'default link#40 UCSg utun14\n')
 def test_same_service_can_move_to_new_tunnel_index(self):
  provider=PinnedVPN(dict(id=ID,provider='org.amnezia.awg',name='test'))
  with patch('kefir.connection.output',side_effect=[LIST,STATUS,ROUTES]),patch('socket.if_nametoindex',side_effect=[30,14]):
   self.assertEqual(provider(),{'vpn':('utun12',30),'direct':('en0',14)})
 def test_different_provider_cannot_reuse_service_identity(self):
  provider=PinnedVPN(dict(id=ID,provider='other.provider',name='test'))
  with patch('kefir.connection.output',return_value=LIST),self.assertRaises(ValueError):provider()
 def test_another_default_vpn_pauses(self):
  provider=PinnedVPN(dict(id=ID,provider='org.amnezia.awg',name='test'))
  with patch('kefir.connection.output',side_effect=[LIST,STATUS,ROUTES.replace('utun12','utun99')]),self.assertRaisesRegex(ValueError,'different VPN'):provider()

class NativeConnectionTests(unittest.TestCase):
 def test_native_discovery_pins_service_uuid(self):
  from kefir.connection import discover, NATIVE_PROVIDER
  with patch('kefir.connection.native_state', side_effect=[
      f'  subKey [0] = State:/Network/Service/{ID}/VPN\n',
      '<dictionary> {\n  Status : 7\n}\n',
      '<dictionary> {\n  InterfaceName : ipsec0\n}\n']):
   identity = discover('ipsec0')
   self.assertEqual(identity['id'], ID)
   self.assertEqual(identity['provider'], NATIVE_PROVIDER)
 def test_native_disconnected_or_missing_state_refused(self):
  from kefir.connection import native_interface
  for status in ('  Status : 0\n', 'No such key\n'):
   with patch('kefir.connection.native_state', side_effect=[status,'  InterfaceName : ipsec0\n']):
    with self.assertRaises(ValueError): native_interface(ID)
 def test_native_reconnect_can_change_interface(self):
  from kefir.connection import NATIVE_PROVIDER
  provider = PinnedVPN(dict(id=ID,provider=NATIVE_PROVIDER,name='test'))
  with patch('kefir.connection.native_state', side_effect=['  Status : 7\n','  InterfaceName : ipsec2\n']), patch('kefir.connection.output',return_value=ROUTES.replace('utun12','ipsec2')), patch('socket.if_nametoindex',side_effect=[39,14]):
   self.assertEqual(provider(), {'vpn':('ipsec2',39),'direct':('en0',14)})
 def test_native_different_default_is_refused(self):
  from kefir.connection import NATIVE_PROVIDER
  provider = PinnedVPN(dict(id=ID,provider=NATIVE_PROVIDER,name='test'))
  with patch('kefir.connection.native_state',side_effect=['  Status : 7\n','  InterfaceName : ipsec0\n']), patch('kefir.connection.output',return_value=ROUTES):
   with self.assertRaisesRegex(ValueError,'different VPN'): provider()
 def test_ambiguous_native_discovery_refused(self):
  from kefir.connection import discover
  other='AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE'
  listing=f'State:/Network/Service/{ID}/VPN\nState:/Network/Service/{other}/VPN\n'
  with patch('kefir.connection.native_state',return_value=listing), patch('kefir.connection.native_interface',return_value='ipsec0'):
   self.assertIsNone(discover('ipsec0'))
