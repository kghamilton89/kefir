import importlib.util
from pathlib import Path
import unittest

spec=importlib.util.spec_from_file_location('scan_summary',Path(__file__).resolve().parents[1]/'tools/publish_scan_summary.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)


def manifest():
    return dict(source_commit='a'*40,finished_at='2026-12-05T00:00:00+00:00',automated_checks_passed=True,
                tools={'bandit':'1'},clamav_version='ClamAV 1/test',
                artifacts={'/private/user/build/package.whl':'b'*64},
                checks={'bandit':dict(passed=True,blocking_findings=0,total_findings=42,scan_errors=[],exit_code=1),
                        'pip_audit':dict(passed=True,exit_code=0,runtime_requirements=[]),
                        'clamav':dict(passed=True,exit_code=0)})


class ScanSummaryTests(unittest.TestCase):
    def test_summary_is_sanitized_and_commit_specific(self):
        result=module.summary(manifest())
        self.assertTrue(result['automated_checks_passed'])
        self.assertNotIn('/private',repr(result))
        self.assertEqual(result['scanned_commit'],'a'*40)
        self.assertEqual(result['bandit']['total_findings'],42)

    def test_nonzero_scanner_failure_never_generates_green_result(self):
        data=manifest();data['checks']['clamav']['exit_code']=2
        self.assertFalse(module.summary(data)['automated_checks_passed'])

    def test_blocking_finding_cannot_be_hidden_by_pass_boolean(self):
        data=manifest();data['checks']['bandit']['blocking_findings']=1
        self.assertFalse(module.summary(data)['automated_checks_passed'])

    def test_commit_and_artifact_identity_are_required(self):
        for edit in ({'source_commit':'latest'},{'artifacts':{}}):
            with self.assertRaises(ValueError):module.summary(manifest()|edit)
