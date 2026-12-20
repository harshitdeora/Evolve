import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from database.store import Store
from learning import ImmuneMemory, StrategyLearning


class LearningTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "learning.db"
        self.store = Store(self.path)

    def tearDown(self):
        self.store.close()
        self.directory.cleanup()

    def restart(self):
        self.store.close()
        self.store = Store(self.path)

    def test_strategy_persists_observations_and_cost_changes_selection(self):
        learner = StrategyLearning(self.store, "repo", "f", "base", exploration=0)
        self.assertEqual(learner.select(["expensive", "cheap"]), "expensive")
        self.assertTrue(learner.record("1", "expensive", verified=True, improved=True, cost=9))
        self.assertEqual(learner.select(["expensive", "cheap"]), "cheap")
        learner.record("2", "cheap", verified=True, improved=True, cost=1)
        self.restart()
        learner = StrategyLearning(self.store, "repo", "f", "base", exploration=0)
        self.assertEqual(learner.select(["expensive", "cheap"]), "cheap")
        self.assertFalse(learner.record("2", "cheap", verified=True, improved=True, cost=1))
        with self.assertRaises(ValueError):
            learner.record("2", "cheap", verified=True, improved=True, cost=0)
        learner.record("3", "cheap", verified=False, improved=False, cost=0)
        self.assertEqual(learner.select(["expensive", "cheap"]), "cheap")
        for repo, target, baseline in [("other", "f", "base"), ("repo", "g", "base"), ("repo", "f", "new")]:
            self.assertEqual(StrategyLearning(self.store, repo, target, baseline).select(["expensive", "cheap"]), "expensive")

    def test_ucb_explores_less_sampled_arm(self):
        learner = StrategyLearning(self.store, "repo", "f", "base")
        for i in range(10):
            learner.record(str(i), "a", verified=True, improved=True, cost=0)
        learner.record("b", "b", verified=True, improved=True, cost=0)
        self.assertEqual(learner.select(["a", "b"]), "b")

    def test_immune_persistence_scoping_and_idempotence(self):
        memory = ImmuneMemory(self.store, "repo", "f", "base")
        self.assertTrue(memory.remember("case", {"x": [1, 2]}, 3, 4, evidence="run:1"))
        self.restart()
        memory = ImmuneMemory(self.store, "repo", "f", "base")
        self.assertEqual(memory.recall()[0]["input"], {"x": [1, 2]})
        self.assertFalse(memory.remember("case", {"x": [1, 2]}, 3, 4, evidence="run:1"))
        with self.assertRaises(ValueError):
            memory.remember("case", {"x": [1, 2]}, 3, 5, evidence="run:1")
        for repo, target, baseline in [("other", "f", "base"), ("repo", "g", "base"), ("repo", "f", "new")]:
            self.assertEqual(ImmuneMemory(self.store, repo, target, baseline).recall(), [])

    def test_concurrent_cooperative_writers_do_not_overwrite_learning_records(self):
        for kind, same in (("strategy", True), ("strategy", False), ("immune", True), ("immune", False)):
            with self.subTest(kind=kind, same=same):
                barrier = threading.Barrier(2)
                scope = kind + str(same)
                def write(index):
                    store = Store(self.path)
                    try:
                        original = store.remember_once
                        def synchronized(*args):
                            barrier.wait(timeout=10)
                            return original(*args)
                        store.remember_once = synchronized
                        try:
                            if kind == "strategy":
                                learner = StrategyLearning(store, "repo", scope, "base")
                                value = learner.record("event", "a", verified=True, improved=True,
                                                       cost=1 if same else index + 1)
                            else:
                                memory = ImmuneMemory(store, "repo", scope, "base")
                                value = memory.remember("case", 1, 2, 3 if same else index + 3,
                                                        evidence="reference")
                            return value
                        except ValueError:
                            return "conflict"
                    finally:
                        store.close()
                with ThreadPoolExecutor(max_workers=2) as pool:
                    outcomes = list(pool.map(write, (0, 1)))
                self.assertEqual(outcomes.count(True), 1)
                self.assertEqual(outcomes.count(False if same else "conflict"), 1)
                if kind == "strategy":
                    records = StrategyLearning(self.store, "repo", scope, "base")._observations()
                else:
                    records = ImmuneMemory(self.store, "repo", scope, "base").recall()
                self.assertEqual(len(records), 1)

    def test_invalid_inputs_and_persisted_schemas_are_rejected(self):
        learner = StrategyLearning(self.store, "repo", "f", "base")
        for cost in [-1, float("nan"), float("inf"), True, 10 ** 1000]:
            with self.assertRaises(ValueError):
                learner.record("e", "a", verified=True, improved=True, cost=cost)
        with self.assertRaises(ValueError):
            learner.record("e", "a", verified=False, improved=True, cost=1)
        with self.assertRaises(ValueError):
            learner.select(["a", "a"])
        memory = ImmuneMemory(self.store, "repo", "f", "base")
        with self.assertRaises(ValueError):
            memory.remember("c", {}, 1, 1, evidence="source")
        with self.assertRaises(ValueError):
            memory.remember("c", {1: 2}, 1, 2, evidence="source")
        self.store.remember("repo", "immune", "bad", {"kind": "counterexample", "version": 1, "target": "f", "baseline": "base"})
        with self.assertRaises(ValueError):
            memory.recall()
        self.store.remember("repo", "strategy", "bad", {"kind": "strategy_outcome", "version": 2})
        with self.assertRaises(ValueError):
            learner.select(["a"])


if __name__ == "__main__":
    unittest.main()
