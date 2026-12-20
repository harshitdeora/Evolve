"""Start the local Omega worker, API and web interface together."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from database.store import Store


def main():
    npm = shutil.which('npm.cmd' if os.name == 'nt' else 'npm')
    if not npm or not (ROOT / 'apps/web/node_modules/next').is_dir():
        print('Install Node dependencies first: npm --prefix apps/web ci', file=sys.stderr)
        return 1
    node = shutil.which('node')
    if not node or not (ROOT / 'apps/orchestrator/node_modules/@future-agi/omega-core').is_dir():
        print('Run npm --prefix apps/orchestrator ci first', file=sys.stderr)
        return 1
    database = ROOT / 'runs' / 'local.sqlite'
    database.parent.mkdir(exist_ok=True)
    store = Store(database)
    store.close()
    env = dict(os.environ, NEXT_PUBLIC_API_URL='http://127.0.0.1:8000')
    for key in ('GITHUB_TOKEN', 'SONAR_TOKEN'):
        env.pop(key, None)
    children = []
    try:
        def worker():
            return subprocess.Popen([node, 'apps/orchestrator/src/lab.js'], cwd=ROOT,
                                    env=dict(os.environ, EVOLVE_PYTHON=sys.executable,
                                             EVOLVE_LAB_PORT='8011',
                                             EVOLVE_LAB_DB=str(ROOT / 'runs' / 'website-v1.sqlite')))
        children.append(worker())
        children.append(subprocess.Popen([sys.executable, '-m', 'backend', '--database', str(database),
                                         '--port', '8000', '--origin', 'http://127.0.0.1:3000'], cwd=ROOT, env=env))
        children.append(subprocess.Popen([node, 'node_modules/next/dist/bin/next', 'dev', '-H', '127.0.0.1', '-p', '3000'],
                                         cwd=ROOT / 'apps/web', env=env))
        print('Opening EVOLVE at http://127.0.0.1:3000. Press Ctrl+C to stop.', flush=True)
        restarts = []
        while all(child.poll() is None for child in children[1:]):
            if children[0].poll() is not None:
                now = time.monotonic()
                restarts = [t for t in restarts if now - t < 60]
                if len(restarts) >= 3:
                    break
                restarts.append(now)
                print('Restarting Omega worker from durable checkpoints.', flush=True)
                children[0] = worker()
            time.sleep(0.5)
        print('A service stopped. Check the output above for details.', file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
        for child in children:
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


if __name__ == '__main__':
    sys.exit(main())
