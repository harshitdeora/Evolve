"""Trusted local bridge: consumes one bounded JSON request, never imports snapshot code."""
import json
import pathlib
import sys

# -I excludes the working directory and environment-controlled import paths.
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3]))


def main():
    request = json.load(sys.stdin)
    from database.store import Store
    from pipeline.experiment import prepare, prepare_evolution
    store = Store(request['database'])
    try:
        evolution = request.get('mode') == 'static-evolution-preparation'
        if 'mode' in request and not evolution:
            raise ValueError('invalid mode')
        result = (prepare_evolution if evolution else prepare)(
            store, request['runId'], request['repository'],
            request['baselineCommit'], request['sources'], input_domain=request.get('inputDomain'))
        prepared = result['prepared'] if evolution else result
        summary = {'baselines': len(prepared['baselines']),
                   'candidates': len(prepared['candidates']),
                   'snapshotHash': prepared['snapshot_hash']}
        if evolution:
            summary.update(mode='static-evolution-preparation',
                           attempts=len(result['attempts']),
                           children=sum(a['status'] == 'prepared' for a in result['attempts']))
        print(json.dumps(summary))
    finally:
        store.close()


if __name__ == '__main__':
    try:
        main()
    except Exception:
        # No source, path, traceback, or database details cross the boundary.
        print('Preparation failed', file=sys.stderr)
        sys.exit(1)
