import io
import os
import unittest
from unittest.mock import patch

from engine import Case, evaluate
from sandbox import DockerRunner, SandboxError


IMAGE = 'python@sha256:' + 'a' * 64


class Process:
    def __init__(self, output=b'[{"output":2,"seconds":0.1}]', error=b'', code=0, running=False):
        self.stdin = io.BytesIO()
        self.stdout = io.BytesIO(output)
        self.stderr = io.BytesIO(error)
        self.returncode = code
        self.running = running
        self.killed = False

    def poll(self):
        return None if self.running else self.returncode

    def kill(self):
        self.killed = True
        self.running = False

    def wait(self, timeout=None):
        return self.returncode


class DockerRunnerTests(unittest.TestCase):
    def test_command_is_restricted_and_inputs_never_become_paths_or_options(self):
        process = Process()
        runner = DockerRunner(IMAGE, 'f')
        with patch('sandbox.docker_runner.subprocess.Popen', return_value=process) as popen:
            result = runner.run('def f(x): return x', ['--mount=/host:/x'])
        self.assertEqual(result[0].output, 2)
        command = popen.call_args.args[0]
        self.assertEqual(command[0], 'docker')
        for flag in ('--pull=never', '--network=none', '--read-only', '--user=65534:65534',
                     '--cap-drop=ALL', '--security-opt=no-new-privileges', '--pids-limit=64',
                     '--memory=256m', '--memory-swap=256m', '--cpus=1', '--log-driver=none'):
            self.assertIn(flag, command)
        self.assertNotIn('--mount=/host:/x', command)
        self.assertNotIn('--mount', command)
        self.assertNotIn('-v', command)
        self.assertEqual(command[command.index('--entrypoint=python3') + 1], IMAGE)
        env = popen.call_args.kwargs['env']
        self.assertIn('DOCKER_CONFIG', env)
        self.assertNotIn('DOCKER_HOST', env)
        self.assertNotIn('HOME', env)

    def test_explicit_docker_host_is_restricted_to_local_endpoints(self):
        host = 'npipe:////./pipe/dockerDesktopLinuxEngine'
        with patch('sandbox.docker_runner.subprocess.Popen', return_value=Process()) as popen:
            DockerRunner(IMAGE, 'f', docker_host=host).run('def f(x): return x', [1])
        self.assertEqual(popen.call_args.kwargs['env']['DOCKER_HOST'], host)
        for host in ('tcp://remote:2375', 'ssh://host', 'unix:///tmp/host.sock', ''):
            with self.subTest(host=host), self.assertRaises(ValueError):
                DockerRunner(IMAGE, 'f', docker_host=host)

    def test_explicit_executable_used_for_run_and_cleanup(self):
        executable = os.path.abspath(os.path.join('trusted tools', 'docker'))
        runner = DockerRunner(IMAGE, 'f', timeout=0.001, docker_executable=executable)
        self.assertEqual(runner.docker_executable, executable)
        with patch('sandbox.docker_runner.subprocess.Popen', return_value=Process(running=True)) as popen, \
             patch('sandbox.docker_runner.subprocess.run') as cleanup:
            with self.assertRaises(SandboxError):
                runner.run('pass', [])
        command = popen.call_args.args[0]
        name = command[command.index('--name') + 1]
        self.assertEqual(command[0], executable)
        self.assertEqual(cleanup.call_args.args[0], [executable, 'rm', '-f', name])
        self.assertEqual(cleanup.call_args.kwargs['env'], popen.call_args.kwargs['env'])
        with patch('sandbox.docker_runner.subprocess.Popen', return_value=Process()) as popen:
            self.assertEqual(runner.run('pass', [1])[0].output, 2)
        self.assertEqual(popen.call_args.args[0][0], executable)
        with patch('sandbox.docker_runner.subprocess.Popen', return_value=Process(code=1)), \
             patch('sandbox.docker_runner.subprocess.run') as cleanup:
            with self.assertRaises(SandboxError):
                runner.run('pass', [1])
        self.assertEqual(cleanup.call_args.args[0][0], executable)

    def test_invalid_executable_rejected(self):
        for executable in ('', 'docker', './docker', '--help', '\0', os.path.abspath('docker') + '\0', 1, b'/docker'):
            with self.subTest(executable=executable), self.assertRaises(ValueError):
                DockerRunner(IMAGE, 'f', docker_executable=executable)
        if os.name == 'nt':
            for executable in (r'\docker.exe', r'C:docker.exe'):
                with self.subTest(executable=executable), self.assertRaises(ValueError):
                    DockerRunner(IMAGE, 'f', docker_executable=executable)

    def test_hostile_configuration_rejected(self):
        for image in ('--privileged', 'python:latest', '../x@sha256:' + 'a' * 64,
                      'python@sha256:' + 'a' * 63, 'python@sha256:' + 'A' * 64):
            with self.subTest(image=image), self.assertRaises(ValueError):
                DockerRunner(image, 'f')
        for function in ('../x', '--help', 'a.b', 'f\nprint(1)'):
            with self.subTest(function=function), self.assertRaises(ValueError):
                DockerRunner(IMAGE, function)
        for timeout in (0, -1, 61, float('nan'), True):
            with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                DockerRunner(IMAGE, 'f', timeout)

    def test_timeout_kills_cli_and_attempts_container_cleanup(self):
        process = Process(running=True)
        with patch('sandbox.docker_runner.subprocess.Popen', return_value=process) as popen, \
             patch('sandbox.docker_runner.subprocess.run') as cleanup:
            with self.assertRaises(SandboxError):
                DockerRunner(IMAGE, 'f', timeout=0.001).run('pass', [])
        self.assertTrue(process.killed)
        name = popen.call_args.args[0][popen.call_args.args[0].index('--name') + 1]
        self.assertEqual(cleanup.call_args.args[0], ['docker', 'rm', '-f', name])

    def test_fail_closed_on_bad_output_exit_and_missing_docker(self):
        for process in (Process(output=b'bad'), Process(output=b'[]'), Process(code=1),
                        Process(output=b'x' * (1024 * 1024 + 1)),
                        Process(output=b'[{"output": 1, "seconds": NaN}]')):
            with self.subTest(output=process.stdout.getvalue()[:40], code=process.returncode), \
                 patch('sandbox.docker_runner.subprocess.Popen', return_value=process), \
                 patch('sandbox.docker_runner.subprocess.run'):
                with self.assertRaises(SandboxError):
                    DockerRunner(IMAGE, 'f').run('pass', [1])
        with patch('sandbox.docker_runner.subprocess.Popen', side_effect=OSError('missing')):
            result = evaluate('pass', [Case(1, 1)], DockerRunner(IMAGE, 'f'))
            self.assertFalse(result.correct)

    def test_rejects_oversized_or_non_json_inputs_before_start(self):
        runner = DockerRunner(IMAGE, 'f')
        with patch('sandbox.docker_runner.subprocess.Popen') as popen:
            for value in (object(), float('nan'), 'x' * (1024 * 1024)):
                with self.assertRaises(ValueError):
                    runner.run('pass', [value])
            popen.assert_not_called()


if __name__ == '__main__':
    unittest.main()
