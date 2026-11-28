import subprocess
import json
import tempfile
from pathlib import Path
import unittest

from scripts.deploy import deploy


class DeploymentTests(unittest.TestCase):
    def exercise(self, failures=(), busy_on=()):
        calls = []
        old = "sha256:" + "a" * 64

        def run(args, **kwargs):
            calls.append((args, dict(kwargs["env"])))
            index = len(calls)
            output = "container" if "ps" in args else old if "inspect" in args else ""
            if "exec" in args:
                gate = {"active": 1 if index in busy_on else 0, "waiting": 0}
                output = json.dumps({"admission": {"chat": gate, "sync_report": gate},
                                     "model": gate, "report_jobs_active_or_queued": 0})
            return subprocess.CompletedProcess(args, 1 if index in failures else 0, output, "secret-token")

        with tempfile.TemporaryDirectory() as directory:
            Path(directory, ".env").touch()
            try:
                deploy("ghcr.io/aierbx/inspection-agent:" + "b" * 40, directory, run=run)
            except RuntimeError as exc:
                return calls, str(exc)
        return calls, None

    def test_success_pulls_then_waits_for_health(self):
        calls, error = self.exercise()
        self.assertIsNone(error)
        self.assertEqual(len(calls), 6)
        self.assertIn("--wait", calls[-1][0])

    def test_failed_deployment_restores_local_image_and_still_fails(self):
        calls, error = self.exercise((6,))
        self.assertIn("restored and healthy", error)
        self.assertEqual(calls[-1][1]["INSPECTION_IMAGE"], "sha256:" + "a" * 64)
        self.assertIn("never", calls[-1][0])
        self.assertNotIn("secret-token", error)

    def test_pull_failure_does_not_recreate(self):
        calls, error = self.exercise((4,))
        self.assertIsNotNone(error)
        self.assertFalse(any("up" in command for command, _ in calls))

    def test_rollback_failure_is_explicit(self):
        _, error = self.exercise((6, 7))
        self.assertIn("rollback health check also failed", error)

    def test_busy_target_is_not_pulled_or_recreated(self):
        calls, error = self.exercise(busy_on=(3,))
        self.assertIn("active or queued", error)
        self.assertEqual(len(calls), 3)

    def test_target_becoming_busy_during_pull_is_not_recreated(self):
        calls, error = self.exercise(busy_on=(5,))
        self.assertIn("active or queued", error)
        self.assertFalse(any("up" in command for command, _ in calls))

    def test_mutable_tag_rejected_before_docker(self):
        with self.assertRaises(ValueError):
            deploy("ghcr.io/a/b:latest", ".")

    def test_missing_existing_container_fails_before_pull(self):
        commands = []

        def run(args, **kwargs):
            commands.append(args)
            return subprocess.CompletedProcess(args, 0, "", "")

        with tempfile.TemporaryDirectory() as directory:
            Path(directory, ".env").touch()
            with self.assertRaisesRegex(RuntimeError, "existing app container"):
                deploy("ghcr.io/a/b:" + "c" * 40, directory, run=run)
        self.assertEqual(len(commands), 1)

    def test_missing_private_config_fails_before_docker(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "private .env"):
                deploy("ghcr.io/a/b:" + "c" * 40, directory,
                       run=lambda *args, **kwargs: self.fail("Docker must not run"))
