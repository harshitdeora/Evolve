import os
import unittest
from unittest.mock import patch

from benchmarks.container_bench import run_comparison
from sandbox import SandboxError


IMAGE = 'python@sha256:' + 'a' * 64
BASELINE = 'def f(x): return x'
CANDIDATE = 'def f(x): return x + 1'


def run(**kwargs):
    options = dict(image=IMAGE, function='f', warmups=1, samples=5)
    options.update(kwargs)
    return run_comparison(BASELINE, CANDIDATE, [[1]], **options)


class ContainerBenchmarkTests(unittest.TestCase):
    def test_interleaving_warmups_parent_clock_and_fresh_inputs(self):
        calls = []

        def execute(source, inputs):
            calls.append((source, inputs[0][:]))
            inputs[0].append('mutated')
            # Deliberately misleading candidate-controlled timing.
            return [{'seconds': 999999}]

        # Pair 0 is warmup; baseline takes 2s, candidate 1s thereafter.
        ticks = iter([0, 2, 2, 3, 3, 4, 4, 6, 6, 8, 8, 9,
                      9, 10, 10, 12, 12, 14, 14, 15, 15, 16, 16, 18])
        with patch('benchmarks.container_bench.DockerRunner') as factory, \
             patch('benchmarks.container_bench.time.monotonic_ns', side_effect=lambda: next(ticks) * 10**9):
            factory.return_value.run.side_effect = execute
            result = run()
        self.assertEqual([source for source, _ in calls],
                         [BASELINE, CANDIDATE, CANDIDATE, BASELINE] * 3)
        self.assertTrue(all(value == [1] for _, value in calls))
        self.assertEqual(result.baseline.warmups, (2.0,))
        self.assertEqual(result.candidate.warmups, (1.0,))
        self.assertEqual(result.baseline.samples, (2.0,) * 5)
        self.assertEqual(result.candidate.samples, (1.0,) * 5)
        self.assertEqual(result.comparison.status, 'improvement')
        self.assertEqual(result.baseline.workload, result.candidate.workload)
        self.assertNotEqual(result.baseline_source_sha256, result.candidate_source_sha256)
        factory.assert_called_once_with(IMAGE, 'f', 10.0, docker_host=None)

    def test_explicit_executable_is_forwarded_and_recorded(self):
        executable = '/trusted/docker'
        with patch('benchmarks.container_bench.DockerRunner') as factory:
            result = run(docker_executable=executable)
        factory.assert_called_once_with(IMAGE, 'f', 10.0, docker_host=None,
                                        docker_executable=executable)
        self.assertEqual(result.docker_executable, executable)
        self.assertIn(executable, result.baseline.environment)
        self.assertEqual(result.baseline.environment, result.candidate.environment)

    def test_invalid_configuration_fails_before_invocation(self):
        for options in ({'warmups': -1}, {'warmups': True}, {'warmups': 21},
                        {'samples': 4}, {'samples': 101}, {'samples': 5.0},
                        {'max_relative_mad': float('nan')},
                        {'max_relative_range': -1}, {'timeout': 61},
                        {'image': 'python:latest'}):
            with self.subTest(options=options), patch('sandbox.docker_runner.subprocess.Popen') as popen:
                with self.assertRaises(ValueError):
                    run(**options)
                popen.assert_not_called()
        for inputs in ([], [float('nan')], [object()], ['x' * (1024 * 1024)]):
            with self.subTest(inputs=repr(inputs)[:50]), patch('sandbox.docker_runner.subprocess.Popen') as popen:
                with self.assertRaises(ValueError):
                    run_comparison(BASELINE, CANDIDATE, inputs, image=IMAGE, function='f')
                popen.assert_not_called()
        with patch('sandbox.docker_runner.subprocess.Popen') as popen:
            with self.assertRaises(ValueError):
                run_comparison(BASELINE, 'x' * (1024 * 1024), [1], image=IMAGE, function='f')
            popen.assert_not_called()

    def test_failure_aborts_without_comparison(self):
        with patch('benchmarks.container_bench.DockerRunner') as factory:
            factory.return_value.run.side_effect = SandboxError('failure')
            with self.assertRaises(SandboxError):
                run()
            self.assertEqual(factory.return_value.run.call_count, 1)

    def test_nonadvancing_clock_fails_closed(self):
        with patch('benchmarks.container_bench.DockerRunner'), \
             patch('benchmarks.container_bench.time.monotonic_ns', return_value=1):
            with self.assertRaises(RuntimeError):
                run()


@unittest.skipUnless(os.environ.get('EVOLVE_DOCKER_IMAGE'), 'requires explicitly provisioned Docker image')
class RealDockerBenchmarkTests(unittest.TestCase):
    def test_fresh_container_comparison(self):
        result = run_comparison(BASELINE, BASELINE, [1, 2], image=os.environ['EVOLVE_DOCKER_IMAGE'],
                                function='f', docker_host=os.environ.get('EVOLVE_DOCKER_HOST'),
                                timeout=30, warmups=0, samples=5)
        self.assertEqual(len(result.baseline.samples), 5)
        self.assertEqual(len(result.candidate.samples), 5)
        self.assertTrue(all(value > 0 for value in result.baseline.samples + result.candidate.samples))
        self.assertIn(result.comparison.status, ('improvement', 'regression', 'noisy', 'inconclusive'))


if __name__ == '__main__':
    unittest.main()
