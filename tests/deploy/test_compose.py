"""Daemon-free checks of the rendered local-only Compose configuration."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(shutil.which("docker"), "Docker CLI not installed")
class ComposeTests(unittest.TestCase):
    def test_rendered_security_configuration(self):
        env = dict(os.environ, EVOLVE_DATABASE=str(ROOT / "snapshot.db"))
        result = subprocess.run(
            ["docker", "compose", "-f", str(ROOT / "deploy/compose.yaml"),
             "config", "--format", "json"],
            cwd=ROOT, env=env, capture_output=True, text=True, check=True,
        )
        services = json.loads(result.stdout)["services"]
        self.assertEqual(set(services), {"api", "web"})
        for service in services.values():
            self.assertEqual(service["network_mode"], "host")
            self.assertEqual(service["user"], "10001:10001")
            self.assertTrue(service["read_only"])
            self.assertIn("ALL", service["cap_drop"])
            self.assertIn("no-new-privileges:true", service["security_opt"])
            self.assertNotIn("ports", service)
            self.assertNotIn("privileged", service)
        volumes = services["api"]["volumes"]
        self.assertEqual(len(volumes), 1)
        self.assertEqual(volumes[0]["target"], "/data/state.db")
        self.assertTrue(volumes[0]["read_only"])
        self.assertFalse(volumes[0]["bind"]["create_host_path"])
        self.assertNotIn("volumes", services["web"])
        self.assertIn("127.0.0.1", services["web"]["command"])
        self.assertIn("http://127.0.0.1:3000", services["api"]["command"])


if __name__ == "__main__":
    unittest.main()
