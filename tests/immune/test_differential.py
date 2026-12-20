import tempfile
import unittest
from pathlib import Path

from database.store import Store
from immune import Case, compare
from immune.differential import MAX_CASES, MAX_DEPTH, MAX_NODES, MAX_TEXT
from learning import ImmuneMemory


class DifferentialTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "memory.db"
        self.store = Store(self.path)
        self.memory = ImmuneMemory(self.store, "repo", "function", "baseline")

    def tearDown(self):
        self.store.close()
        self.directory.cleanup()

    def test_json_semantics_and_error_values(self):
        cases = [
            Case("order", {}, {"a": [1, None], "b": True}, {"b": True, "a": [1, None]}, "ref:1"),
            Case("bool", [], True, 1, "ref:2"),
            Case("number", None, 1, 1.0, "ref:3"),
            Case("zero", 0, 0.0, -0.0, "ref:4"),
            Case("array", {}, [1, 2], [2, 1], "ref:5"),
            Case("error", "x", {"kind": "error", "type": "ValueError"},
                 {"kind": "return", "value": None}, "ref:6"),
            Case("same-error", None, {"error": "bad"}, {"error": "bad"}, "ref:7"),
        ]
        result = compare(cases, self.memory)
        self.assertEqual((result.total, result.matched, result.newly_recorded), (7, 2, 5))
        self.assertEqual(result.mismatched_ids, ("bool", "number", "zero", "array", "error"))
        self.assertEqual(len(self.memory.recall()), 5)
        self.assertEqual(compare([], self.memory).total, 0)

    def test_restart_recall_and_idempotent_reuse(self):
        case = Case("id", {"input": [1]}, {"error": "x"}, {"error": "y"}, "evidence:run")
        self.assertEqual(compare([case], self.memory).newly_recorded, 1)
        case.input["input"].append(2)
        self.store.close()
        self.store = Store(self.path)
        self.memory = ImmuneMemory(self.store, "repo", "function", "baseline")
        record = self.memory.recall()[0]
        self.assertEqual(record["input"], {"input": [1]})
        self.assertEqual(record["expected"], {"error": "x"})
        self.assertEqual(record["observed"], {"error": "y"})
        self.assertEqual(record["evidence"], "evidence:run")
        same = Case("id", {"input": [1]}, {"error": "x"}, {"error": "y"}, "evidence:run")
        self.assertEqual(compare([same], self.memory).newly_recorded, 0)
        with self.assertRaises(ValueError):
            compare([Case("id", {}, 1, 2, "other")], self.memory)
        self.assertEqual(ImmuneMemory(self.store, "repo", "function", "other").recall(), [])

    def test_invalid_or_unbounded_data_rejected_before_writes(self):
        good = Case("good", {}, 1, 2, "ref")
        cyclic = []
        cyclic.append(cyclic)
        deep = 0
        for _ in range(MAX_DEPTH + 1):
            deep = [deep]
        bad_values = [float("nan"), float("inf"), {1: 2}, (1,), cyclic, deep,
                      [None] * MAX_NODES, "x" * (MAX_TEXT + 1), 1 << 4096]
        for value in bad_values:
            with self.subTest(value_type=type(value).__name__):
                with self.assertRaises(ValueError):
                    compare([good, Case("bad", {}, value, 0, "ref")], self.memory)
                self.assertEqual(self.memory.recall(), [])
        for cases in ([good] * (MAX_CASES + 1), [good, good],
                      [Case("", {}, 1, 2, "ref")], [Case("id", {}, 1, 2, "")]):
            with self.assertRaises(ValueError):
                compare(cases, self.memory)
        self.assertEqual(self.memory.recall(), [])


if __name__ == "__main__":
    unittest.main()
