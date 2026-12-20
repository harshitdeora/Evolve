"""Opt-in smoke tests, not evidence of an adversary-resistant profiler."""
import os
import unittest

from profiling import PythonProfiler
from sandbox import SandboxError


@unittest.skipUnless(os.environ.get('EVOLVE_DOCKER_IMAGE'), 'requires explicitly provisioned Docker image')
class RealDockerProfilingTests(unittest.TestCase):
    def profiler(self, function='work', timeout=30):
        return PythonProfiler(os.environ['EVOLVE_DOCKER_IMAGE'], function, timeout,
                              docker_host=os.environ.get('EVOLVE_DOCKER_HOST'))

    def test_actual_profile_and_multiple_cases(self):
        reports = self.profiler().profile('''
def work(n):
    data = [i * i for i in range(n)]
    return sum(data)
''', [1000, 2000])
        self.assertEqual(len(reports), 2)
        for report in reports:
            self.assertGreater(report.peak_bytes, 0)
            self.assertGreater(report.seconds, 0)
            self.assertTrue(any(entry['name'] == 'work' for entry in report.functions))

    def test_timeout(self):
        with self.assertRaises(SandboxError):
            self.profiler(timeout=3).profile('def work(x):\n    while True: pass\n', [1])

    def test_output_flood_rejected(self):
        with self.assertRaises(SandboxError):
            self.profiler().profile("def work(x):\n    print('x' * 2000000)\n", [1])


if __name__ == '__main__':
    unittest.main()
