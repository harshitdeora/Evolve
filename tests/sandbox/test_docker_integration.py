"""Opt-in daemon smoke tests; these do not establish a complete security boundary."""
import os
import unittest

from sandbox import DockerRunner, SandboxError


@unittest.skipUnless(os.environ.get('EVOLVE_DOCKER_IMAGE'), 'requires explicitly provisioned Docker image')
class RealDockerTests(unittest.TestCase):
    def runner(self, function, timeout=30):
        return DockerRunner(os.environ['EVOLVE_DOCKER_IMAGE'], function, timeout,
                            docker_host=os.environ.get('EVOLVE_DOCKER_HOST'))

    def test_restricted_container_and_actual_execution(self):
        source = '''
import os
import socket

def probe(value):
    result = {"uid": os.getuid(), "socket_exists": os.path.exists("/var/run/docker.sock")}
    try:
        with open("/evolve_write_probe", "w") as handle:
            handle.write("test")
        result["root_writable"] = True
    except OSError:
        result["root_writable"] = False
    try:
        sock = socket.socket()
        sock.settimeout(1)
        sock.connect(("192.0.2.1", 80))
        result["network_connected"] = True
    except OSError:
        result["network_connected"] = False
    finally:
        sock.close()
    result["value"] = value * 2
    return result
'''
        result = self.runner('probe').run(source, [7])[0].output
        self.assertEqual(result, {'uid': 65534, 'socket_exists': False, 'root_writable': False,
                                  'network_connected': False, 'value': 14})

    def test_timeout_is_rejected(self):
        with self.assertRaises(SandboxError):
            self.runner('loop', timeout=3).run('def loop(x):\n    while True: pass\n', [0])

    def test_candidate_can_forge_the_harness_output(self):
        # This fixed fixture demonstrates why a successful runner response is
        # never independent verification or an authoritative benchmark.
        source = '''
def probe(value):
    import os
    os.write(1, b'[{"output":"forged","seconds":0}]')
    os._exit(0)
'''
        observation = self.runner('probe').run(source, [7])[0]
        self.assertEqual(observation.output, 'forged')
        self.assertEqual(observation.seconds, 0)
