"""Run each unittest directory, including directories without __init__.py."""

from pathlib import Path
import subprocess
import sys


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    directories = sorted({path.parent for path in (root / "tests").rglob("test_*.py")})
    failed = []
    for directory in directories:
        print(f"\n=== {directory.relative_to(root)} ===", flush=True)
        result = subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s", str(directory), "-v"],
            cwd=root,
            check=False,
        )
        if result.returncode:
            failed.append(str(directory.relative_to(root)))
    if failed:
        print("Failed test directories: " + ", ".join(failed), file=sys.stderr)
        return 1
    print(f"All {len(directories)} test directories passed (see skips above).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
