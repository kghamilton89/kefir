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
