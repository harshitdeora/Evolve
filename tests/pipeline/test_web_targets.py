"""Website target contracts. These tests never execute repository code."""

import base64
import gzip
import hashlib
import unittest
from pathlib import Path

from pipeline import assets, totals
from pipeline.analysis import populations, predict
from pipeline.shift import IMAGE
from sandbox import DockerRunner

SOURCE = (
    Path(__file__).resolve().parents[2] / "demo-repositories/catalog/catalog.py"
).read_text()


class WebTargets(unittest.TestCase):
    def test_reductions(self):
        job = {"source": SOURCE, "path": "catalog.py"}
        self.assertEqual(totals.find(SOURCE)[0].name, "repeated_total")
        self.assertIsNone(
            totals.find(
                SOURCE.replace("result += sum(values)", "result += eval(values)")
            )
        )
        for index in range(5):
            result = totals.proposal(job, index)
            self.assertNotIn("matching_ids", result["body"])
            self.assertIn("matching_ids", result["updated"])
        job["expression"] = "open('file')"
        with self.assertRaises(ValueError):
            totals.proposal(job, 3)

    def test_unary_reduction(self):
        source = "def add(xs):\n    acc = 0\n    for x in xs:\n        acc += x\n    return acc\n"
        self.assertEqual(totals.find(source)[1], ["xs"])
        self.assertIn(
            "sum(xs)", totals.proposal({"source": source, "path": "sum.py"}, 1)["body"]
        )

    def test_islands_reject_bad_evidence(self):
        rows = [
            {"strategy": str(i), "samples": [{"us": 9 - i, "peak": 10 + i, "mad": 1}]}
            for i in range(5)
        ]
        rows[4]["failure"] = {"input": [1]}
        reports = populations(rows)
        self.assertEqual(reports[0]["best"], "3")
        self.assertEqual(reports[1]["best"], "0")
        self.assertTrue(all(len(row["transfers"]) == 2 for row in reports))

    def test_prediction_is_withheld_on_bad_holdout(self):
        samples = [{"size": i, "us": i * i} for i in (1, 2, 4)]
        self.assertEqual(predict(samples)["projection"], 64)
        samples[-1]["us"] = 100
        self.assertIsNone(predict(samples)["projection"])
        self.assertIsNone(predict([]))

    def test_docker_limits_cannot_be_raised(self):
        args = DockerRunner(IMAGE, "probe", cpu=0.5, ram=128)._command("sample")
        for flag in (
            "--cpus=0.5",
            "--memory=128m",
            "--memory-swap=128m",
            "--network=none",
            "--read-only",
        ):
            self.assertIn(flag, args)
        for invalid in ({"cpu": 2}, {"ram": 512}, {"cpu": True}):
            with self.assertRaises(ValueError):
                DockerRunner(IMAGE, "probe", **invalid)

    def test_artifact_integrity(self):
        data = b"plain bytes\n" * 200
        encoded = gzip.compress(data)
        job = {
            "kind": "asset",
            "generations": 1,
            "source": base64.b64encode(data).decode(),
            "rows": [],
        }
        for name, level, buffer in assets.CONFIGS[:4]:
            job["rows"].append(
                {
                    "strategy": name,
                    "level": level,
                    "buffer": buffer,
                    "tests": 1,
                    "diff": "",
                    "encoded": base64.b64encode(encoded).decode(),
                    "sha256": hashlib.sha256(encoded).hexdigest(),
                    "samples": [{"packed": len(encoded)}],
                }
            )
        self.assertEqual(assets.validate(job)[0][-1], len(data))
        job["rows"][0]["diff"] = "unexpected"
        with self.assertRaises(ValueError):
            assets.validate(job)
        job["rows"][0]["diff"] = ""
        job["source"] = base64.b64encode(b"other").decode()
        with self.assertRaises(ValueError):
            assets.validate(job)

    def test_compact_patch_preserves_missing_newline(self):
        job = {
            "kind": "compact",
            "edits": ['{"a":1}'],
            "source": '{"a": 1}',
            "strategies": ["Compact"],
            "path": "data.json",
        }
        diff = assets.representation(job, 0)[-1]
        self.assertEqual(diff.count(r"\ No newline at end of file"), 2)
        self.assertIn("@@ -1,1 +1,1 @@", diff)
