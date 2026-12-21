import unittest

from scripts.check_main_gate import require_gate


class QualityGateTests(unittest.TestCase):
    def test_wait_for_matching_revision(self):
        results = iter([
            {"analyses": [{"revision": "old", "key": "stale"}]},
            {"analyses": [{"revision": "new", "key": "correct"}]},
            {"projectStatus": {"status": "OK"}},
        ])

        def read(endpoint, **params):
            if endpoint == "qualitygates/project_status":
                self.assertEqual(params, {"analysisId": "correct"})
            return next(results)

        require_gate("new", read, lambda _: None)

    def test_missing_or_failing_analysis_cannot_pass(self):
        with self.assertRaises(TimeoutError):
            require_gate("new", lambda *a, **kw: {"analyses": []}, lambda _: None)
        for status in ("ERROR", "NONE", "WARN"):
            results = iter([
                {"analyses": [{"revision": "new", "key": "failed"}]},
                {"projectStatus": {"status": status}},
            ])
            with self.assertRaises(RuntimeError):
                require_gate("new", lambda *a, **kw: next(results))
