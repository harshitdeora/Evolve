import difflib
import hashlib
import itertools
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from database.store import Store
from mutations.strategies import Candidate
import pipeline


SOURCE = "def f():\n    return (10, 20)\n"


def proposals(source):
    # The first two edit the same site; each can combine with the third.
    variants = [source.replace("10", "11"), source.replace("10", "12"),
                source.replace("20", "21")]
    return [Candidate(text, "fixture", "".join(difflib.unified_diff(
        source.splitlines(keepends=True), text.splitlines(keepends=True),
        fromfile="original", tofile="candidate")),
        hashlib.sha256(text.encode()).hexdigest()) for text in variants]


class EvolutionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "store.db"
        self.store = Store(self.db)
        self.generator = patch("pipeline.experiment.generate_candidates",
                               side_effect=lambda source, **kwargs: proposals(source)[:kwargs["max_candidates"]])
        self.generator.start()

    def tearDown(self):
        self.generator.stop()
        self.store.close()
        self.tmp.cleanup()

    def evolve(self, sources=None, **kwargs):
        if sources is None:
            sources = {"a.py": SOURCE}
        return pipeline.prepare_evolution(self.store, "run", "repo", "commit", sources, **kwargs)

    def restart(self):
        self.store.close()
        self.store = Store(self.db)

    def test_order_pair_filter_mixed_outcomes_and_restart(self):
        sources = {"a.py": SOURCE, "b.py": SOURCE}
        result = self.evolve(sources)
        candidates = result["prepared"]["candidates"]
        self.assertEqual(len(candidates), 6)
        expected = [[a["id"], b["id"]] for a, b in itertools.combinations(candidates, 2)
                    if a["id"] != b["id"] and a["generation"] == b["generation"] == 1
                    and a["path"] == b["path"] and a["parents"] == b["parents"]]
        attempts = result["attempts"]
        self.assertEqual([a["parents"] for a in attempts], expected)
        self.assertEqual(result["stop_reason"], "exhausted")
        self.assertEqual([a["status"] for a in attempts].count("incompatible"), 2)
        self.assertEqual([a["status"] for a in attempts].count("prepared"), 4)
        for attempt in attempts:
            if attempt["status"] == "incompatible":
                self.assertNotIn("child", attempt)
            else:
                child = attempt["child"]
                self.assertEqual(child["parents"], attempt["parents"])
                self.assertEqual(child["generation"], 2)
                self.assertEqual(child["strategy"], "crossover")
                self.assertFalse(child["verified"] or child["eligible"])
        count = self.store.connection.execute("SELECT count(*) FROM variants").fetchone()[0]
        self.restart()
        self.assertEqual(self.evolve(sources), result)
        self.assertEqual(self.store.connection.execute("SELECT count(*) FROM variants").fetchone()[0], count)

    def test_bound_counts_incompatible_attempts_and_equal_bound_is_exhausted(self):
        result = self.evolve(max_pairs=1)
        self.assertEqual(len(result["attempts"]), 1)
        self.assertEqual(result["attempts"][0]["status"], "incompatible")
        self.assertEqual(result["stop_reason"], "pair_limit")
        with self.assertRaises(ValueError):
            self.evolve(max_pairs=3)

        self.restart()
        exact = pipeline.prepare_evolution(self.store, "other", "repo", "commit",
                                           {"a.py": SOURCE}, max_pairs=3)
        self.assertEqual(len(exact["attempts"]), 3)
        self.assertEqual(exact["stop_reason"], "exhausted")

    def test_twenty_pair_ceiling(self):
        source = "def f():\n    return (10, 20, 30, 40, 50, 60, 70)\n"
        texts = [source.replace(str(n), str(n + 1)) for n in range(10, 71, 10)]
        generated = [Candidate(text, "fixture", "".join(difflib.unified_diff(
            source.splitlines(keepends=True), text.splitlines(keepends=True),
            fromfile="original", tofile="candidate")),
            hashlib.sha256(text.encode()).hexdigest()) for text in texts]
        with patch("pipeline.experiment.generate_candidates", return_value=generated):
            result = self.evolve({"a.py": source}, max_pairs=20)
        self.assertEqual(len(result["attempts"]), 20)
        self.assertEqual(result["stop_reason"], "pair_limit")
        self.assertEqual(len({tuple(a["parents"]) for a in result["attempts"]}), 20)

    def test_invalid_pair_limits_do_not_create_run(self):
        for limit in (0, -1, 21, True, 1.5, "2", None):
            with self.subTest(limit=limit):
                with self.assertRaises(ValueError):
                    self.evolve(max_pairs=limit)
                self.assertEqual(self.store.connection.execute("SELECT count(*) FROM runs").fetchone()[0], 0)

    def test_no_candidates_or_single_candidate(self):
        for run_id, count in (("empty", 0), ("single", 1)):
            with self.subTest(count=count), patch("pipeline.experiment.generate_candidates",
                                                  return_value=proposals(SOURCE)[:count]):
                result = pipeline.prepare_evolution(self.store, run_id, "repo", "commit", {"a.py": SOURCE})
                self.assertEqual(len(result["prepared"]["candidates"]), count)
                self.assertEqual(result["attempts"], [])
                self.assertEqual(result["stop_reason"], "exhausted")

    def test_interruption_after_child_provenance_reconciles(self):
        original = self.store.record_variant
        interrupted = []

        def fail_after_write(*args, **kwargs):
            original(*args, **kwargs)
            if args[2] == 2 and not interrupted:
                interrupted.append(args[1])
                raise RuntimeError("interrupted after child provenance")

        self.store.record_variant = fail_after_write
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            self.evolve()
        self.assertEqual(len(interrupted), 1)
        self.restart()
        result = self.evolve()
        children = [a["child"]["id"] for a in result["attempts"] if a["status"] == "prepared"]
        self.assertIn(interrupted[0], children)
        self.assertEqual(self.store.connection.execute(
            "SELECT count(*) FROM variants WHERE generation=2").fetchone()[0], len(children))
        self.restart()
        self.assertEqual(self.evolve(), result)

    def test_corrupt_child_provenance_is_not_an_incompatible_pair(self):
        result = self.evolve()
        child = next(a["child"] for a in result["attempts"] if a["status"] == "prepared")
        self.store.connection.execute("UPDATE variants SET patch='corrupt' WHERE id=?", (child["id"],))
        self.store.connection.commit()
        self.restart()
        with self.assertRaises(ValueError):
            self.evolve()

    def test_changed_inputs_and_corrupt_provenance_fail_closed(self):
        result = self.evolve()
        with self.assertRaises(ValueError):
            self.evolve({"a.py": SOURCE + "\n"})
        with self.assertRaises(ValueError):
            self.evolve(max_pairs=2)
        candidate = result["prepared"]["candidates"][0]["id"]
        self.store.connection.execute("UPDATE variants SET patch='corrupt' WHERE id=?", (candidate,))
        self.store.connection.commit()
        self.restart()
        with self.assertRaises(ValueError):
            self.evolve()


if __name__ == "__main__":
    unittest.main()
