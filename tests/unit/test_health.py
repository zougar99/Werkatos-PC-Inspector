"""Tests for the health verdict engine.

These encode the product's core accuracy promise: detection is not health.
"""

import unittest

from werkatos_reference.health import HealthEngine, humanise_metric

CPU_OK = {"detected": True, "supported": True, "model": "Test CPU"}


def inventory(**overrides):
    base = {
        "cpu": CPU_OK,
        "memory": {"detected": True, "supported": True, "total_bytes": 8 * 1024 ** 3},
        "storage": {"detected": True, "supported": True, "devices": []},
        "gpu": {"detected": False, "supported": False, "reason": "no PCI"},
        "battery": {"supported": False, "reason": "desktop"},
        "motherboard": {"supported": False, "reason": "no DMI"},
        "firmware": {"supported": True, "boot_mode": "UEFI"},
        "network": {"detected": True, "supported": True, "interfaces_up": 1},
        "display": {"supported": False, "reason": "no DRM"},
        "cooling": {"supported": False, "reason": "no hwmon"},
        "input": {"supported": False, "reason": "none"},
        "audio": {"supported": False, "reason": "none"},
        "pcie": {"supported": True, "devices": [], "width_downgraded": [], "speed_downshifted": []},
        "power": {"supported": True, "rapl": {"supported": True}, "cpu_policy": {"supported": True}},
    }
    base.update(overrides)
    return base


def result(module, verdict, passed=3, total=3, metrics=None, session="abc"):
    return {
        module: {
            "module": module,
            "verdict": verdict,
            "created_at": "2026-01-01T00:00:00Z",
            "checks_passed": passed,
            "checks_total": total,
            "evidence": {"profile": "standard", "metrics": metrics or {}, "summary": "test"},
        }
    }


class VerdictStateTests(unittest.TestCase):
    def test_detection_alone_is_never_ok(self):
        engine = HealthEngine(inventory(), {})
        verdict = engine.verdict()
        cpu = next(c for c in verdict["components"] if c["component"] == "cpu")
        self.assertEqual(cpu["status"], "not_tested")
        self.assertNotEqual(verdict["state"], "no_problems_detected")

    def test_all_testable_passing_gives_no_problems(self):
        results = {}
        for module in ("cpu", "memory", "storage", "network", "firmware", "pcie", "power"):
            results.update(result(module, "PASS"))
        verdict = HealthEngine(inventory(), results).verdict()
        self.assertEqual(verdict["state"], "no_problems_detected")
        self.assertEqual(verdict["coverage_percent"], 100.0)

    def test_failure_dominates(self):
        results = {}
        results.update(result("cpu", "FAIL", 1, 3))
        results.update(result("memory", "PASS"))
        verdict = HealthEngine(inventory(), results).verdict()
        self.assertEqual(verdict["state"], "problem_found")
        self.assertIn("CPU", verdict["detail"])

    def test_warning_gives_attention(self):
        results = {}
        results.update(result("cpu", "WARNING", 4, 5))
        results.update(result("memory", "PASS"))
        results.update(result("storage", "PASS"))
        results.update(result("network", "PASS"))
        results.update(result("firmware", "PASS"))
        verdict = HealthEngine(inventory(), results).verdict()
        self.assertEqual(verdict["state"], "attention_needed")

    def test_partial_coverage_is_not_fully_tested(self):
        results = {}
        results.update(result("cpu", "PASS"))
        verdict = HealthEngine(inventory(), results).verdict()
        self.assertEqual(verdict["state"], "not_fully_tested")
        self.assertLess(verdict["coverage_percent"], 100.0)

    def test_unsupported_components_do_not_count_against_coverage(self):
        results = {}
        for module in ("cpu", "memory", "storage", "network", "firmware", "pcie", "power"):
            results.update(result(module, "PASS"))
        verdict = HealthEngine(inventory(), results).verdict()
        self.assertEqual(verdict["coverage_percent"], 100.0)
        self.assertEqual(verdict["counts"]["not_supported"], 7)

    def test_pcie_and_power_are_first_class_components(self):
        verdict = HealthEngine(inventory(), {}).verdict()
        labels = {c["component"]: c["label"] for c in verdict["components"]}
        self.assertEqual(labels["pcie"], "PCIe Links")
        self.assertEqual(labels["power"], "Power")
        untested = next(c for c in verdict["components"] if c["component"] == "pcie")
        self.assertEqual(untested["status"], "not_tested")

    def test_next_action_names_the_missing_components(self):
        verdict = HealthEngine(inventory(), result("memory", "PASS")).verdict()
        self.assertEqual(verdict["state"], "not_fully_tested")
        self.assertIn("Run the full diagnostic", verdict["next_action"])
        self.assertIn("CPU", verdict["next_action"])
        self.assertIn("cpu", verdict["untested_components"])
        self.assertNotIn("memory", verdict["untested_components"])

    def test_next_action_when_everything_is_clean(self):
        results = {}
        for module in ("cpu", "memory", "storage", "network", "firmware", "pcie", "power"):
            results.update(result(module, "PASS"))
        verdict = HealthEngine(inventory(), results).verdict()
        self.assertEqual(verdict["state"], "no_problems_detected")
        self.assertIn("Nothing to do", verdict["next_action"])
        self.assertEqual(verdict["untested_components"], [])

    def test_next_action_points_at_failures_first(self):
        verdict = HealthEngine(inventory(), result("cpu", "FAIL", 1, 3)).verdict()
        self.assertEqual(verdict["state"], "problem_found")
        self.assertIn("failing checks", verdict["next_action"])

    def test_unsupported_reports_reason(self):
        verdict = HealthEngine(inventory(), {}).verdict()
        battery = next(c for c in verdict["components"] if c["component"] == "battery")
        self.assertEqual(battery["status"], "not_supported")
        self.assertEqual(battery["summary"], "desktop")
        self.assertFalse(battery["testable"])

    def test_checks_counts_surfaced(self):
        verdict = HealthEngine(inventory(), result("cpu", "WARNING", 4, 5)).verdict()
        cpu = next(c for c in verdict["components"] if c["component"] == "cpu")
        self.assertIn("1 of 5", cpu["summary"])


class MetricHumanisationTests(unittest.TestCase):
    def test_known_metric(self):
        chip = humanise_metric("pattern_mb_s", 3648.55)
        self.assertEqual(chip["label"], "Pattern")
        self.assertEqual(chip["unit"], "MB/s")
        self.assertEqual(chip["value"], "3648.6")

    def test_zero_noise_suppressed(self):
        self.assertIsNone(humanise_metric("cpu_usage_percent", 0))

    def test_meaningful_zero_kept(self):
        self.assertIsNotNone(humanise_metric("wear_percent", 0))

    def test_boolean_and_none_skipped(self):
        self.assertIsNone(humanise_metric("smart_ok", True))
        self.assertIsNone(humanise_metric("read_mb_s", None))

    def test_unknown_key_is_readable(self):
        chip = humanise_metric("some_new_metric", 12)
        self.assertEqual(chip["label"], "Some new metric")


if __name__ == "__main__":
    unittest.main()
