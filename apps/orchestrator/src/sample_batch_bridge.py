"""Fixed trusted bridge. Snapshot code is data; execution is only via DockerRunner."""
import hashlib
import json
import pathlib
import sqlite3
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3]))

# This prototype is deliberately disabled until durable recovery is integrated.
_RECOVERY_BOUNDARY_READY = False


def main():
    # The accompanying Omega workflow and durable uncertainty fence are not yet
    # implemented. Never execute a partially wired batch or retry it implicitly.
    if not _RECOVERY_BOUNDARY_READY:
        raise RuntimeError('Sample batch bridge is disabled pending recovery integration')
    raw = sys.stdin.buffer.read(250001)
    if len(raw) > 250000:
        raise ValueError('request exceeds limit')
    request = json.loads(raw, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    if set(request) != {'runId', 'input', 'database', 'journal', 'python', 'image', 'dockerHost', 'dockerExecutable'}:
        raise ValueError('invalid request')
    if not isinstance(request['runId'], str) or not 1 <= len(request['runId']) <= 64 or not all(c.isascii() and (c.isalnum() or c in '_-') for c in request['runId']):
        raise ValueError('invalid run id')
    if any(not isinstance(request[k], str) or not pathlib.Path(request[k]).is_absolute() or '\0' in request[k] for k in ('journal', 'database', 'python', 'dockerExecutable')):
        raise ValueError('absolute paths required')
    if request['journal'] != request['database']:
        raise ValueError('journal must be in pipeline database')
    if request['dockerHost'] not in {'unix:///var/run/docker.sock', 'npipe:////./pipe/docker_engine', 'npipe:////./pipe/dockerDesktopLinuxEngine'}:
        raise ValueError('local endpoint required')
    i = request['input']
    if type(i) is not dict or set(i) != {'repository', 'baselineCommit', 'sources', 'cases', 'function', 'maxCandidates'}:
        raise ValueError('invalid batch input')
    if any(type(i[k]) is not str or not i[k].strip() or len(i[k]) > 256 for k in ('repository', 'baselineCommit')):
        raise ValueError('invalid metadata')
    if type(i['maxCandidates']) is not int or not 1 <= i['maxCandidates'] <= 4:
        raise ValueError('invalid candidate limit')
    if type(i['sources']) is not dict or len(i['sources']) != 1:
        raise ValueError('one target required')
    for path, source in i['sources'].items():
        if (type(path) is not str or len(path) > 256 or not path.endswith('.py') or '\\' in path or ':' in path or '\0' in path or any(p in ('', '.', '..') for p in path.split('/'))
                or type(source) is not str or len(source.encode('utf-8')) > 100000):
            raise ValueError('invalid source')
    if type(i['cases']) is not list or not 1 <= len(i['cases']) <= 20 or any(type(c) is not dict or set(c) != {'id', 'input', 'expected', 'evidence'} for c in i['cases']):
        raise ValueError('invalid references')
    from database.store import Store
    from pipeline import run_batch
    from pipeline.experiment import _reference_cases
    from sandbox import DockerRunner
    from validation import ReferenceCase
    cases = [ReferenceCase(c['id'], c['input'], c['expected'], c['evidence'])
             for c in request['input']['cases']]
    runner = DockerRunner(request['image'], request['input']['function'], 30,
                          docker_host=request['dockerHost'],
                          docker_executable=request['dockerExecutable'])
    _reference_cases(cases)
    identity = hashlib.sha256(json.dumps(request, sort_keys=True, separators=(',', ':'),
                                         ensure_ascii=True, allow_nan=False).encode('ascii')).hexdigest()
    # Commit the write-ahead fence before opening the pipeline or invoking Docker.
    # An incomplete entry is permanent: neither a second process nor a restart may
    # infer that the daemon did not execute a container.
    journal = sqlite3.connect(request['journal'], timeout=10)
    try:
        journal.execute('PRAGMA synchronous=FULL')
        journal.execute('CREATE TABLE IF NOT EXISTS sampled_batch_journal (run_id TEXT PRIMARY KEY, identity TEXT NOT NULL, result TEXT)')
        journal.commit()
        journal.execute('BEGIN IMMEDIATE')
        row = journal.execute('SELECT identity, result FROM sampled_batch_journal WHERE run_id=?', (request['runId'],)).fetchone()
        if row is not None:
            journal.commit()
            if row[0] != identity or row[1] is None:
                raise RuntimeError('conflicting or uncertain batch')
            print(row[1])
            return
        # A legacy run may contain interrupted executions not covered by this
        # fence; never adopt it as a new sampled batch.
        has_runs = journal.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='runs'").fetchone()
        if has_runs and journal.execute('SELECT 1 FROM runs WHERE id=?', (request['runId'],)).fetchone():
            raise RuntimeError('run exists without a sampled batch fence')
        journal.execute('INSERT INTO sampled_batch_journal(run_id, identity, result) VALUES (?, ?, NULL)', (request['runId'], identity))
        journal.commit()
        store = Store(request['database'])
        try:
            i = request['input']
            result = run_batch(store, request['runId'], i['repository'], i['baselineCommit'],
                               i['sources'], cases, runner, max_candidates=i['maxCandidates'])
            summary = json.dumps({'candidates': len(result['results']),
                                  'statuses': [r['status'] for r in result['results']],
                                  'sampled': result['sampled'], 'trusted': False,
                                  'verified': False, 'eligible': False}, allow_nan=False)
        finally:
            store.close()
        journal.execute('UPDATE sampled_batch_journal SET result=? WHERE run_id=? AND identity=? AND result IS NULL', (summary, request['runId'], identity))
        journal.commit()
        print(summary)
    finally:
        journal.close()


if __name__ == '__main__':
    try:
        main()
    except Exception:
        print('Sample batch failed', file=sys.stderr)
        sys.exit(1)
