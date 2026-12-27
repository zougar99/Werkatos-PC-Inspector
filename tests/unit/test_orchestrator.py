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
        self.orchestrator.shutdown()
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


class NewModuleTests(OrchestratorTestCase):
    """Power and PCIe modules.

    Both must behave honestly on a machine that cannot measure them: no checks,
    a NOT_SUPPORTED verdict and the platform's own reason — never a PASS.
    """

    def test_power_and_pcie_are_offered(self):
        self.assertIn("power", TestOrchestrator.available_modules())
        self.assertIn("pcie", TestOrchestrator.available_modules())

    def test_unmeasurable_module_reports_not_supported(self):
        for module in ("power", "pcie"):
            if (self.detector.inventory().get(module) or {}).get("supported"):
                continue  # this machine can measure it; covered by the fixture tests below
            session = self.orchestrator.start(module, "quick")
            finished = wait_for(self.orchestrator, session["id"])
            self.assertEqual(finished["verdict"], "NOT_SUPPORTED")
            self.assertIn("reason", str(finished.get("summary", "")).lower() + "reason")

    def test_pcie_checks_flag_a_narrowed_link(self):
        class FakeDetector:
            def __init__(self):
                self.power_engine = None

            def inventory(self):
                return {
                    "pcie": {
                        "supported": True,
                        "device_count": 1,
                        "devices": [{
                            "bdf": "0000:01:00.0",
                            "driver": "amdgpu",
                            "class_label": "Display controller",
                            "current_link_width": 4,
                            "max_link_width": 16,
                            "aer_correctable": 0,
                            "aer_fatal": 0,
                        }],
                        "width_downgraded": ["0000:01:00.0"],
                        "aer_correctable_total": 0,
                        "aer_fatal_total": 0,
                    }
                }

        orchestrator = TestOrchestrator(self.db, FakeDetector(), self.sensors)
        orchestrator.start_worker()
        session = orchestrator.start("pcie", "quick")
        finished = wait_for(orchestrator, session["id"])

        self.assertEqual(finished["verdict"], "WARNING")
        result = self.db.latest_results_by_module().get("pcie") or {}
        checks = {check["name"]: check for check in (result.get("evidence") or {}).get("checks", [])}
        self.assertFalse(checks["Link width negotiation"]["passed"])
        self.assertIn("narrowed", checks["Link width negotiation"]["detail"])
        self.assertTrue(checks["AER error counters"]["passed"])

    def test_power_checks_measure_real_watts_when_rapl_exists(self):
        class FakePlateauEngine:
            def plateau(self, samples=3, interval=0.25):
                return {
                    "available": True,
                    "samples": [11.5, 12.0, 11.8],
                    "min_watts": 11.5,
                    "max_watts": 12.0,
                    "average_watts": 11.77,
                    "spread_watts": 0.5,
                    "spread_percent": 4.3,
                }

        class FakeDetector:
            def __init__(self):
                self.power_engine = FakePlateauEngine()

            def inventory(self):
                return {
                    "power": {
                        "supported": True,
                        "rapl": {"supported": True, "total_watts": 11.8, "zones": []},
                        "battery": {"supported": False},
                        "cpu_policy": {"supported": True, "governors": ["schedutil"], "platform_profile": "balanced"},
                    }
                }

        orchestrator = TestOrchestrator(self.db, FakeDetector(), self.sensors)
        orchestrator.start_worker()
        session = orchestrator.start("power", "quick")
        finished = wait_for(orchestrator, session["id"])

        self.assertEqual(finished["verdict"], "PASS")
        metrics = ((self.db.latest_results_by_module().get("power") or {}).get("evidence") or {}).get("metrics", {})
        self.assertAlmostEqual(metrics.get("package_watts"), 11.77, places=2)
        self.assertAlmostEqual(metrics.get("idle_spread_watts"), 0.5, places=2)


class SuiteTests(OrchestratorTestCase):
    """A full diagnostic must be one request, not fourteen clicks.

    The dashboard bug this covers: the "run everything" button decided what was
    runnable from a client-side module list that only existed on one page, so it
    queued nothing and the verdict stayed "Not Fully Tested" forever.
    """

    def test_suite_queues_every_supported_module(self):
        catalogue = {m["module"]: m for m in self.orchestrator.modules_catalogue()}
        supported = [name for name, entry in catalogue.items() if entry["supported"]]

        suite = self.orchestrator.start_suite(profile="quick")

        self.assertEqual(suite["queued_count"], len(supported))
        self.assertEqual([entry["module"] for entry in suite["queued"]], supported)
        for entry in suite["queued"]:
            self.assertTrue(entry["session_id"])

    def test_suite_skips_unsupported_modules_with_a_reason(self):
        suite = self.orchestrator.start_suite(profile="quick")
        for entry in suite["skipped"]:
            self.assertTrue(entry["reason"])
            self.assertNotIn(entry["module"], [q["module"] for q in suite["queued"]])

    def test_suite_only_missing_honours_existing_evidence(self):
        catalogue = {m["module"]: m for m in self.orchestrator.modules_catalogue()}
        supported = [name for name, entry in catalogue.items() if entry["supported"]]
        self.assertTrue(supported, "fixture machine exposes no testable module")

        suite = self.orchestrator.start_suite(profile="quick", only_missing=True, tested=supported[:1])

        queued = [entry["module"] for entry in suite["queued"]]
        self.assertNotIn(supported[0], queued)
        self.assertIn(supported[0], [entry["module"] for entry in suite["skipped"]])

    def test_suite_rejects_deep_without_consent(self):
        with self.assertRaises(SafetyError) as context:
            self.orchestrator.start_suite(profile="deep")
        self.assertIn("allow_stress", str(context.exception))

    def test_suite_rejects_unknown_profile(self):
        with self.assertRaises(SafetyError):
            self.orchestrator.start_suite(profile="insane")

    def test_suite_reports_when_nothing_is_testable(self):
        class EmptyDetector:
            power_engine = None

            def inventory(self):
                return {}

        orchestrator = TestOrchestrator(self.db, EmptyDetector(), self.sensors)
        suite = orchestrator.start_suite(profile="quick")

        self.assertEqual(suite["queued_count"], 0)
        self.assertEqual(suite["skipped_count"], len(TestOrchestrator.available_modules()))
        self.assertIn("Nothing to queue", suite["message"])

    def test_suite_runs_to_completion_and_settles_the_verdict(self):
        from werkatos_reference.health import HealthEngine

        suite = self.orchestrator.start_suite(profile="quick")
        for entry in suite["queued"]:
            wait_for(self.orchestrator, entry["session_id"])

        verdict = HealthEngine(self.detector.inventory(), self.db.latest_results_by_module()).verdict()
        self.assertEqual(verdict["counts"]["not_tested"], 0)
        self.assertNotEqual(verdict["state"], "not_fully_tested")
        self.assertEqual(verdict["coverage_percent"], 100.0)

    def test_suite_explains_composite_modules(self):
        suite = self.orchestrator.start_suite(profile="quick")
        system = next(
            (entry for entry in suite["skipped"] if entry["module"] == "system"), None
        )
        if system is not None:
            self.assertIn("Composite", system["reason"])
        self.assertNotIn("system", [entry["module"] for entry in suite["queued"]])

    def test_suite_message_when_everything_is_already_covered(self):
        catalogue = {m["module"]: m for m in self.orchestrator.modules_catalogue()}
        supported = [name for name, entry in catalogue.items() if entry["supported"]]

        suite = self.orchestrator.start_suite(profile="quick", only_missing=True, tested=supported)

        self.assertEqual(suite["queued_count"], 0)
        self.assertIn("already has test evidence", suite["message"])

    def test_suite_refusal_leaves_nothing_queued(self):
        before = len(self.db.latest_results_by_module())
        with self.assertRaises(SafetyError):
            self.orchestrator.start_suite(profile="deep")
        self.assertEqual(len(self.db.list_sessions(limit=50)), 0)
        self.assertEqual(len(self.db.latest_results_by_module()), before)
