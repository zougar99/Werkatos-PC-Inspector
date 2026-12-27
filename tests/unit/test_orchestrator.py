"""Orchestrator tests: safety policy, lifecycle and verdict aggregation."""

import os
import tempfile
import time
import unittest

from werkatos_reference.database import Database
from werkatos_reference.hardware import HardwareDetector
from werkatos_reference.orchestrator import SafetyError, TestOrchestrator
from werkatos_reference.sensors import SensorEngine


def wait_for(orchestrator, session_id, timeout=90.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        session = orchestrator.get(session_id)
        if session and session.get("status") in ("finished", "cancelled", "failed"):
            return session
        time.sleep(0.1)
    raise AssertionError("test did not finish in time: %s" % session_id)


class OrchestratorTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db = Database(os.path.join(self.tmp, "test.db"))
        self.detector = HardwareDetector()
        self.sensors = SensorEngine()
        self.events = []
        self.orchestrator = TestOrchestrator(
            self.db, self.detector, self.sensors,
            publish=lambda name, payload: self.events.append((name, payload)),
        )
        self.orchestrator.start_worker()

    def tearDown(self):
        self.db.close()


class SafetyPolicyTests(OrchestratorTestCase):
    def test_unknown_module_rejected(self):
        with self.assertRaises(SafetyError):
            self.orchestrator.validate("not_a_module", "quick")

    def test_unknown_profile_rejected(self):
        with self.assertRaises(SafetyError):
            self.orchestrator.validate("cpu", "extreme")

    def test_destructive_always_rejected(self):
        with self.assertRaises(SafetyError) as context:
            self.orchestrator.validate("storage", "quick", {"destructive": True})
        self.assertIn("Destructive", str(context.exception))

    def test_deep_requires_stress_consent(self):
        with self.assertRaises(SafetyError) as context:
            self.orchestrator.validate("cpu", "deep", {})
        self.assertIn("allow_stress", str(context.exception))

    def test_duration_cap(self):
        with self.assertRaises(SafetyError):
            self.orchestrator.validate("cpu", "deep", {"allow_stress": True, "duration_seconds": 999})

    def test_negative_duration_rejected(self):
        with self.assertRaises(SafetyError):
            self.orchestrator.validate("cpu", "deep", {"allow_stress": True, "duration_seconds": -5})

    def test_valid_deep_request_accepted(self):
        self.orchestrator.validate("cpu", "deep", {"allow_stress": True, "duration_seconds": 5})


class LifecycleTests(OrchestratorTestCase):
    def test_quick_run_completes_and_persists(self):
        session = self.orchestrator.start("cpu", "quick")
        finished = wait_for(self.orchestrator, session["id"])
        self.assertEqual(finished["status"], "finished")
        self.assertIn(finished["verdict"], ("PASS", "WARNING", "FAIL"))

        stored = self.db.get_session(session["id"])
        self.assertEqual(stored["status"], "finished")
        self.assertIsNotNone(stored["verdict"])

        results = self.db.recent_results(5)
        self.assertTrue(results)
        self.assertTrue(results[0]["fingerprint"])

    def test_events_are_published(self):
        session = self.orchestrator.start("cpu", "quick")
        wait_for(self.orchestrator, session["id"])
        names = [name for name, _ in self.events]
        self.assertIn("test_queued", names)
        self.assertIn("test_started", names)
        self.assertIn("test_completed", names)

    def test_stop_before_start_cancels(self):
        first = self.orchestrator.start("cpu", "standard")
        second = self.orchestrator.start("memory", "standard")
        self.assertTrue(self.orchestrator.stop(second["id"]))
        wait_for(self.orchestrator, first["id"])
        finish = wait_for(self.orchestrator, second["id"])
        self.assertIn(finish["status"], ("cancelled", "finished"))

    def test_pause_then_resume(self):
        session = self.orchestrator.start("memory", "standard")
        # Pause immediately; the worker respects the flag between checks.
        self.assertTrue(self.orchestrator.pause(session["id"]))
        time.sleep(0.4)
        current = self.orchestrator.get(session["id"])
        self.assertIn(current["status"], ("paused", "finished"))
        self.assertTrue(self.orchestrator.resume(session["id"]) or current["status"] == "finished")
        wait_for(self.orchestrator, session["id"])

    def test_unknown_session_operations_return_false(self):
        self.assertFalse(self.orchestrator.stop("does-not-exist"))
        self.assertFalse(self.orchestrator.pause("does-not-exist"))
        self.assertFalse(self.orchestrator.resume("does-not-exist"))

    def test_unsupported_module_reports_not_supported(self):
        catalogue = {m["module"]: m for m in self.orchestrator.modules_catalogue()}
        unsupported = [name for name, meta in catalogue.items() if not meta["supported"]]
        if not unsupported:
            self.skipTest("this machine exposes every component")
        session = self.orchestrator.start(unsupported[0], "quick")
        finished = wait_for(self.orchestrator, session["id"])
        self.assertEqual(finished["verdict"], "NOT_SUPPORTED")
        self.assertIn("This machine does not expose", finished["summary"])


class ResultShapeTests(OrchestratorTestCase):
    def test_evidence_contains_checks_and_metrics(self):
        session = self.orchestrator.start("memory", "standard")
        wait_for(self.orchestrator, session["id"])
        result = self.db.recent_results(1)[0]
        evidence = result["evidence"]
        self.assertIn("checks", evidence)
        self.assertIn("metrics", evidence)
        self.assertIsInstance(evidence["checks"], list)
        self.assertGreaterEqual(len(evidence["checks"]), 1)

    def test_memory_pattern_produces_throughput_metric(self):
        session = self.orchestrator.start("memory", "standard")
        finished = wait_for(self.orchestrator, session["id"])
        result = self.db.recent_results(1)[0]
        metrics = result["evidence"].get("metrics") or {}
        if finished["verdict"] == "NOT_SUPPORTED":
            self.skipTest("memory not exposed here")
        self.assertIn("pattern_mb_s", metrics)
        self.assertGreater(metrics["pattern_mb_s"], 0)

    def test_catalogue_lists_every_module(self):
        catalogue = self.orchestrator.modules_catalogue()
        modules = {entry["module"] for entry in catalogue}
        for expected in ("cpu", "memory", "storage", "network", "battery", "cooling"):
            self.assertIn(expected, modules)


if __name__ == "__main__":
    unittest.main()
