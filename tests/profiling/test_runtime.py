import unittest
from unittest.mock import patch

from engine import Observation
from profiling import PythonProfiler
from profiling.runtime import _HARNESS
from sandbox import SandboxError

IMAGE = 'python@sha256:' + 'a' * 64


class ProfilingTests(unittest.TestCase):
    def setUp(self):
        self.profiler = PythonProfiler(IMAGE, 'work')

    def test_fixed_harness_and_restricted_command(self):
        command = self.profiler._runner._command('test-container')
        self.assertEqual(command[-1], _HARNESS)
        for flag in ('--network=none', '--read-only', '--cap-drop=ALL',
                     '--pull=never', '--memory=256m', '--pids-limit=64'):
            self.assertIn(flag, command)
        self.assertIn('cProfile.Profile()', _HARNESS)
        self.assertIn('tracemalloc.start()', _HARNESS)
        self.assertNotIn('--privileged', command)
        self.assertNotIn('--volume', command)

    def test_convert_observations_and_forward_cases(self):
        entry = {'file': '<candidate>', 'line': 1, 'name': 'work', 'calls': 1,
                 'self_seconds': 0.01, 'cumulative_seconds': 0.02}
        observation = Observation({'peak_bytes': 1234, 'functions': [entry]}, 0.1)
        with patch.object(self.profiler._runner, 'run', return_value=[observation]) as run:
            reports = self.profiler.profile('source', [{'size': 5}])
        run.assert_called_once_with('source', [{'size': 5}])
        self.assertEqual(reports[0].peak_bytes, 1234)
        self.assertEqual(reports[0].functions[0], entry)
        self.assertEqual(reports[0].seconds, 0.1)

    def test_invalid_reports_are_rejected(self):
        invalid = [
            Observation({'peak_bytes': -1, 'functions': []}, 1),
            Observation({'peak_bytes': True, 'functions': []}, 1),
            Observation({'peak_bytes': 0, 'functions': [{}]}, 1),
            Observation({'peak_bytes': 0, 'functions': [{}] * 21}, 1),
            Observation({'peak_bytes': 0, 'functions': []}, float('nan')),
            Observation({'peak_bytes': 0, 'functions': [], 'extra': 1}, 1),
        ]
        for observation in invalid:
            with self.subTest(observation=observation), patch.object(self.profiler._runner, 'run', return_value=[observation]):
                with self.assertRaises(SandboxError):
                    self.profiler.profile('source', [1])

    def test_input_limits_without_docker(self):
        for cases in ([], list(range(101)), 'not cases'):
            with self.subTest(cases=cases), self.assertRaises(ValueError):
                self.profiler.profile('source', cases)
        with self.assertRaises(ValueError):
            self.profiler.profile('x' * (1024 * 1024), [1])
        with self.assertRaises(ValueError):
            self.profiler.profile('source', [float('nan')])

    def test_runner_errors_propagate(self):
        with patch.object(self.profiler._runner, 'run', side_effect=SandboxError('timeout')):
            with self.assertRaises(SandboxError):
                self.profiler.profile('source', [1])

    def test_image_and_endpoint_validation(self):
        with self.assertRaises(ValueError):
            PythonProfiler('python:latest', 'work')
        with self.assertRaises(ValueError):
            PythonProfiler(IMAGE, 'work', docker_host='tcp://example.com:2375')


if __name__ == '__main__':
    unittest.main()
