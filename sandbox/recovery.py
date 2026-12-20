"""Opt-in, durable identity and cleanup for restricted Docker containers.

The SQLite database, CLI, local daemon, image, and their administrators must be
trusted. Callers must ensure all earlier Docker CLI processes and daemon-side
create operations have finished before recovery after a crash or timeout: an
in-flight create or start can otherwise race with reconciliation. The separately
opted-in identified-start protocol returns untrusted output; it does not validate
code. It is independent of DockerRunner.run and does not recover its containers.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import PurePath
import queue
import re
import sqlite3
import subprocess
import tempfile
import threading
import time
import uuid
from contextlib import closing, suppress

from sandbox.docker_runner import DockerRunner, _HARNESS, _MAX_OUTPUT, _MAX_REQUEST


class RecoveryError(RuntimeError):
    """Recovery is uncertain; no further action should be inferred."""


_HOSTS = {"unix:///var/run/docker.sock", "npipe:////./pipe/docker_engine",
          "npipe:////./pipe/dockerDesktopLinuxEngine"}
_ID = re.compile(r"[0-9a-f]{64}\Z")
_LABEL = "org.evolve.recovery.owner"
_OUTPUT_LIMIT = 1024 * 1024  # independently enforced for each stream
_TIMEOUT = 10


class DockerRecovery:
    """Manage reserved invocations in a dedicated, trusted on-disk SQLite DB.

    reserve(key) durably allocates an identity; create(key, image, function)
    creates at most once and never starts the container. reconcile(key) closes
    the reservation and removes only an inspected, owned container by full ID.
    A closed or uncertain invocation is never reused. Use a new key for retries.
    A successful create acknowledgement is recorded separately from an uncertain
    attempt; neither state proves container presence or daemon quiescence.
    Concurrent calls through this component are serialized by SQLite. The caller
    must also exclude external creators and ensure post-crash CLI and daemon
    operation quiescence. The DB and all instances must use the same endpoint.
    """

    def __init__(self, database: str, *, docker_executable: str, docker_host: str):
        if (not isinstance(docker_executable, str) or '\0' in docker_executable
                or not PurePath(docker_executable).is_absolute()):
            raise ValueError("trusted absolute Docker executable required")
        if not isinstance(docker_host, str) or docker_host not in _HOSTS:
            raise ValueError("explicit supported local Docker host required")
        if (not isinstance(database, str) or '\0' in database
                or not PurePath(database).is_absolute()):
            raise ValueError("absolute on-disk SQLite database path required")
        self.database, self.executable, self.host = database, docker_executable, docker_host
        with closing(self._connect()) as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute("CREATE TABLE IF NOT EXISTS docker_recovery_metadata (host TEXT NOT NULL)")
            hosts = db.execute('SELECT host FROM docker_recovery_metadata').fetchall()
            if not hosts:
                db.execute('INSERT INTO docker_recovery_metadata VALUES (?)', (docker_host,))
            elif hosts != [(docker_host,)]:
                raise RecoveryError('database belongs to another Docker endpoint')
            db.execute("CREATE TABLE IF NOT EXISTS docker_recovery ("
                       "invocation TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, "
                       "owner TEXT NOT NULL, state TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS docker_recovery_batch_plans ("
                       "batch_id TEXT PRIMARY KEY, spec TEXT NOT NULL, slots TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS docker_recovery_create_receipts ("
                       "invocation TEXT PRIMARY KEY, image TEXT NOT NULL, function TEXT NOT NULL, "
                       "container_id TEXT UNIQUE)")
            db.execute("CREATE TABLE IF NOT EXISTS docker_recovery_start_attempts ("
                       "invocation TEXT PRIMARY KEY, container_id TEXT NOT NULL, request_hash TEXT NOT NULL)")
            db.execute('COMMIT')

    def _connect(self):
        db = sqlite3.connect(self.database, timeout=30, isolation_level=None)
        db.execute("PRAGMA synchronous=FULL")
        return db

    @staticmethod
    def _key(key):
        if not isinstance(key, str) or not key or len(key) > 512 or '\0' in key:
            raise ValueError("nonempty invocation key required")

    def reserve(self, key: str) -> str:
        self._key(key)
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR IGNORE INTO docker_recovery VALUES (?, ?, ?, 'reserved')",
                       (key, 'evolve-' + uuid.uuid4().hex, uuid.uuid4().hex))
            row = db.execute("SELECT name FROM docker_recovery WHERE invocation=?", (key,)).fetchone()
            db.execute("COMMIT")
            return row[0]

    def plan_batch(self, batch_id: str, candidate_ids: list[str], binding: str):
        """Reserve baseline/candidate identities atomically; never invoke Docker.

        Binding is a caller-computed configuration digest, not an authenticated
        input check. Existing plans return persisted states, never fresh attempts.
        """
        identifier = re.compile(r'[A-Za-z0-9_-]{1,128}\Z')
        if (type(batch_id) is not str or not identifier.fullmatch(batch_id)
                or type(candidate_ids) is not list or not 1 <= len(candidate_ids) <= 4
                or any(type(c) is not str or not identifier.fullmatch(c) for c in candidate_ids)
                or len(set(candidate_ids)) != len(candidate_ids)
                or type(binding) is not str or not _ID.fullmatch(binding)):
            raise ValueError('invalid bounded batch plan')
        spec = json.dumps({'version': 1, 'candidates': candidate_ids, 'binding': binding},
                          sort_keys=True, separators=(',', ':'))
        with closing(self._connect()) as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT spec, slots FROM docker_recovery_batch_plans WHERE batch_id=?',
                             (batch_id,)).fetchone()
            if row is None:
                slots = []
                for candidate in candidate_ids:
                    for phase in ('baseline', 'candidate'):
                        invocation = 'batch-' + uuid.uuid4().hex
                        name = 'evolve-' + uuid.uuid4().hex
                        owner = uuid.uuid4().hex
                        db.execute('INSERT INTO docker_recovery VALUES (?, ?, ?, ?)',
                                   (invocation, name, owner, 'reserved'))
                        slots.append({'candidate': candidate, 'phase': phase, 'invocation': invocation})
                db.execute('INSERT INTO docker_recovery_batch_plans VALUES (?, ?, ?)',
                           (batch_id, spec, json.dumps(slots, separators=(',', ':'))))
            else:
                if row[0] != spec:
                    raise RecoveryError('batch plan conflicts with persisted binding')
                slots = json.loads(row[1])
            result = []
            for slot in slots:
                state = db.execute('SELECT name, state FROM docker_recovery WHERE invocation=?',
                                   (slot['invocation'],)).fetchone()
                if state is None or state[1] not in ('reserved', 'started', 'created', 'execution_started', 'executed', 'closed'):
                    raise RecoveryError('batch reservation is missing or invalid')
                result.append({**slot, 'name': state[0], 'state': state[1]})
            db.execute('COMMIT')
            return result

    def pending(self, *, limit: int = 100):
        """Return bounded, ordered open reservations and whether more exist.

        Listing does not establish daemon quiescence or authorize reconciliation.
        Invocation keys are trusted operator data and may be sensitive.
        """
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError('limit must be an integer between 1 and 1000')
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT invocation, name, state FROM docker_recovery "
                "WHERE state != 'closed' ORDER BY invocation LIMIT ?", (limit + 1,)
            ).fetchall()
        return {'reservations': [dict(zip(('invocation', 'name', 'state'), row))
                                 for row in rows[:limit]],
                'truncated': len(rows) > limit}

    def _docker(self, args):
        # Dedicated readers avoid deadlock when either pipe fills, including on Windows.
        # A reader retains at most the limit plus one detection byte.
        deadline = time.monotonic() + _TIMEOUT
        process = None
        results = queue.Queue()

        def read_stream(stream, name):
            data = bytearray()
            try:
                while True:
                    chunk = stream.read(min(65536, _OUTPUT_LIMIT + 1 - len(data)))
                    if not chunk:
                        results.put((name, bytes(data), None))
                        return
                    data.extend(chunk)
                    if len(data) > _OUTPUT_LIMIT:
                        results.put((name, None, True))
                        return
            except (OSError, ValueError):
                results.put((name, None, True))

        try:
            with tempfile.TemporaryDirectory(prefix='evolve-recovery-config-') as config:
                env = {'DOCKER_CONFIG': config, 'DOCKER_HOST': self.host,
                       'PATH': os.environ.get('PATH', os.defpath)}
                if os.name == 'nt' and 'SystemRoot' in os.environ:
                    env['SystemRoot'] = os.environ['SystemRoot']
                try:
                    process = subprocess.Popen([self.executable, *args], env=env, stdin=subprocess.DEVNULL,
                                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
                    for name in ('stdout', 'stderr'):
                        threading.Thread(target=read_stream, args=(getattr(process, name), name),
                                         daemon=True).start()
                    output = {}
                    while len(output) < 2:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise subprocess.TimeoutExpired('docker', _TIMEOUT)
                        name, data, error = results.get(timeout=remaining)
                        if error:
                            raise RecoveryError('Docker outcome uncertain; ensure CLI quiescence')
                        output[name] = data
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise subprocess.TimeoutExpired('docker', _TIMEOUT)
                    if process.wait(timeout=remaining) != 0:
                        raise RecoveryError('Docker outcome uncertain; ensure CLI quiescence')
                    return output['stdout']
                finally:
                    if process is not None:
                        # Never wait indefinitely, even if descendants inherited a pipe.
                        with suppress(OSError):
                            process.kill()
                        with suppress(OSError, subprocess.TimeoutExpired):
                            process.wait(timeout=1)
                        for stream in (process.stdout, process.stderr):
                            if stream is not None:
                                with suppress(OSError, ValueError):
                                    stream.close()
        except (OSError, subprocess.TimeoutExpired, queue.Empty, RuntimeError):
            raise RecoveryError('Docker outcome uncertain; ensure CLI quiescence') from None

    def create(self, key: str, image: str, function: str) -> None:
        self._key(key)
        # Reuse only the runner's fixed restricted command construction, not its API or cleanup.
        runner = DockerRunner(image, function, docker_executable=self.executable, docker_host=self.host)
        with closing(self._connect()) as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT name, owner, state FROM docker_recovery WHERE invocation=?', (key,)).fetchone()
            if row is None or row[2] != 'reserved':
                db.execute('ROLLBACK')
                raise RecoveryError('invocation not reserved or already attempted')
            db.execute("UPDATE docker_recovery SET state='started' WHERE invocation=?", (key,))
            db.execute('COMMIT')  # must survive before any Docker create
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT name, owner, state FROM docker_recovery WHERE invocation=?', (key,)).fetchone()
            if row[2] != 'started':
                db.execute('ROLLBACK')
                raise RecoveryError('invocation already reconciled')
            command = runner._command(row[0])[1:]
            command[0] = 'create'
            command[1:1] = ['--label', f'{_LABEL}={row[1]}']
            self._docker(command)
            # If acknowledgement or this commit is interrupted, retain 'started':
            # absence of a confirmation must never authorize another create.
            db.execute("UPDATE docker_recovery SET state='created' WHERE invocation=?", (key,))
            db.execute('COMMIT')

    def create_identified(self, key: str, image: str, function: str) -> str:
        """Create once and durably record the CLI's full ID; never start a container.

        A lost response or interrupted commit leaves an uncertain, non-reusable
        attempt. The caller must not treat the returned ID as proof of quiescence,
        continued container identity, or permission to start or retry execution.
        """
        self._key(key)
        runner = DockerRunner(image, function, docker_executable=self.executable, docker_host=self.host)
        with closing(self._connect()) as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT name, owner, state FROM docker_recovery WHERE invocation=?', (key,)).fetchone()
            if row is None or row[2] != 'reserved':
                raise RecoveryError('invocation not reserved or already attempted')
            db.execute('INSERT INTO docker_recovery_create_receipts VALUES (?, ?, ?, NULL)',
                       (key, image, function))
            db.execute("UPDATE docker_recovery SET state='started' WHERE invocation=?", (key,))
            db.execute('COMMIT')  # durable before the Docker create process is launched
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT name, owner, state FROM docker_recovery WHERE invocation=?', (key,)).fetchone()
            if row is None or row[2] != 'started':
                raise RecoveryError('invocation already reconciled')
            command = runner._command(row[0])[1:]
            command[0] = 'create'
            command[1:1] = ['--label', f'{_LABEL}={row[1]}']
            output = self._docker(command)
            try:
                container_id = output.decode('ascii')
                if container_id.endswith('\n'):
                    container_id = container_id[:-1]
                if not _ID.fullmatch(container_id):
                    raise ValueError('invalid container ID')
            except (UnicodeError, ValueError, AttributeError):
                raise RecoveryError('Docker create outcome uncertain') from None
            db.execute('UPDATE docker_recovery_create_receipts SET container_id=? WHERE invocation=?',
                       (container_id, key))
            db.execute("UPDATE docker_recovery SET state='created' WHERE invocation=?", (key,))
            db.execute('COMMIT')
            return container_id

    def created_identity(self, key: str):
        """Read a persisted create receipt without contacting Docker or retrying."""
        self._key(key)
        with closing(self._connect()) as db:
            row = db.execute('SELECT r.state, c.image, c.function, c.container_id '
                             'FROM docker_recovery r JOIN docker_recovery_create_receipts c '
                             'ON r.invocation=c.invocation WHERE r.invocation=?', (key,)).fetchone()
        if row is None:
            raise RecoveryError('no identified create attempt')
        return dict(zip(('state', 'image', 'function', 'container_id'), row))

    def _start_attached(self, container_id: str, request: bytes, timeout: float) -> bytes:
        """Bound the CLI's streams; killing it does not imply daemon quiescence."""
        process = None
        threads = []
        streams = []
        buffers = [bytearray(), bytearray()]
        failed = threading.Event()
        deadline = time.monotonic() + timeout
        try:
            with tempfile.TemporaryDirectory(prefix='evolve-recovery-config-') as config:
                env = {'DOCKER_CONFIG': config, 'DOCKER_HOST': self.host,
                       'PATH': os.environ.get('PATH', os.defpath)}
                if os.name == 'nt' and 'SystemRoot' in os.environ:
                    env['SystemRoot'] = os.environ['SystemRoot']
                process = subprocess.Popen([self.executable, 'start', '--attach', '--interactive', container_id],
                                           env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                           stderr=subprocess.PIPE, bufsize=0)
                def read(stream, buffer):
                    try:
                        while True:
                            chunk = stream.read(min(65536, _MAX_OUTPUT + 1 - len(buffer)))
                            if not chunk:
                                return
                            buffer.extend(chunk)
                            if len(buffer) > _MAX_OUTPUT:
                                failed.set()
                                return
                    except (OSError, ValueError):
                        failed.set()
                def write():
                    try:
                        remaining = memoryview(request)
                        while remaining:
                            count = process.stdin.write(remaining)
                            if not count:
                                raise OSError('incomplete input')
                            remaining = remaining[count:]
                        process.stdin.close()
                    except (OSError, ValueError):
                        failed.set()
                streams = [process.stdout, process.stderr, process.stdin]
                threads = [threading.Thread(target=read, args=(streams[0], buffers[0]), daemon=True),
                           threading.Thread(target=read, args=(streams[1], buffers[1]), daemon=True),
                           threading.Thread(target=write, daemon=True)]
                for thread in threads:
                    thread.start()
                while process.poll() is None:
                    if failed.is_set() or time.monotonic() >= deadline:
                        raise RecoveryError('start outcome uncertain')
                    time.sleep(0.01)
                for thread in threads:
                    thread.join(timeout=max(0, deadline - time.monotonic()))
                if (failed.is_set() or any(thread.is_alive() for thread in threads)
                        or time.monotonic() >= deadline or process.returncode != 0):
                    raise RecoveryError('start outcome uncertain')
                return bytes(buffers[0])
        except (OSError, RuntimeError):
            raise RecoveryError('start outcome uncertain') from None
        finally:
            if process is not None:
                if process.poll() is None:
                    with suppress(OSError):
                        process.kill()
                    with suppress(OSError, subprocess.TimeoutExpired):
                        process.wait(timeout=1)
                for thread, stream in zip(threads, streams):
                    if not thread.is_alive():
                        with suppress(OSError, ValueError):
                            stream.close()

    @staticmethod
    def _bounded_input(source: str, inputs: list):
        if type(source) is not str or type(inputs) is not list or not 1 <= len(inputs) <= 100:
            raise ValueError('bounded source and input list required')
        chars = len(source)
        stack = [(inputs, 0)]
        visited = 0
        while stack:
            value, depth = stack.pop()
            visited += 1
            if visited > 10000 or depth > 20 or chars > _MAX_REQUEST:
                raise ValueError('request exceeds limit')
            if type(value) is str:
                chars += len(value)
            elif type(value) in (list, dict):
                if len(value) + len(stack) + visited > 10000:
                    raise ValueError('request exceeds limit')
                if type(value) is dict:
                    for k, v in value.items():
                        if type(k) is not str:
                            raise ValueError('JSON object keys must be strings')
                        chars += len(k)
                        stack.append((v, depth + 1))
                else:
                    stack.extend((v, depth + 1) for v in value)
            elif type(value) is int:
                if value.bit_length() > 1024:
                    raise ValueError('integer exceeds limit')
            elif type(value) not in (float, bool, type(None)):
                raise ValueError('invalid JSON value')
        if chars > _MAX_REQUEST:
            raise ValueError('request exceeds limit')

    def start_identified(self, key: str, source: str, inputs: list, *, timeout: float = 10.0):
        """Start and attach once, after durable fencing and daemon identity checks.

        Output is candidate-controlled bytes; no behavioral validation is performed.
        Neither failures nor successes are automatically retried or reconciled.
        """
        self._key(key)
        self._bounded_input(source, inputs)
        # Require a pinned receipt below; booleans are not valid timeouts.
        if type(timeout) not in (int, float) or not 0 < timeout <= 60:
            raise ValueError('invalid timeout')
        with closing(self._connect()) as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT r.name, r.owner, r.state, c.image, c.function, c.container_id '
                             'FROM docker_recovery r JOIN docker_recovery_create_receipts c '
                             'ON r.invocation=c.invocation WHERE r.invocation=?', (key,)).fetchone()
            if row is None or row[2] != 'created' or not isinstance(row[5], str) or not _ID.fullmatch(row[5]):
                raise RecoveryError('identified reservation unavailable or already attempted')
            name, owner, _, image, function, container_id = row
            try:
                request = json.dumps({'source': source, 'function': function, 'inputs': inputs},
                                     allow_nan=False, separators=(',', ':')).encode('utf-8')
            except (TypeError, ValueError, UnicodeError, OverflowError):
                raise ValueError('invalid JSON request') from None
            if len(request) > _MAX_REQUEST:
                raise ValueError('request exceeds limit')
            db.execute('INSERT INTO docker_recovery_start_attempts VALUES (?, ?, ?)',
                       (key, container_id, hashlib.sha256(request).hexdigest()))
            db.execute("UPDATE docker_recovery SET state='execution_started' WHERE invocation=?", (key,))
            db.execute('COMMIT')  # before any inspect/start process
            db.execute('BEGIN IMMEDIATE')
            state = db.execute('SELECT state FROM docker_recovery WHERE invocation=?', (key,)).fetchone()
            if state is None or state[0] != 'execution_started':
                raise RecoveryError('invocation already reconciled')
            try:
                details = json.loads(self._docker(['inspect', container_id]))
                item = details[0]
                if (not isinstance(details, list) or len(details) != 1
                        or item['Id'] != container_id or item['Name'] != '/' + name
                        or item['Config']['Labels'].get(_LABEL) != owner
                        or item['Config']['Image'] != image
                        or item['Config']['Entrypoint'] != ['python3']
                        or item['Config']['Cmd'] != ['-I', '-B', '-c', _HARNESS]
                        or item['Config']['User'] != '65534:65534'
                        or item['Config']['WorkingDir'] != '/tmp'
                        or item['HostConfig']['NetworkMode'] != 'none'
                        or item['HostConfig']['ReadonlyRootfs'] is not True
                        or item['HostConfig']['Privileged'] is not False
                        or item['HostConfig']['CapDrop'] != ['ALL']
                        or item['HostConfig']['CapAdd'] not in (None, [])
                        or item['HostConfig']['Binds'] not in (None, [])
                        or item['HostConfig']['Devices'] not in (None, [])
                        or item['HostConfig']['DeviceRequests'] not in (None, [])
                        or item['HostConfig']['Tmpfs'] != {'/tmp': 'rw,noexec,nosuid,nodev,size=16m'}
                        or item['HostConfig']['PidMode'] == 'host'
                        or item['HostConfig']['IpcMode'] == 'host'
                        or item['HostConfig']['CgroupnsMode'] == 'host'
                        or {(limit['Name'], limit['Soft'], limit['Hard'])
                            for limit in item['HostConfig']['Ulimits']} != {('nofile', 64, 64), ('core', 0, 0)}
                        or item['HostConfig']['SecurityOpt'] not in (['no-new-privileges'], ['no-new-privileges:true'])
                        or item['HostConfig']['Memory'] != 256 * 1024 * 1024
                        or item['HostConfig']['MemorySwap'] != 256 * 1024 * 1024
                        or item['HostConfig']['NanoCpus'] != 1000000000
                        or item['HostConfig']['PidsLimit'] != 64
                        or item['HostConfig']['LogConfig']['Type'] != 'none'
                        or item['HostConfig']['AutoRemove'] is not True
                        or item['Mounts'] != []
                        or item['State']['Status'] != 'created' or item['State']['Running'] is not False):
                    raise ValueError('identity mismatch')
            except (ValueError, TypeError, KeyError, IndexError, AttributeError, UnicodeError):
                raise RecoveryError('container identity or state mismatch; start remains fenced') from None
            output = self._start_attached(container_id, request, float(timeout))
            db.execute("UPDATE docker_recovery SET state='executed' WHERE invocation=?", (key,))
            db.execute('COMMIT')
            return {'output': output, 'sampled': False, 'trusted': False, 'verified': False, 'eligible': False}

    def reconcile(self, key: str) -> bool:
        """Close invocation; return True if an owned container was removed.

        Errors leave the reservation open for a later, externally quiescent retry.
        """
        self._key(key)
        with closing(self._connect()) as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT name, owner, state FROM docker_recovery WHERE invocation=?', (key,)).fetchone()
            if row is None:
                raise RecoveryError('unknown invocation')
            name, owner, state = row
            if state == 'closed':
                db.execute('COMMIT')
                return False
            if state not in ('reserved', 'started', 'created', 'execution_started', 'executed'):
                raise RecoveryError('invalid persisted state')
            removed = False
            if state in ('started', 'created', 'execution_started', 'executed'):
                output = self._docker(['ps', '-a', '--no-trunc', '--filter', f'name=^/{name}$', '--format', '{{.ID}}'])
                try:
                    ids = output.decode('ascii').splitlines()
                except UnicodeError as exc:
                    raise RecoveryError('invalid Docker listing') from exc
                if len(ids) > 1 or any(not _ID.fullmatch(item) for item in ids):
                    raise RecoveryError('ambiguous Docker listing')
                if ids:
                    container_id = ids[0]
                    receipt = db.execute('SELECT container_id FROM docker_recovery_create_receipts WHERE invocation=?',
                                         (key,)).fetchone()
                    if receipt is not None and receipt[0] is not None and receipt[0] != container_id:
                        raise RecoveryError('container identity conflicts with create receipt')
                    try:
                        details = json.loads(self._docker(['inspect', container_id]))
                        if (not isinstance(details, list) or len(details) != 1
                                or details[0]['Id'] != container_id or details[0]['Name'] != '/' + name
                                or details[0]['Config']['Labels'].get(_LABEL) != owner):
                            raise ValueError('identity mismatch')
                    except (ValueError, TypeError, KeyError, IndexError, AttributeError, UnicodeError) as exc:
                        raise RecoveryError('container identity or ownership mismatch') from exc
                    self._docker(['rm', '-f', container_id])
                    removed = True
            db.execute("UPDATE docker_recovery SET state='closed' WHERE invocation=?", (key,))
            db.execute('COMMIT')
            return removed
