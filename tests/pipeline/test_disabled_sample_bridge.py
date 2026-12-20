"""The incomplete Omega bridge must fail closed before consuming execution input."""
import subprocess
import sys
import unittest
from pathlib import Path


class DisabledBridgeTests(unittest.TestCase):
    def test_bridge_exits_without_executing_a_batch(self):
        bridge = Path(__file__).resolve().parents[2] / 'apps/orchestrator/src/sample_batch_bridge.py'
        result = subprocess.run([sys.executable, '-I', str(bridge)], input='{}',
                                text=True, capture_output=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, '')
        self.assertEqual(result.stderr.strip(), 'Sample batch failed')
