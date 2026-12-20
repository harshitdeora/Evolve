import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from cli.__main__ import main, snapshot


@unittest.skipUnless(os.name == "posix" and hasattr(os, "O_NOFOLLOW")
                     and os.open in os.supports_dir_fd, "requires safe POSIX acquisition")
class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.root = self.base / "source"
        self.root.mkdir()
        (self.root / "a.py").write_text("def f():\n    return 0 + 2\n", encoding="utf-8")
        self.db = self.base / "private.sqlite"
        self.args = ["--source-dir", str(self.root), "--authorize-local", "--db", str(self.db),
                     "--run-id", "opaque", "--file", "a.py"]

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(args)
        return code, out.getvalue(), err.getvalue()

    def test_prepares_retries_and_redacts(self):
        code, out, err = self.run_cli(self.args)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(json.loads(out), {"status": "prepared", "files": 1, "baselines": 1,
                                           "proposals": 1, "verified": False, "autonomous": False})
        self.assertNotIn("return", out)
        self.assertNotIn("a.py", out)
        self.assertEqual(self.run_cli(self.args), (code, out, err))
        with contextlib.closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM variants").fetchone()[0], 2)
        (self.root / "a.py").write_text("def f():\n return 0 + 3\n", encoding="utf-8")
        self.assertEqual(self.run_cli(self.args)[0], 1)

    def test_authorization_paths_and_db(self):
        self.assertEqual(self.run_cli([x for x in self.args if x != "--authorize-local"])[0], 1)
        for name in ("../a.py", "/a.py", "sub/../a.py", "a\\b.py", "a.txt"):
            with self.subTest(name=name):
                self.assertEqual(self.run_cli(self.args[:-1] + [name])[0], 1)
        args = self.args.copy()
        args[args.index("--db") + 1] = str(self.root / "store.db")
        self.assertEqual(self.run_cli(args)[0], 1)
        self.assertFalse((self.root / "store.db").exists())
        self.assertEqual(self.run_cli(self.args + ["--file", "a.py"])[0], 1)

    def test_links_and_nonregular_are_rejected(self):
        (self.root / "link.py").symlink_to(self.root / "a.py")
        (self.root / "dirlink").symlink_to(self.root, target_is_directory=True)
        (self.base / "rootlink").symlink_to(self.root, target_is_directory=True)
        os.mkfifo(self.root / "fifo.py")
        for name in ("link.py", "dirlink/a.py", "fifo.py"):
            with self.subTest(name=name), self.assertRaises((ValueError, OSError)):
                snapshot(str(self.root), [name])
        with self.assertRaises((ValueError, OSError)):
            snapshot(str(self.base / "rootlink"), ["a.py"])

    def test_bounded_reads_and_generic_errors(self):
        (self.root / "a.py").write_bytes(b"x" * 101)
        with patch("cli.__main__.MAX_FILE_BYTES", 100):
            code, out, err = self.run_cli(self.args)
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertNotIn(str(self.root), err)
        self.assertFalse(self.db.exists())
        (self.root / "a.py").write_bytes(b"\xff")
        self.assertEqual(self.run_cli(self.args)[0], 1)
        self.assertEqual(self.run_cli(self.args + ["--bad-secret-value"])[0], 1)
        self.assertNotIn("bad-secret", self.run_cli(self.args + ["--bad-secret-value"])[2])


class PlatformTests(unittest.TestCase):
    def test_pipeline_integration_with_acquisition_stub(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "source"
            root.mkdir()
            db = Path(tmp) / "store.db"
            args = ["--source-dir", str(root), "--authorize-local", "--db", str(db),
                    "--run-id", "opaque", "--file", "a.py"]
            with patch("cli.__main__.snapshot", return_value={"a.py": "def f():\n return 0 + 2\n"}):
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(main(args), 0)
                self.assertEqual(json.loads(out.getvalue())["proposals"], 1)
                with contextlib.closing(sqlite3.connect(db)) as connection:
                    self.assertEqual(connection.execute("SELECT count(*) FROM variants").fetchone()[0], 2)

    def test_unsupported_platform_fails_closed(self):
        with patch("cli.__main__.os.name", "nt"):
            with self.assertRaises(ValueError):
                snapshot("/root", ["a.py"])


if __name__ == "__main__":
    unittest.main()
