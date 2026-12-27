"""Tests for the deterministic advice engine.

The engine must never invent a finding: every item has to be traceable to a
value that came from the inventory or from a stored test result.
"""

import unittest

from werkatos_reference.advice import AdviceEngine


def inventory(**components):
    base = {
        "cooling": {"supported": True, "hottest_celsius": 55.0, "source": "/sys/class/hwmon"},
        "battery": {"supported": True, "wear_percent": 8.0, "cycle_count": 120},
        "memory": {"supported": True, "usage_percent": 40.0, "swap_total_bytes": 0, "swap_used_bytes": 0},
        "storage": {"supported": True, "devices": [{"name": "nvme0n1", "rotational": False}], "filesystems": []},
        "pcie": {"supported": True, "devices": [], "width_downgraded": [], "aer_correctable_total": 0, "aer_fatal_total": 0},
        "power": {"supported": True, "cpu_policy": {"supported": True, "governor": "schedutil"}},
        "firmware": {"supported": True, "secure_boot": True},
    }
    base.update(components)
    return base


def verdict(**overrides):
    base = {
        "state": "no_problems_detected",
        "components": [
            {"component": "cpu", "label": "CPU", "supported": True, "status": "ok"},
            {"component": "memory", "label": "Memory", "supported": True, "status": "ok"},
        ],
    }
    base.update(overrides)
    return base


class AdviceTests(unittest.TestCase):
    def ids(self, report):
        return [item["id"] for item in report["items"]]

    def test_clean_machine_produces_no_findings(self):
        report = AdviceEngine(inventory(), verdict()).report()
        self.assertEqual(report["total"], 0)
        self.assertIn("No recommendation", report["headline"])

    def test_hot_sensor_escalates_with_temperature(self):
        warm = AdviceEngine(inventory(cooling={"supported": True, "hottest_celsius": 87.0}), verdict()).report()
        self.assertIn("cooling.hot", self.ids(warm))
        self.assertEqual(warm["items"][0]["severity"], "warning")

        hot = AdviceEngine(inventory(cooling={"supported": True, "hottest_celsius": 95.0}), verdict()).report()
        self.assertEqual(hot["items"][0]["severity"], "critical")

    def test_battery_wear_thresholds(self):
        mild = AdviceEngine(inventory(battery={"supported": True, "wear_percent": 35.0}), verdict()).report()
        self.assertEqual(mild["items"][0]["severity"], "warning")

        severe = AdviceEngine(inventory(battery={"supported": True, "wear_percent": 72.0}), verdict()).report()
        self.assertEqual(severe["items"][0]["severity"], "critical")

    def test_low_disk_space_is_reported_per_mount(self):
        storage = {
            "supported": True,
            "devices": [],
            "filesystems": [{"mount": "/", "used_percent": 96.5}, {"mount": "/home", "used_percent": 40.0}],
        }
        report = AdviceEngine(inventory(storage=storage), verdict()).report()
        self.assertIn("storage.free_space./", self.ids(report))
        self.assertNotIn("storage.free_space./home", self.ids(report))
        self.assertEqual(report["items"][0]["severity"], "critical")

    def test_pcie_width_downgrade_is_advice_not_a_pass(self):
        pcie = {
            "supported": True,
            "devices": [{"bdf": "0000:01:00.0", "current_link_width": 4, "max_link_width": 16}],
            "width_downgraded": ["0000:01:00.0"],
            "aer_correctable_total": 0,
            "aer_fatal_total": 0,
        }
        report = AdviceEngine(inventory(pcie=pcie), verdict()).report()
        self.assertIn("pcie.width.0000:01:00.0", self.ids(report))
        self.assertEqual(report["items"][0]["evidence"]["metric"], "current_link_width")

    def test_fatal_aer_errors_are_critical(self):
        pcie = {"supported": True, "devices": [], "width_downgraded": [], "aer_fatal_total": 2, "aer_correctable_total": 0}
        report = AdviceEngine(inventory(pcie=pcie), verdict()).report()
        self.assertIn("pcie.aer_fatal", self.ids(report))
        self.assertEqual(report["items"][0]["severity"], "critical")

    def test_failed_test_component_is_critical_and_first(self):
        failing = verdict(components=[
            {"component": "storage", "label": "Storage", "supported": True, "status": "fail"},
            {"component": "cpu", "label": "CPU", "supported": True, "status": "ok"},
        ])
        report = AdviceEngine(inventory(), failing).report()
        self.assertEqual(report["items"][0]["id"], "verdict.failed.storage")
        self.assertEqual(report["items"][0]["severity"], "critical")

    def test_untested_components_are_flagged_as_unknown(self):
        untested = verdict(components=[
            {"component": "gpu", "label": "GPU", "supported": True, "status": "not_tested"},
        ])
        report = AdviceEngine(inventory(), untested).report()
        self.assertIn("verdict.untested", self.ids(report))

    def test_no_power_telemetry_explains_itself(self):
        power = {"supported": False, "reason": "No RAPL energy counters"}
        report = AdviceEngine(inventory(power=power), verdict()).report()
        item = report["items"][0]
        self.assertEqual(item["id"], "power.no_telemetry")
        self.assertEqual(item["confidence"], "inferred")
        self.assertIn("RAPL", item["rationale"])

    def test_secure_boot_disabled_is_information_only(self):
        report = AdviceEngine(inventory(firmware={"supported": True, "secure_boot": False}), verdict()).report()
        self.assertEqual(report["items"][0]["severity"], "info")

    def test_every_item_is_advisory_only(self):
        hot = AdviceEngine(inventory(cooling={"supported": True, "hottest_celsius": 99.0}), verdict()).report()
        for item in hot["items"]:
            self.assertFalse(item["automatically_applied"])
            self.assertIn("actions", item)
            self.assertTrue(item["evidence"])

    def test_policy_declares_offline_deterministic_mode(self):
        policy = AdviceEngine(inventory(), verdict()).report()["policy"]
        self.assertEqual(policy["mode"], "deterministic-rules")
        self.assertFalse(policy["network_required"])
        self.assertGreater(policy["thresholds"]["thermal_warning_c"], 0)

    def test_a_broken_inventory_cannot_crash_the_engine(self):
        broken = {"cooling": "not-a-dict", "memory": None, "storage": {"filesystems": "nope"}}
        report = AdviceEngine(broken, {"components": "not-a-list"}).report()
        self.assertIsInstance(report["items"], list)

    def test_results_feed_the_slow_storage_rule(self):
        storage = {"supported": True, "devices": [{"name": "sda", "rotational": False}], "filesystems": []}
        results = [{"evidence": {"module": "storage", "metrics": {"read_mb_s": 42.0}}}]
        report = AdviceEngine(inventory(storage=storage), verdict(), None, results).report()
        self.assertIn("storage.slow_reads", self.ids(report))


if __name__ == "__main__":
    unittest.main()
