"""Exercise the opt-in real-Docker test's retention policy using mocks only."""
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from sandbox.recovery import RecoveryError
from tests.sandbox import test_identified_start_docker_integration as integration

IMAGE = 'python@sha256:' + 'a' * 64
ID = 'b' * 64
ENV = {'EVOLVE_RECOVERY_DOCKER_IMAGE': IMAGE, 'EVOLVE_RECOVERY_DOCKER_CLI': '/trusted/docker',
       'EVOLVE_RECOVERY_DOCKER_HOST': 'unix:///var/run/docker.sock'}


class IntegrationPolicyTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.directory = Path(self.root.name) / 'test-run'
        self.directory.mkdir()
        self.driver = Mock()
        self.driver.reserve.return_value = 'evolve-fixture'
        self.driver.create_identified.return_value = ID
        self.driver.created_identity.side_effect = [
            {'state': 'created', 'image': IMAGE, 'function': 'f', 'container_id': ID},
            {'state': 'executed', 'image': IMAGE, 'function': 'f', 'container_id': ID}]
        self.driver.start_identified.return_value = {
            'output': json.dumps([{'output': 10}, {'output': 5}]).encode(),
            'sampled': False, 'trusted': False, 'verified': False, 'eligible': False}
        self.driver.pending.return_value = {'reservations': [{'invocation': integration._KEY,
                                                               'name': 'evolve-fixture', 'state': 'executed'}],
                                            'truncated': False}
        self.stderr = io.StringIO()
        patches = [patch.dict(os.environ, ENV), patch.object(integration, 'DockerRunner'),
                   patch.object(integration, 'DockerRecovery', return_value=self.driver),
                   patch.object(integration.tempfile, 'mkdtemp', return_value=str(self.directory)),
                   patch.object(integration.sys, 'stderr', self.stderr)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def run_test(self):
        # Calling the method directly bypasses unittest's class skip; every
        # Docker-facing object is replaced above, and fixture source stays data.
        case = integration.IdentifiedStartDockerIntegrationTests(
            methodName='test_identified_create_start_attach_and_persisted_state')
        case.test_identified_create_start_attach_and_persisted_state()

    def test_success_retains_receipt_without_automatic_reconcile(self):
        self.run_test()
        self.assertTrue(self.directory.exists())
        self.driver.reconcile.assert_not_called()
        self.driver.start_identified.assert_called_once_with(
            integration._KEY, integration._FIXTURE_SOURCE, [3, -2], timeout=30)
        self.assertIn('phase: start_returned', self.stderr.getvalue())

    def test_uncertain_start_retains_state_without_cleanup(self):
        self.driver.start_identified.side_effect = RecoveryError('uncertain')
        with self.assertRaises(RecoveryError):
            self.run_test()
        self.assertTrue(self.directory.exists())
        self.driver.reconcile.assert_not_called()
        self.assertIn('phase: start_attempted', self.stderr.getvalue())

    def test_uncertain_create_retains_state_without_cleanup(self):
        self.driver.create_identified.side_effect = RecoveryError('uncertain')
        with self.assertRaises(RecoveryError):
            self.run_test()
        self.assertTrue(self.directory.exists())
        self.driver.reconcile.assert_not_called()
        self.driver.start_identified.assert_not_called()
        self.assertIn('phase: create_uncertain', self.stderr.getvalue())

    def test_confirmed_create_before_start_is_reconciled(self):
        self.driver.created_identity.side_effect = RuntimeError('read failed')
        with self.assertRaises(RuntimeError):
            self.run_test()
        self.driver.start_identified.assert_not_called()
        self.driver.reconcile.assert_called_once_with(integration._KEY)
        self.assertFalse(self.directory.exists())

    def test_cleanup_failure_retains_database(self):
        self.driver.created_identity.side_effect = RuntimeError('read failed')
        self.driver.reconcile.side_effect = RecoveryError('cleanup uncertain')
        with self.assertRaises(AssertionError):
            self.run_test()
        self.assertTrue(self.directory.exists())
        self.driver.start_identified.assert_not_called()
        self.assertIn('phase: cleanup_uncertain', self.stderr.getvalue())


if __name__ == '__main__':
    unittest.main()
