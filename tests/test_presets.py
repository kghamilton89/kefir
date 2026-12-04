import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from kefir import config, presets
from kefir.cli import main
from kefir.plan import build


def policy():
    return dict(schema=1, mode="device", interface="awg0", routing="listed-vpn",
                subdomains=True, on_disconnect="block", autostart=True, sites=[])


class CatalogTests(unittest.TestCase):
    def test_every_profile_has_valid_data_and_context(self):
        self.assertEqual(len(presets.catalog()), 16)
        for item in presets.catalog():
            with self.subTest(country=item["code"]):
                self.assertTrue(item["context"])
                self.assertTrue(item["sources"])
                self.assertTrue(item["evidence_period"])
                self.assertEqual(item["domains"], sorted(set(item["domains"])))
                for domain in item["domains"]:
                    self.assertEqual(config.target(domain), domain)
                    self.assertNotIn("/", domain)
                if item["code"] != "kp":
                    self.assertTrue(item["domains"])
                    config.validate(presets.attach(policy(), item["code"]))

    def test_aliases(self):
        for alias, code in (("USA", "us"), ("UK", "gb"), ("Türkiye", "tr"),
                            ("turkiye", "tr"), ("Turkey", "tr"), ("Russia", "ru"),
                            ("china", "cn"), ("Iran", "ir"), ("DPRK", "kp")):
            self.assertEqual(presets.resolve(alias), code)

    def test_north_korea_is_honest_about_connectivity(self):
        item = presets.get("kp")
        self.assertEqual(item["kind"], "connectivity-advisory")
        self.assertEqual(item["domains"], [])
        with self.assertRaisesRegex(ValueError, "information-only"):
            presets.attach(policy(), "kp")

    def test_privacy_profiles_do_not_claim_service_blocks(self):
        for code in ("us", "gb", "fr"):
            self.assertEqual(presets.get(code)["kind"], "privacy-starter")

    def test_source_catalog_mutation_cannot_change_saved_snapshot(self):
        saved = presets.attach(policy(), "ru")
        before = presets.effective_sites(saved)
        with patch.dict(presets.SERVICES, {"youtube": ("YouTube", ["different.example"])}):
            self.assertEqual(presets.effective_sites(saved), before)
            self.assertNotEqual(presets.get("ru")["domains"], before)

    def test_attachment_is_not_in_place(self):
        original = policy()
        presets.attach(original, "ru")
        self.assertNotIn("presets", original)


class PresetCLITests(unittest.TestCase):
    def setUp(self):
        detection = patch('kefir.cli.inspect', return_value=dict(system='Linux', interfaces=['awg0'], tunnel_candidates=['awg0'], tools={}))
        detection.start()
        self.addCleanup(detection.stop)
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "policy.json"
        config.write(self.path, policy())

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(["--config", str(self.path), *args])
        return code, out.getvalue(), err.getvalue()

    def test_browse_does_not_need_config_or_network(self):
        self.path.unlink()
        with patch("urllib.request.urlopen", side_effect=AssertionError("No network expected")):
            self.assertEqual(self.cli("preset", "list")[0], 0)
            code, out, _ = self.cli("preset", "show", "china")
            self.assertEqual(code, 0)
            self.assertIn("YouTube:", out)
            self.assertNotIn("Sources:", out)
            self.assertNotIn("freedomhouse.org", out)
            self.assertIn("googlevideo.com", out)
        self.assertFalse(self.path.exists())

    def test_add_and_remove_preserve_manual_entries(self):
        self.cli("add", "youtube.com", "personal.example")
        self.assertEqual(self.cli("preset", "add", "ru", "--yes")[0], 0)
        saved = config.read(self.path)
        self.assertIn("signal.org", presets.effective_sites(saved))
        self.assertEqual(saved["sites"], ["personal.example", "youtube.com"])
        self.assertEqual(self.cli("preset", "remove", "ru", "--yes")[0], 0)
        self.assertEqual(presets.effective_sites(config.read(self.path)), ["personal.example", "youtube.com"])

    def test_overlap_survives_removal_of_one_preset(self):
        self.cli("preset", "add", "ru", "--yes")
        self.cli("preset", "add", "cn", "--yes")
        self.cli("preset", "remove", "ru", "--yes")
        self.assertIn("youtube.com", presets.effective_sites(config.read(self.path)))
        self.assertNotIn("meduza.io", presets.effective_sites(config.read(self.path)))

    def test_removed_site_stays_excluded_when_preset_readded(self):
        self.cli("preset", "add", "ru", "--yes")
        self.assertEqual(self.cli("remove", "youtube.com")[0], 0)
        self.cli("preset", "add", "ru", "--yes")
        saved = config.read(self.path)
        self.assertNotIn("youtube.com", presets.effective_sites(saved))
        self.assertIn("youtube.com", saved["preset_exclusions"])
        self.cli("add", "youtube.com")
        self.cli("preset", "remove", "ru", "--yes")
        self.assertIn("youtube.com", presets.effective_sites(config.read(self.path)))

    def test_decline_and_eof_leave_bytes_unchanged(self):
        before = self.path.read_bytes()
        with patch("builtins.input", return_value="n"):
            self.assertEqual(self.cli("preset", "add", "ru")[0], 0)
        self.assertEqual(self.path.read_bytes(), before)
        with patch("builtins.input", side_effect=EOFError):
            self.assertEqual(self.cli("preset", "add", "ru")[0], 130)
        self.assertEqual(self.path.read_bytes(), before)

    def test_policy_mismatch_never_inverts_preset(self):
        for key, value in (("routing", "listed-direct"), ("mode", "server"), ("subdomains", False)):
            data = policy()
            data[key] = value
            config.write(self.path, data)
            before = self.path.read_bytes()
            self.assertEqual(self.cli("preset", "add", "ru", "--yes")[0], 1)
            self.assertEqual(self.path.read_bytes(), before)

    def test_unknown_country_and_kp_do_not_write(self):
        before = self.path.read_bytes()
        for code in ("missing", "../ru", "kp"):
            self.assertEqual(self.cli("preset", "add", code, "--yes")[0], 1)
        self.assertEqual(self.path.read_bytes(), before)

    def test_plan_and_list_include_effective_entries(self):
        self.cli("preset", "add", "ru", "--yes")
        self.cli("remove", "youtube.com")
        code, output, _ = self.cli("plan")
        self.assertEqual(code, 0)
        plan = json.loads(output)
        self.assertIn("signal.org", plan["targets"]["domains"])
        self.assertNotIn("youtube.com", plan["targets"]["domains"])
        self.assertEqual(self.cli("list")[1].splitlines(), plan["targets"]["domains"])
        self.assertFalse(plan["applicable"])

    def test_setup_with_preset(self):
        self.path.unlink()
        with patch("builtins.input", side_effect=["device", "awg0", "y", "y", "y", "y", "y"]):
            self.assertEqual(self.cli("setup", "--preset", "China")[0], 0)
        self.assertIn("cn", config.read(self.path)["presets"])

    def test_setup_cannot_silently_drop_or_invert_presets(self):
        self.cli("preset", "add", "ru", "--yes")
        before = self.path.read_bytes()
        with patch("builtins.input", side_effect=["y", "device", "awg0", "n", "y", "y", "y"]):
            self.assertEqual(self.cli("setup")[0], 1)
        self.assertEqual(before, self.path.read_bytes())
        with patch("builtins.input", side_effect=["y", "gateway", "awg0", "y", "y", "y", "y", "y"]):
            self.assertEqual(self.cli("setup")[0], 0)
        self.assertIn("ru", config.read(self.path)["presets"])

    def test_cannot_pretend_to_remove_covered_subdomain(self):
        self.cli("preset", "add", "ru", "--yes")
        before = self.path.read_bytes()
        code, _, error = self.cli("remove", "www.youtube.com")
        self.assertEqual(code, 1)
        self.assertIn("covered by youtube.com", error)
        self.assertEqual(before, self.path.read_bytes())

    def test_corrupt_preset_snapshot_rejected(self):
        data = presets.attach(policy(), "ru")
        data["presets"]["ru"]["domains"] = "youtube.com"
        with self.assertRaises(ValueError):
            config.validate(data)

    def test_old_config_without_presets_still_works(self):
        self.assertEqual(config.read(self.path), policy())
        self.assertEqual(self.cli("add", "example.com")[0], 0)


if __name__ == "__main__":
    unittest.main()
