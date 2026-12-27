"""Tests for the power engine.

The engine is driven entirely by sysfs files, so every case here builds a
fixture tree. That keeps the assertions deterministic: watt values are asserted
against a frozen clock rather than against whatever this machine happens to be
doing.
"""

import os
import tempfile
import unittest
from unittest import mock

from werkatos_reference.power import PowerEngine


def write(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(str(value))


class FakeClock:
    """A monotonic replacement whose value the test advances deliberately."""

    def __init__(self, start=100.0):
        self.now = start

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class PowerEngineTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.engine = PowerEngine(self.root)

    def zone(self, entry, name, energy, max_range=None):
        base = os.path.join(self.root, "sys/class/powercap", entry)
        write(os.path.join(base, "name"), name)
        write(os.path.join(base, "energy_uj"), energy)
        if max_range is not None:
            write(os.path.join(base, "max_energy_range_uj"), max_range)

    def test_missing_powercap_is_reported_not_faked(self):
        snapshot = self.engine.snapshot()
        self.assertFalse(snapshot["supported"])
        self.assertIsNone(snapshot["package_watts"])
        self.assertIn("powercap", snapshot["reason"])

    def test_first_sample_has_no_watts(self):
        self.zone("intel-rapl:0", "package-0", 1000)
        first = self.engine.sample()
        self.assertTrue(first["supported"])
        self.assertIsNone(first["total_watts"])
        self.assertIsNone(first["zones"][0]["watts"])
        self.assertIn("two samples", first["reason"])

    def test_second_sample_computes_watts_from_the_delta(self):
        self.zone("intel-rapl:0", "package-0", 1_000_000)
        clock = FakeClock()
        with mock.patch("werkatos_reference.power.time", clock):
            self.engine.sample()
            write(os.path.join(self.root, "sys/class/powercap/intel-rapl:0/energy_uj"), 3_000_000)
            clock.now += 2.0
            second = self.engine.sample()

        # 2 J over 2 s
        self.assertAlmostEqual(second["total_watts"], 1.0, places=2)
        self.assertEqual(second["measured_zones"], 1)

    def test_counter_wrap_is_corrected_with_the_published_range(self):
        self.zone("intel-rapl:0", "package-0", 900_000, max_range=1_000_000)
        clock = FakeClock()
        with mock.patch("werkatos_reference.power.time", clock):
            self.engine.sample()
            # The 32-bit counter wraps: 0.9 J -> 0.1 J means 0.2 J was consumed.
            write(os.path.join(self.root, "sys/class/powercap/intel-rapl:0/energy_uj"), 100_000)
            clock.now += 1.0
            second = self.engine.sample()

        self.assertAlmostEqual(second["zones"][0]["watts"], 0.2, places=2)

    def test_battery_power_now_is_microwatts(self):
        base = os.path.join(self.root, "sys/class/power_supply/BAT0")
        write(os.path.join(base, "power_now"), 12_500_000)
        write(os.path.join(base, "status"), "Discharging")
        write(os.path.join(base, "capacity"), 84)
        battery = self.engine.battery_power()
        self.assertTrue(battery["supported"])
        self.assertAlmostEqual(battery["power_w"], 12.5, places=2)
        self.assertEqual(battery["status"], "Discharging")

    def test_battery_falls_back_to_current_times_voltage(self):
        base = os.path.join(self.root, "sys/class/power_supply/BAT0")
        write(os.path.join(base, "current_now"), 1_000_000)   # 1 A
        write(os.path.join(base, "voltage_now"), 12_000_000)  # 12 V
        battery = self.engine.battery_power()
        self.assertAlmostEqual(battery["power_w"], 12.0, places=2)

    def test_battery_without_power_fields_says_so(self):
        base = os.path.join(self.root, "sys/class/power_supply/BAT0")
        write(os.path.join(base, "status"), "Full")
        battery = self.engine.battery_power()
        self.assertTrue(battery["supported"])
        self.assertIsNone(battery["power_w"])
        self.assertIn("does not expose", battery["reason"])

    def test_cpu_policy_reads_governor_and_platform_profile(self):
        write(os.path.join(self.root, "sys/devices/system/cpu/cpu0/cpufreq/scaling_governor"), "schedutil")
        write(
            os.path.join(self.root, "sys/devices/system/cpu/cpu0/cpufreq/energy_performance_preference"),
            "balance_performance",
        )
        write(os.path.join(self.root, "sys/firmware/acpi/platform_profile"), "balanced")
        policy = self.engine.cpu_policy()
        self.assertTrue(policy["supported"])
        self.assertEqual(policy["governor"], "schedutil")
        self.assertEqual(policy["epp"], "balance_performance")
        self.assertEqual(policy["platform_profile"], "balanced")

    def test_plateau_reports_spread_from_real_samples(self):
        self.zone("intel-rapl:0", "package-0", 1_000_000)
        clock = FakeClock()

        def advance(_seconds):
            clock.now += 1.0
            path = os.path.join(self.root, "sys/class/powercap/intel-rapl:0/energy_uj")
            with open(path, "r", encoding="utf-8") as handle:
                current = int(handle.read())
            write(path, current + 2_000_000)  # +2 J each sample

        clock.sleep = advance
        with mock.patch("werkatos_reference.power.time", clock):
            plateau = self.engine.plateau(samples=3, interval=0.1)

        self.assertTrue(plateau["available"])
        self.assertEqual(len(plateau["samples"]), 2)
        self.assertAlmostEqual(plateau["average_watts"], 2.0, places=2)
        self.assertAlmostEqual(plateau["spread_watts"], 0.0, places=2)

    def test_plateau_without_zones_is_explicitly_unavailable(self):
        plateau = self.engine.plateau()
        self.assertFalse(plateau["available"])
        self.assertIn("not measurable", plateau["reason"])


if __name__ == "__main__":
    unittest.main()
