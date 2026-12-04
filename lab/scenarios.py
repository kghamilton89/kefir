import json
import os
from pathlib import Path
import sys
import unittest
import subprocess
import select
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kefir.linux import Engine, Options, command as system_command, TABLE, PRIORITY, MARK, recover
from kefir.config import write

def command(args, **kwargs):
    # dig belongs to the test harness, not the privileged application's allowlist.
    if args[0] == 'dig':
        return subprocess.run(['/usr/bin/dig', *args[1:]], capture_output=True, text=True,
                              timeout=10, check=kwargs.get('check', True))
    return system_command(args, **kwargs)


SERVER = os.environ["KEFIR_LAB_SERVER"]
LAN = os.environ["KEFIR_LAB_LAN"]
TMP = Path(os.environ["KEFIR_LAB_TMP"])


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.engine = None
        command(["ip", "link", "set", "wg0", "up"])
        command(["ip", "-6", "addr", "replace", "fd99::2/128", "dev", "wg0", "nodad"])
        self.policy = dict(schema=1, mode="device", interface="wg0", routing="listed-vpn",
                           subdomains=True, on_disconnect="block", autostart=False,
                           sites=["198.18.0.10", "2001:db8:100::10"])
        self.options = Options(dns_direct="192.0.2.1", dns_vpn="198.18.0.53", probe="198.18.0.99",
                               probe6="2001:db8:100::99")
        self.addCleanup(self.cleanup)

    def cleanup(self):
        if self.engine and self.engine.active:
            self.engine.stop()
        command(["ip", "link", "set", "wg0", "up"])
        command(["ip", "-6", "addr", "replace", "fd99::2/128", "dev", "wg0", "nodad"])
        self.assertEqual(command(["nft", "list", "table", "inet", "sentinel"], check=False).returncode, 0)
        self.assertNotEqual(command(["nft", "list", "table", "inet", "kefir"], check=False).returncode, 0)
        for family in (4, 6):
            rules = json.loads(command(["ip", "-j", f"-{family}", "rule", "show"]).stdout)
            self.assertFalse(any(x.get("priority") == PRIORITY for x in rules))
        self.assertEqual(command(["awg" if os.environ.get("KEFIR_LAB_PROTOCOL") == "awg" else "wg", "show", "wg0", "fwmark"]).stdout.strip(), "off")

    def start(self):
        self.engine = Engine(self.policy, TMP / self._testMethodName, self.options)
        self.engine.start()

    def counters(self):
        result = command(["ip", "netns", "exec", SERVER, "nft", "-j", "list", "table", "inet", "observations"])
        return {x["counter"]["name"]: x["counter"]["packets"] for x in json.loads(result.stdout)["nftables"] if "counter" in x}

    def ping(self, address, expected, lan=False):
        before = self.counters()
        family = "6" if ":" in address else "4"
        args = ["ping", "-" + family, "-n", "-c", "1", "-W", "1", address]
        if lan:
            args = ["ip", "netns", "exec", LAN, *args]
        result = command(args, check=False)
        after = self.counters()
        if expected == "blocked":
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertEqual(before, after, "Blocked packet reached a server interface")
        else:
            if result.returncode:
                print(command(["ip", "route", "get", address, "mark", "268435456"], check=False).stdout)
                print(command(["ip", "-6", "address", "show", "dev", "wg0"], check=False).stdout)
                print(command(["ip", "-6", "route", "show", "table", "all"], check=False).stdout)
                print(command(["ip", "-6", "rule", "show"], check=False).stdout)
                print(command(["nft", "list", "table", "inet", "kefir"], check=False).stdout)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            self.assertEqual(after[expected + family] - before[expected + family], 1)
            other = "direct" if expected == "tunnel" else "tunnel"
            self.assertEqual(after[other + family], before[other + family])

    def test_selected_and_direct_dual_stack(self):
        self.start()
        self.ping("198.18.0.10", "tunnel")
        self.ping("198.18.0.20", "direct")
        self.ping("2001:db8:100::10", "tunnel")
        self.ping("2001:db8:100::20", "direct")
        self.assertEqual(command(["ping", "-c", "1", "-W", "1", "192.0.2.1"]).returncode, 0)

    def test_fail_closed_and_reconnect(self):
        self.start()
        command(["ip", "link", "set", "wg0", "down"])
        self.engine.reconcile()
        self.ping("198.18.0.10", "blocked")
        self.ping("2001:db8:100::10", "blocked")
        self.ping("198.18.0.20", "direct")
        command(["ip", "link", "set", "wg0", "up"])
        # The tunnel manager restores addresses on reconnect (Linux removes
        # the WireGuard IPv6 address on link-down). Kefir owns only routing.
        command(["ip", "-6", "addr", "replace", "fd99::2/128", "dev", "wg0", "nodad"])
        self.engine.reconcile()
        self.ping("198.18.0.10", "tunnel")
        self.ping("2001:db8:100::10", "tunnel")

    def test_fail_open_and_reconnect(self):
        self.policy["on_disconnect"] = "direct"
        self.start()
        command(["ip", "link", "set", "wg0", "down"])
        self.engine.reconcile()
        self.ping("198.18.0.10", "direct")
        self.ping("2001:db8:100::10", "direct")
        command(["ip", "link", "set", "wg0", "up"])
        command(["ip", "-6", "addr", "replace", "fd99::2/128", "dev", "wg0", "nodad"])
        self.engine.reconcile()
        self.ping("198.18.0.10", "tunnel")

    def test_inverse_policy(self):
        self.policy["routing"] = "listed-direct"
        self.start()
        self.ping("198.18.0.10", "direct")
        self.ping("198.18.0.20", "tunnel")
        self.ping("2001:db8:100::10", "direct")
        self.ping("2001:db8:100::20", "tunnel")

    def test_dns_populates_both_address_sets(self):
        self.policy["sites"] = ["selected.test"]
        self.start()
        for record, address in (("A", "198.18.0.10"), ("AAAA", "2001:db8:100::10")):
            result = command(["dig", "@203.0.113.53", "selected.test", record, "+short", "+time=2", "+tries=1"])
            self.assertIn(address, result.stdout,
                          command(["dig", "@203.0.113.53", "selected.test", record, "+time=2", "+tries=1"], check=False).stdout
                          + (self.engine.directory / "dnsmasq.log").read_text())
            self.ping(address, "tunnel")
        result = command(["dig", "+tcp", "@203.0.113.53", "direct.test", "+short", "+time=2", "+tries=1"])
        self.assertIn("198.18.0.20", result.stdout)
        self.ping("198.18.0.20", "direct")

    def test_gateway_forwarding_and_nat(self):
        self.policy["mode"] = "gateway"
        self.options.lan = ("clan",)
        self.start()
        self.ping("198.18.0.10", "tunnel", lan=True)
        self.ping("198.18.0.20", "direct", lan=True)
        self.ping("2001:db8:100::10", "tunnel", lan=True)
        self.ping("2001:db8:100::20", "direct", lan=True)

    def test_failed_health_check_rolls_back(self):
        self.options.probe = "198.18.0.250"
        with self.assertRaisesRegex(RuntimeError, "connectivity check failed"):
            self.start()
        self.ping("198.18.0.10", "direct")

    def test_missing_ipv6_probe_blocks_selected_ipv6(self):
        self.options.probe6 = None
        self.start()
        self.ping("198.18.0.10", "tunnel")
        self.ping("2001:db8:100::10", "blocked")
        self.ping("2001:db8:100::20", "direct")

    def test_guard_still_blocks_if_policy_rule_disappears(self):
        self.start()
        command(["ip", "-4", "rule", "del", "pref", str(PRIORITY)])
        command(["ip", "-6", "rule", "del", "pref", str(PRIORITY)])
        self.ping("198.18.0.10", "blocked")
        self.ping("2001:db8:100::10", "blocked")
        self.ping("198.18.0.20", "direct")

    def test_gateway_dns_interception(self):
        self.policy.update(mode="gateway", sites=["selected.test"])
        self.options.lan = ("clan",)
        self.start()
        for record, address in (("A", "198.18.0.10"), ("AAAA", "2001:db8:100::10")):
            result = command(["ip", "netns", "exec", LAN, "dig", "@203.0.113.53", "selected.test", record, "+short", "+time=2", "+tries=1"])
            self.assertIn(address, result.stdout)
            self.ping(address, "tunnel", lan=True)

    def test_missing_interface_and_existing_rules_are_rejected(self):
        command(["ip", "rule", "add", "pref", "12000", "lookup", "main"])
        try:
            with self.assertRaisesRegex(ValueError, "Existing policy routing"):
                self.start()
            self.assertIn("12000", command(["ip", "rule", "show"]).stdout)
        finally:
            command(["ip", "rule", "del", "pref", "12000"])
        self.policy["interface"] = "missing0"
        with self.assertRaisesRegex(ValueError, "Interface missing"):
            self.start()

    def test_second_instance_is_rejected_without_touching_first(self):
        self.start()
        second = Engine(self.policy, TMP / "second-instance", self.options)
        with self.assertRaises(BlockingIOError):
            second.start()
        self.ping("198.18.0.10", "tunnel")

    def test_explicit_management_bypass(self):
        self.options.bypass = ("198.18.0.10/32", "2001:db8:100::10/128")
        self.start()
        self.ping("198.18.0.10", "direct")
        self.ping("2001:db8:100::10", "direct")

    def test_partial_apply_failure_rolls_back(self):
        real = command
        def fail(args, **kwargs):
            if args[:3] == ["nft", "-f", "-"]:
                raise RuntimeError("Injected nft commit failure")
            return real(args, **kwargs)
        with patch("kefir.linux.command", side_effect=fail):
            with self.assertRaisesRegex(RuntimeError, "Injected"):
                self.start()
        self.ping("198.18.0.10", "direct")

    def test_unreachable_peer_fail_open_then_recover(self):
        self.policy["on_disconnect"] = "direct"
        self.start()
        args = ["ip", "netns", "exec", SERVER, "nft"]
        command(args + ["-f", "-"], text='''table inet outage {
          chain input { type filter hook input priority -10; policy accept;
            udp dport 51820 drop
          }
        }''')
        try:
            self.engine.reconcile()
            self.ping("198.18.0.10", "direct")
            self.ping("2001:db8:100::10", "direct")
        finally:
            command(args + ["delete", "table", "inet", "outage"])
        self.engine.reconcile()
        self.ping("198.18.0.10", "tunnel")

    def worker(self):
        path = TMP / (self._testMethodName + ".json")
        directory = TMP / (self._testMethodName + "-worker")
        write(path, self.policy)
        args = ["python3", "-m", "kefir", "--config", str(path), "run", "--experimental", "--managed-tunnel",
                "--runtime-dir", str(directory), "--dns-direct", "192.0.2.1", "--dns-vpn", "198.18.0.53",
                "--probe", "198.18.0.99", "--probe6", "2001:db8:100::99", "--interval", "1"]
        worker = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        def finish():
            if worker.poll() is None:
                worker.terminate()
                worker.wait(timeout=10)
            worker.stdout.close()
            if (directory / "journal.json").exists():
                recover(directory)
        self.addCleanup(finish)
        self.assertTrue(select.select([worker.stdout], [], [], 10)[0], "Worker did not report startup")
        line = worker.stdout.readline()
        self.assertIn("routing active", line)
        return worker, directory

    def test_foreground_stop_restores_network(self):
        worker, directory = self.worker()
        self.ping("198.18.0.10", "tunnel")
        worker.terminate()
        self.assertEqual(worker.wait(timeout=10), 0)
        self.assertFalse((directory / "journal.json").exists())
        self.ping("198.18.0.10", "direct")

    def test_crash_recovery_preserves_fail_closed_until_recovered(self):
        worker, directory = self.worker()
        worker.kill()
        worker.wait(timeout=5)
        command(["ip", "link", "set", "wg0", "down"])
        self.ping("198.18.0.10", "blocked")
        self.ping("2001:db8:100::10", "blocked")
        recover(directory)
        self.assertFalse((directory / "journal.json").exists())
        self.ping("198.18.0.10", "direct")

    def test_dns_failure_keeps_fail_closed_policy(self):
        worker, directory = self.worker()
        state = json.loads((directory / "journal.json").read_text())
        os.kill(state["dns_pid"], 15)
        self.assertNotEqual(worker.wait(timeout=10), 0)
        self.ping("198.18.0.10", "blocked")
        self.ping("2001:db8:100::10", "blocked")
        self.assertTrue((directory / "journal.json").exists())
        recover(directory)


if __name__ == "__main__":
    unittest.main(verbosity=2)
