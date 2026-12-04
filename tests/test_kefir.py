import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from kefir import config
from kefir.cli import main
from kefir.plan import build


def policy():
    return dict(schema=1, mode="device", interface="awg0", routing="listed-vpn",
                subdomains=True, on_disconnect="block", autostart=True, sites=[])


def environment():
    return dict(system="Linux", interfaces=["awg0"], firmware=None,
                tools={"ip": True, "nft": True, "dnsmasq": True})


class PolicyTests(unittest.TestCase):
    def test_canonical_targets(self):
        self.assertEqual(config.target(" EXAMPLE.COM. "), "example.com")
        self.assertEqual(config.target("192.0.2.14/24"), "192.0.2.0/24")
        self.assertEqual(config.target("2001:db8::1"), "2001:db8::1/128")
        self.assertEqual(config.target("bücher.de"), "xn--bcher-kva.de")

    def test_reject_invalid_or_injected_targets(self):
        for value in ("https://example.com", "example.com/path", "*.example.com", "example.com:443",
                      "a..com", "-a.com", "999.2.3.4", "example.com;id", "example.com\nother.com", ""):
            with self.subTest(value=value), self.assertRaises(ValueError):
                config.target(value)

    def test_schema_validation(self):
        for key, value in (("schema", 2), ("subdomains", "yes"), ("mode", "vps"),
                           ("sites", "example.com"), ("interface", 'awg0"; flush ruleset')):
            data = policy()
            data[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                config.validate(data)

    def test_plan_classifies_dual_stack_and_domains(self):
        data = policy()
        data["sites"] = ["example.com", "192.0.2.0/24", "2001:db8::/32"]
        plan = build(data, environment())
        self.assertEqual(plan["targets"], dict(domains=["example.com"], ipv4=["192.0.2.0/24"], ipv6=["2001:db8::/32"]))
        self.assertFalse(plan["applicable"])
        self.assertFalse(plan["network_changes_performed"])

    def test_unsupported_os_and_missing_tunnel(self):
        env = environment()
        env.update(system="Darwin", interfaces=[])
        plan = build(policy(), env)
        self.assertIsNone(plan["proposed_backend"])
        self.assertTrue(any("Darwin" in x for x in plan["blockers"]))
        self.assertTrue(any("not currently present" in x for x in plan["blockers"]))

    def test_server_is_explicitly_unimplemented(self):
        data = policy()
        data["mode"] = "server"
        result = build(data, environment())
        self.assertIsNone(result["proposed_backend"])
        self.assertTrue(any("server planning is not implemented" in x for x in result["blockers"]))


class CLITests(unittest.TestCase):
    def setUp(self):
        detection = patch('kefir.cli.inspect', return_value={**environment(), 'tunnel_candidates':['awg0']})
        detection.start()
        self.addCleanup(detection.stop)
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "config.json"

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            result = main(["--config", str(self.path), *args])
        return result, out.getvalue(), err.getvalue()

    def test_setup_then_manage_sites(self):
        with patch("kefir.cli.inspect", return_value={**environment(), "tunnel_candidates": ["awg0"]}), \
             patch("builtins.input", side_effect=["device", "awg0", "y", "y", "y", "y", "y"]):
            self.assertEqual(self.run_cli("setup")[0], 0)
        self.assertEqual(self.run_cli("add", "EXAMPLE.COM", "example.com", "192.0.2.1")[0], 0)
        self.assertEqual(config.read(self.path)["sites"], ["192.0.2.1/32", "example.com"])
        self.assertEqual(self.run_cli("remove", "EXAMPLE.COM")[0], 0)
        self.assertEqual(config.read(self.path)["sites"], ["192.0.2.1/32"])
        self.assertIn("Configuration view only", self.run_cli("status")[1])

    def test_invalid_batch_does_not_partially_write(self):
        config.write(self.path, policy())
        before = self.path.read_bytes()
        self.assertEqual(self.run_cli("add", "valid.example", "https://invalid.example")[0], 1)
        self.assertEqual(before, self.path.read_bytes())

    def test_setup_cancellation_preserves_config(self):
        config.write(self.path, policy())
        before = self.path.read_bytes()
        with patch("builtins.input", side_effect=["y", "gateway", EOFError()]):
            self.assertEqual(self.run_cli("setup")[0], 130)
        self.assertEqual(before, self.path.read_bytes())

    def test_declining_setup_creates_nothing(self):
        with patch("builtins.input", side_effect=["device", "", "y", "y", "y", "y", "n"]):
            self.assertEqual(self.run_cli("setup")[0], 0)
        self.assertFalse(self.path.exists())

    def test_reconfigure_preserves_list(self):
        data = policy()
        data["sites"] = ["example.com"]
        config.write(self.path, data)
        with patch("builtins.input", side_effect=["y", "gateway", "wg0", "n", "n", "n", "n", "y"]):
            self.assertEqual(self.run_cli("setup")[0], 0)
        saved = config.read(self.path)
        self.assertEqual(saved["sites"], ["example.com"])
        self.assertEqual(saved["routing"], "listed-direct")
        self.assertEqual(saved["mode"], "gateway")

    def test_atomic_private_storage(self):
        config.write(self.path, policy())
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)
        self.assertEqual(list(self.path.parent.glob(".kefir-*")), [])

    def test_corrupt_config_is_not_replaced(self):
        self.path.write_text("not json")
        self.assertEqual(self.run_cli("add", "example.com")[0], 1)
        self.assertEqual(self.path.read_text(), "not json")

    def test_live_apply_fails_closed(self):
        code, _, error = self.run_cli("apply")
        self.assertEqual(code, 1)
        self.assertIn("not available", error)
        self.assertFalse(self.path.exists())

    def test_missing_configuration_is_actionable(self):
        self.assertIn("setup first", self.run_cli("list")[2])


if __name__ == "__main__":
    unittest.main()
