"""Tests for snapshot change detection."""

import unittest

from werkatos_reference.changes import ChangeEngine, compare, component_of, summarise


class CompareTests(unittest.TestCase):
    def test_identical_snapshots_produce_nothing(self):
        snapshot = {"cpu": {"model": "Ryzen 7", "logical_cores": 16}}
        self.assertEqual(compare(snapshot, snapshot), [])

    def test_volatile_values_are_ignored(self):
        before = {"system": {"hostname": "shop", "uptime_seconds": 100, "load": {"load_1": 0.1}}, "memory": {"usage_percent": 20}}
        after = {"system": {"hostname": "shop", "uptime_seconds": 9000, "load": {"load_1": 3.2}}, "memory": {"usage_percent": 88}}
        self.assertEqual(compare(before, after), [])

    def test_live_accounting_is_not_a_change(self):
        before = {
            "memory": {"buffers_bytes": 60932096, "cached_bytes": 205684736, "used_human": "271.2 MiB"},
            "storage": {"filesystems": [{"device": "/dev/root", "used_percent": 4.0, "free_human": "19.3 GiB"}]},
            "battery": {"capacity_percent": 84, "status": "Charging", "eta_seconds": 3600},
        }
        after = {
            "memory": {"buffers_bytes": 92442624, "cached_bytes": 231653376, "used_human": "271.6 MiB"},
            "storage": {"filesystems": [{"device": "/dev/root", "used_percent": 4.1, "free_human": "19.2 GiB"}]},
            "battery": {"capacity_percent": 96, "status": "Discharging", "eta_seconds": 1200},
        }
        self.assertEqual(compare(before, after), [])

    def test_serial_change_is_high_severity(self):
        before = {"storage": {"devices": [{"name": "nvme0n1", "serial": "AAA"}]}}
        after = {"storage": {"devices": [{"name": "nvme0n1", "serial": "BBB"}]}}
        entries = compare(before, after)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["kind"], "changed")
        self.assertEqual(entries[0]["severity"], "high")
        self.assertEqual(entries[0]["previous"], "AAA")
        self.assertEqual(entries[0]["current"], "BBB")

    def test_component_becoming_supported_is_structural(self):
        entries = compare({"battery": {"supported": False}}, {"battery": {"supported": True}})
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["kind"], "changed")
        self.assertEqual(entries[0]["severity"], "high")

    def test_new_key_is_reported_as_added(self):
        entries = compare({"memory": {"total_bytes": 8}}, {"memory": {"total_bytes": 8, "ecc": True}})
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["kind"], "added")
        self.assertEqual(entries[0]["current"], True)

    def test_list_entries_are_matched_by_identity_not_by_index(self):
        before = {"storage": {"devices": [{"name": "sda", "model": "WD"}, {"name": "sdb", "model": "Samsung"}]}}
        after = {"storage": {"devices": [{"name": "sdb", "model": "Samsung"}, {"name": "sda", "model": "WD"}]}}
        self.assertEqual(compare(before, after), [])

    def test_removed_device_is_reported(self):
        before = {"storage": {"devices": [{"name": "sda"}, {"name": "sdb"}]}}
        after = {"storage": {"devices": [{"name": "sda"}]}}
        entries = compare(before, after)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["kind"], "removed")
        self.assertIn("sdb", entries[0]["path"])

    def test_scalar_lists_are_compared_as_a_whole(self):
        entries = compare({"network": {"interfaces_up": ["eth0"]}}, {"network": {"interfaces_up": ["eth0", "wlan0"]}})
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["kind"], "changed")

    def test_component_of_reads_the_first_path_segment(self):
        self.assertEqual(component_of("storage.devices[name=nvme0n1].serial"), "storage")
        self.assertEqual(component_of(""), "system")


class SummariseTests(unittest.TestCase):
    def test_headline_counts_structural_changes(self):
        entries = compare(
            {"firmware": {"bios_version": "1.0"}, "memory": {"total_bytes": 16}},
            {"firmware": {"bios_version": "1.1"}, "memory": {"total_bytes": 32}},
        )
        summary = summarise(entries)
        self.assertEqual(summary["total"], 2)
        self.assertGreaterEqual(summary["by_severity"]["high"], 1)
        self.assertIn("structural", summary["headline"])

    def test_no_changes_has_an_honest_headline(self):
        summary = summarise([])
        self.assertEqual(summary["total"], 0)
        self.assertIn("No hardware changes", summary["headline"])

    def test_engine_needs_two_snapshots(self):
        result = ChangeEngine().between({"cpu": {}}, None)
        self.assertFalse(result["available"])
        self.assertIn("second snapshot", result["reason"])

    def test_engine_between_returns_entries(self):
        result = ChangeEngine().between({"cpu": {"model": "A"}}, {"cpu": {"model": "B"}})
        self.assertTrue(result["available"])
        self.assertEqual(result["entries"][0]["previous"], "A")

    def test_timeline_pairs_consecutive_snapshots(self):
        snapshots = [
            {"id": "3", "created_at": "2026-01-03", "payload": {"cpu": {"model": "C"}}},
            {"id": "2", "created_at": "2026-01-02", "payload": {"cpu": {"model": "B"}}},
            {"id": "1", "created_at": "2026-01-01", "payload": {"cpu": {"model": "B"}}},
        ]
        result = ChangeEngine().since(snapshots)
        self.assertTrue(result["available"])
        self.assertEqual(len(result["timeline"]), 2)
        # Newest comparison first, and the older pair is identical.
        self.assertEqual(result["timeline"][0]["total"], 1)
        self.assertEqual(result["timeline"][1]["total"], 0)


if __name__ == "__main__":
    unittest.main()
