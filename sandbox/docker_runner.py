"""A restricted Docker runner for JSON-compatible unary Python functions.

Only the candidate source and input values are sent to the container; expected
outputs and reference tests remain on the host. No candidate-supplied host paths
are accepted or mounted. The image must be a locally available, trusted Python image identified
by digest. This boundary assumes a correctly configured local Docker daemon and
kernel; Docker is not a substitute for a VM for high-risk hostile code.

The in-container protocol and timings are controlled by candidate code and are
therefore untrusted: this runner does not provide independent behavioral
validation or trustworthy benchmark measurements. Do not use its observations
alone to approve or merge a candidate.
"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import tempfile
import threading
import time
import uuid
from collections.abc import Sequence
from pathlib import PurePath

from engine import Observation


class SandboxError(RuntimeError):
    """The sandbox could not execute or return a valid observation."""


# The harness is fixed by the host, never supplied as a Docker argument by a
# candidate. It is not a security or measurement boundary within the container.
_HARNESS = r'''import json, sys, time
request = json.load(sys.stdin)
namespace = {"__name__": "candidate"}
exec(compile(request["source"], "<candidate>", "exec"), namespace)
function = namespace[request["function"]]
results = []
for value in request["inputs"]:
    start = time.perf_counter()
    output = function(value)
    results.append({"output": output, "seconds": time.perf_counter() - start})
json.dump(results, sys.stdout, allow_nan=False, separators=(',', ':'))
'''

_IMAGE = re.compile(r"[a-z0-9][a-z0-9._:/-]*@sha256:[0-9a-f]{64}\Z")
_FUNCTION = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_MAX_REQUEST = 1024 * 1024
_MAX_OUTPUT = 1024 * 1024


class DockerRunner:
    """Run a named unary function in one fresh container per invocation.

    ``image`` is a trusted local image reference pinned by sha256 digest. The
    daemon and image must be provisioned separately; pulls are forbidden. Inputs
    and results must be JSON values. Resource limits are intentionally fixed.
    ``docker_executable`` may specify a trusted absolute host CLI path; otherwise
    the executable is resolved as ``docker`` using the host PATH.
    """

    def __init__(self, image: str, function: str, timeout: float = 10.0, *,
                 docker_host: str | None = None, docker_executable: str | None = None, cpu=1, ram=256):
        if not isinstance(image, str) or not _IMAGE.fullmatch(image):
            raise ValueError("image must be a digest-pinned image reference")
        if not isinstance(function, str) or not _FUNCTION.fullmatch(function):
            raise ValueError("function must be a simple Python identifier")
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 60:
            raise ValueError("timeout must be finite and between 0 and 60 seconds")
        local_hosts = {"npipe:////./pipe/dockerDesktopLinuxEngine", "npipe:////./pipe/docker_engine",
                       "unix:///var/run/docker.sock"}
        if docker_host is not None and docker_host not in local_hosts:
            raise ValueError("Docker host must be a supported local endpoint")
        if docker_executable is not None and (not isinstance(docker_executable, str)
                                              or '\0' in docker_executable
                                              or not PurePath(docker_executable).is_absolute()):
            raise ValueError("Docker executable must be an absolute host path")
        self.image, self.function, self.timeout, self.docker_host = image, function, timeout, docker_host
        if type(cpu) not in (float, int) or cpu not in (0.5, 1) or type(ram) is not int or ram not in (128, 256):
            raise ValueError('Unsupported sandbox limits')
        self.cpu = float(cpu)
        self.ram = ram
        self.docker_executable = docker_executable

    def _command(self, name: str) -> list[str]:
        return [
            self.docker_executable or "docker", "run", "--rm", "--interactive", "--name", name,
            "--pull=never", "--network=none", "--read-only", "--user=65534:65534",
            "--log-driver=none",
            "--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--pids-limit=64", f"--memory={self.ram}m", f"--memory-swap={self.ram}m",
            f"--cpus={self.cpu:g}", "--ulimit", "nofile=64:64", "--ulimit", "core=0:0",
            "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=16m",
            "--workdir=/tmp", "--entrypoint=python3", self.image,
            "-I", "-B", "-c", _HARNESS,
        ]

    def run(self, source: str, inputs: Sequence[object]) -> list[Observation]:
        if not isinstance(source, str) or isinstance(inputs, (str, bytes)) or not isinstance(inputs, Sequence):
            raise ValueError("source and input sequence required")
        try:
            request = json.dumps({"source": source, "function": self.function, "inputs": inputs},
                                 allow_nan=False, separators=(',', ':')).encode('utf-8')
        except (TypeError, ValueError, UnicodeError) as exc:
            raise ValueError("inputs must be JSON serializable") from exc
        if len(request) > _MAX_REQUEST:
            raise ValueError("request exceeds limit")
        with tempfile.TemporaryDirectory(prefix="evolve-docker-config-") as config:
            return self._execute(request, len(inputs), config)

    def _execute(self, request: bytes, input_count: int, config: str) -> list[Observation]:
        name = "evolve-" + uuid.uuid4().hex
        # The CLI gets an empty Docker config and no inherited Docker overrides.
        # PATH is trusted host configuration, not candidate-controlled input.
        env = {"PATH": os.environ.get("PATH", os.defpath), "DOCKER_CONFIG": config}
        if self.docker_host is not None:
            env["DOCKER_HOST"] = self.docker_host
        if os.name == "nt" and "SystemRoot" in os.environ:
            env["SystemRoot"] = os.environ["SystemRoot"]
        try:
            process = subprocess.Popen(self._command(name), stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        except OSError as exc:
            raise SandboxError("Docker could not be started") from exc
        exceeded = threading.Event()
        buffers = [bytearray(), bytearray()]

        def read(stream, buffer):
            try:
                while True:
                    chunk = stream.read(8192)
                    if not chunk:
                        break
                    if len(buffer) + len(chunk) > _MAX_OUTPUT:
                        exceeded.set()
                        break
                    buffer.extend(chunk)
            except (OSError, ValueError):
                exceeded.set()

        def write():
            try:
                process.stdin.write(request)
                process.stdin.close()
            except (OSError, ValueError):
                pass

        threads = [threading.Thread(target=read, args=(process.stdout, buffers[0]), daemon=True),
                   threading.Thread(target=read, args=(process.stderr, buffers[1]), daemon=True),
                   threading.Thread(target=write, daemon=True)]
        for thread in threads:
            thread.start()
        def cleanup():
            try:
                subprocess.run([self.docker_executable or "docker", "rm", "-f", name], env=env, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False)
            except (OSError, subprocess.TimeoutExpired):
                pass

        def join_and_close():
            for thread in threads:
                thread.join(timeout=1)
            for thread, stream in zip(threads, (process.stdout, process.stderr, process.stdin)):
                if not thread.is_alive():
                    try:
                        stream.close()
                    except (OSError, ValueError):
                        pass

        deadline = time.monotonic() + self.timeout
        failed = False
        while process.poll() is None:
            if exceeded.is_set() or time.monotonic() >= deadline:
                failed = True
                break
            time.sleep(0.01)
        if failed:
            try:
                process.kill()
                process.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                pass
            cleanup()
            join_and_close()
            raise SandboxError("candidate timed out or exceeded output limit; container cleanup is best effort")
        join_and_close()
        if any(thread.is_alive() for thread in threads) or exceeded.is_set() or process.returncode != 0:
            cleanup()
            raise SandboxError("Docker execution failed or exceeded output limit")
        try:
            results = json.loads(buffers[0])
            if not isinstance(results, list) or len(results) != input_count:
                raise ValueError("wrong result count")
            observations = []
            for item in results:
                if not isinstance(item, dict) or set(item) != {"output", "seconds"}:
                    raise ValueError("malformed observation")
                seconds = item["seconds"]
                if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0:
                    raise ValueError("invalid duration")
                observations.append(Observation(item["output"], seconds))
            return observations
        except (ValueError, TypeError, UnicodeError, OverflowError) as exc:
            raise SandboxError("invalid candidate output") from exc
