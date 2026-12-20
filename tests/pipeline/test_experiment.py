import difflib
import hashlib
import tempfile
import unittest
import uuid
from unittest.mock import patch
from pathlib import Path

from database.store import Store
from immune import Case
from pipeline import crossover, observe, prepare


SOURCE = "def add():\n    return 0 + 4\n"


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "store.db"
        self.store = Store(self.db)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_provenance_and_comparison_survive_restart(self):
        result = prepare(self.store, "run", "repo", "commit", {"a.py": SOURCE})
        baseline, candidate = result["baselines"][0], result["candidates"][0]
        self.assertEqual(candidate["parents"], [baseline["id"]])
        from backend.server import read_variants
        self.assertEqual(len(read_variants(self.db, "run")["variants"]), 2)
        self.assertEqual(self.store.connection.execute("SELECT child_id, parent_id FROM variant_parents").fetchall(),
                         [(candidate["id"], baseline["id"])])
        case = Case("one", {"args": []}, {"value": 4}, {"value": 5}, "fixture")
        outcome = observe(self.store, "run", candidate["id"], [case])
        self.assertEqual(outcome["status"], "mismatch")
        self.assertFalse(outcome["verified"] or outcome["eligible"])
        case.input["args"].append(1)
        self.store.close()
        self.store = Store(self.db)
        self.assertEqual(prepare(self.store, "run", "repo", "commit", {"a.py": SOURCE}), result)
        replay = Case("one", {"args": []}, {"value": 4}, {"value": 5}, "fixture")
        self.assertEqual(observe(self.store, "run", candidate["id"], [replay]), outcome)
        with self.assertRaises(ValueError):
            observe(self.store, "run", candidate["id"], [case])
        with self.assertRaises(ValueError):
            prepare(self.store, "run", "repo", "commit", {"a.py": SOURCE + "\n"})

    def test_matching_and_empty_are_not_verification(self):
        result = prepare(self.store, "run", "repo", "commit", {"a.py": "def f():\n return (0 + 2, 0 + 3)\n"})
        first, second = result["candidates"]
        match = observe(self.store, "run", first["id"], [Case("x", None, 2, 2, "supplied")])
        empty = observe(self.store, "run", second["id"], [])
        self.assertEqual(match["status"], "observations_match")
        self.assertEqual(empty["status"], "inconclusive")
        self.assertFalse(match["eligible"] or match["verified"] or empty["eligible"])

    def test_crossover_provenance_and_restart(self):
        source = "def f():\n return (0 + 2, 0 + 3)\n"
        prepared = prepare(self.store, "run", "repo", "commit", {"a.py": source})
        first, second = prepared["candidates"]
        child = crossover(self.store, "run", first["id"], second["id"])
        self.assertEqual(str(uuid.UUID(child["id"])), child["id"])
        self.assertEqual(child["parents"], [first["id"], second["id"]])
        self.assertEqual(child["generation"], 2)
        self.assertIn("return (2, 3)", child["source"])
        self.assertNotEqual(child["source"], first["source"])
        self.assertNotEqual(child["source"], second["source"])
        self.assertNotEqual(child["source"], source)
        self.assertFalse(child["verified"] or child["eligible"])
        edges = self.store.connection.execute(
            "SELECT parent_id FROM variant_parents WHERE child_id=? ORDER BY parent_id", (child["id"],)
        ).fetchall()
        self.assertEqual(edges, [(p,) for p in sorted(child["parents"])])
        self.store.close()
        self.store = Store(self.db)
        self.assertEqual(crossover(self.store, "run", first["id"], second["id"]), child)
        self.assertEqual(self.store.connection.execute("SELECT count(*) FROM variants").fetchone()[0], 4)
        reverse = crossover(self.store, "run", second["id"], first["id"])
        self.assertNotEqual(reverse["id"], child["id"])

    def test_three_way_merge_rejects_conflicts(self):
        from pipeline.experiment import _merge_edits
        with self.assertRaises(ValueError):
            _merge_edits("abc", "axc", "ayc")
        with self.assertRaises(ValueError):
            _merge_edits("abc", "abc", "axc")
        with self.assertRaises(ValueError):
            _merge_edits("abc", "axc", "axc")
        self.assertEqual(_merge_edits("abcdef", "aXcdef", "abcdYf"), "aXcdYf")

    def test_crossover_rejects_overlapping_edits_and_invalid_syntax(self):
        from mutations.strategies import Candidate
        baseline = "def f():\n return 1\n"
        def proposal(source):
            diff = "".join(difflib.unified_diff(baseline.splitlines(keepends=True),
                                                source.splitlines(keepends=True),
                                                fromfile="original", tofile="candidate"))
            return Candidate(source, "fixture", diff, hashlib.sha256(source.encode()).hexdigest())
        with patch("pipeline.experiment.generate_candidates", return_value=[
                proposal("def f():\n return 2\n"), proposal("def f():\n return 3\n")]):
            prepared = prepare(self.store, "run", "repo", "commit", {"a.py": baseline})
        first, second = [c["id"] for c in prepared["candidates"]]
        with self.assertRaisesRegex(ValueError, "overlapping"):
            crossover(self.store, "run", first, second)
        with patch("pipeline.experiment._merge_edits", return_value="def f(:\n"):
            with self.assertRaises(ValueError):
                crossover(self.store, "run", first, second)
        self.assertEqual(self.store.connection.execute("SELECT count(*) FROM variants").fetchone()[0], 3)

    def test_old_preparation_can_restore_baseline_checkpoint(self):
        source = "def f():\n return (0 + 2, 0 + 3)\n"
        prepared = prepare(self.store, "run", "repo", "commit", {"a.py": source})
        first, second = [c["id"] for c in prepared["candidates"]]
        self.store.connection.execute("DELETE FROM stages WHERE run_id=? AND stage_key=?",
                                      ("run", "pipeline.prepare.baseline_sources"))
        self.store.connection.commit()
        with self.assertRaisesRegex(ValueError, "baseline source unavailable"):
            crossover(self.store, "run", first, second)
        self.assertEqual(prepare(self.store, "run", "repo", "commit", {"a.py": source}), prepared)
        self.assertIn("(2, 3)", crossover(self.store, "run", first, second)["source"])

    def test_crossover_rejects_unrelated_and_conflicting_provenance(self):
        source = "def f():\n return (0 + 2, 0 + 3)\n"
        prepared = prepare(self.store, "run", "repo", "commit", {"a.py": source, "b.py": source})
        a = [c for c in prepared["candidates"] if c["path"] == "a.py"]
        b = [c for c in prepared["candidates"] if c["path"] == "b.py"]
        for left, right in ((a[0]["id"], b[0]["id"]), (a[0]["id"], a[0]["id"]),
                            (a[0]["id"], "missing")):
            with self.assertRaises(ValueError):
                crossover(self.store, "run", left, right)
        self.store.connection.execute("UPDATE variants SET patch='conflict' WHERE id=?", (a[0]["id"],))
        self.store.connection.commit()
        with self.assertRaises(ValueError):
            crossover(self.store, "run", a[0]["id"], a[1]["id"])

    def test_crossover_resumes_partial_write_and_detects_child_conflict(self):
        prepared = prepare(self.store, "run", "repo", "commit",
                           {"a.py": "def f():\n return (0 + 2, 0 + 3)\n"})
        first, second = [c["id"] for c in prepared["candidates"]]
        original = self.store.record_variant
        def interrupted(*args):
            original(*args)
            raise RuntimeError("interrupted after provenance")
        self.store.record_variant = interrupted
        with self.assertRaises(RuntimeError):
            crossover(self.store, "run", first, second)
        self.store.record_variant = original
        self.store.close()
        self.store = Store(self.db)
        child = crossover(self.store, "run", first, second)
        self.store.connection.execute("DELETE FROM variant_parents WHERE child_id=? AND parent_id=?",
                                      (child["id"], first))
        self.store.connection.commit()
        with self.assertRaises(ValueError):
            crossover(self.store, "run", first, second)

    def test_explicit_domain_is_checkpointed_and_conflicts_on_retry(self):
        source = 'def unique(values):\n    out = []\n    for value in values:\n        if value not in out:\n            out.append(value)\n    return out\n'
        result = prepare(self.store, 'domain-run', 'repo', 'commit', {'sample.py': source}, input_domain='json')
        self.assertEqual(result['input_domain'], 'json')
        self.assertTrue(any(c['strategy'] == 'ordered_unique_json' for c in result['candidates']))
        self.assertEqual(prepare(self.store, 'domain-run', 'repo', 'commit', {'sample.py': source}, input_domain='json'), result)
        with self.assertRaises(ValueError):
            prepare(self.store, 'domain-run', 'repo', 'commit', {'sample.py': source})
        with self.assertRaises(ValueError):
            prepare(self.store, 'invalid-run', 'repo', 'commit', {'sample.py': source}, input_domain='unsafe')

    def test_validation_and_limits(self):
        with self.assertRaises(ValueError):
            prepare(self.store, "run", "repo", "commit", {"a.py": SOURCE}, max_candidates=21)
        self.assertEqual(self.store.connection.execute("SELECT count(*) FROM runs").fetchone()[0], 0)
        result = prepare(self.store, "run", "repo", "commit", {"a.py": SOURCE})
        candidate = result["candidates"][0]["id"]
        with self.assertRaises(ValueError):
            observe(self.store, "run", candidate, [Case("x", None, float("nan"), 1, "e")])
        self.assertIsNone(self.store.stage_result("run", "pipeline.observation." + candidate + ".input"))
        with self.assertRaises(ValueError):
            observe(self.store, "run", "unknown", [])

    def test_resume_after_partial_provenance(self):
        original = self.store.record_variant
        calls = []
        def interrupted(*args):
            calls.append(args)
            if len(calls) == 2:
                raise RuntimeError("interrupted")
            return original(*args)
        self.store.record_variant = interrupted
        with self.assertRaises(RuntimeError):
            prepare(self.store, "run", "repo", "commit", {"a.py": SOURCE})
        self.store.record_variant = original
        result = prepare(self.store, "run", "repo", "commit", {"a.py": SOURCE})
        self.assertEqual(len(result["candidates"]), 1)
        self.assertEqual(self.store.connection.execute("SELECT count(*) FROM variants").fetchone()[0], 2)


if __name__ == "__main__":
    unittest.main()
