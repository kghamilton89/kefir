import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from kefir import macos_trial as trial


class MacTrialTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        self.state = dict(target_ip="104.26.12.205", gateway="192.168.1.1", interface="en0",
                          deadline=time.monotonic() - 1)
        (self.directory / "state.json").write_text(json.dumps(self.state))
        self.owned = dict(destination="104.26.12.205", gateway="192.168.1.1",
                          interface="en0", flags="<UP,GATEWAY,HOST,DONE,STATIC>")

    def test_parser_accepts_macos_route_output(self):
        self.assertEqual(trial.parse_route("   route to: default\n  interface: utun10\n  flags: <UP,DONE>\n"),
                         {"route to": "default", "interface": "utun10", "flags": "<UP,DONE>"})

    def test_cleanup_deletes_only_exact_owned_host_route(self):
        with patch.object(trial, "route", return_value=self.owned), patch.object(trial, "command") as command:
            trial.cleanup(self.directory)
            trial.cleanup(self.directory)
        command.assert_called_once_with([trial.ROUTE, "-n", "delete", "-host", "104.26.12.205", "192.168.1.1"])

    def test_cleanup_leaves_original_tunnel_route_alone(self):
        with patch.object(trial, "route", return_value={"interface": "utun10"}), patch.object(trial, "command") as command:
            trial.cleanup(self.directory)
        command.assert_not_called()

    def test_cleanup_refuses_ambiguous_route(self):
        for changed in ({"flags": "<UP,GATEWAY,HOST>"}, {"interface": "en1"}, {"destination": "default"}):
            with self.subTest(changed=changed), patch.object(trial, "route", return_value=self.owned | changed), patch.object(trial, "command") as command:
                with self.assertRaises(RuntimeError):
                    trial.cleanup(self.directory)
                command.assert_not_called()

    def test_expired_watchdog_cleans_without_parent(self):
        with patch.object(trial, "route", return_value=self.owned), patch.object(trial, "command") as command:
            trial.watchdog(self.directory)
        self.assertTrue((self.directory / "ready").exists())
        self.assertTrue((self.directory / "cleaned").exists())
        command.assert_called_once()

    def test_watchdog_exits_after_parent_cleanup(self):
        self.state["deadline"] = time.monotonic() + 60
        (self.directory / "state.json").write_text(json.dumps(self.state))
        (self.directory / "cleaned").touch()
        with patch.object(trial, "cleanup") as cleanup:
            trial.watchdog(self.directory)
        cleanup.assert_not_called()

    def test_https_response_must_be_a_public_ipv4(self):
        for invalid in ("<html>error</html>", "127.0.0.1", "2001:4860:4860::8888"):
            with self.subTest(invalid=invalid), patch.object(trial, "command", return_value=invalid):
                with self.assertRaises(ValueError):
                    trial.source_ip(trial.DESTINATION, "104.26.12.205")

    def test_non_root_run_refuses_before_network_access(self):
        with patch.object(trial.platform, "system", return_value="Darwin"), patch.object(trial.os, "geteuid", return_value=501), patch.object(trial, "resolve") as resolve:
            with self.assertRaises(ValueError):
                trial.trial("en0", True)
        resolve.assert_not_called()


if __name__ == "__main__":
    unittest.main()
