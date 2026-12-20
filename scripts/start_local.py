"""Start the local read-only API and web interface together."""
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
    database = ROOT / 'runs' / 'local.sqlite'
    database.parent.mkdir(exist_ok=True)
    store = Store(database)
    store.close()
    env = dict(os.environ, NEXT_PUBLIC_API_URL='http://127.0.0.1:8000')
    children = []
    try:
        children.append(subprocess.Popen([sys.executable, '-m', 'backend', '--database', str(database),
                                         '--port', '8000', '--origin', 'http://127.0.0.1:3000'], cwd=ROOT))
        children.append(subprocess.Popen([npm, 'run', 'dev', '--', '-H', '127.0.0.1', '-p', '3000'],
                                         cwd=ROOT / 'apps/web', env=env))
        print('Opening EVOLVE at http://127.0.0.1:3000. Press Ctrl+C to stop.', flush=True)
        while all(child.poll() is None for child in children):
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
