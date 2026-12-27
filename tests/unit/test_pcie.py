"""Tests for the PCIe link engine.

The distinction between a width downgrade (a real fault) and a speed downshift
(usually an idle power state) is the whole point of the module, so both are
covered explicitly.
"""

import os
import tempfile
import unittest

from werkatos_reference.pcie import PcieEngine, parse_aer, parse_link_speed


def write(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(str(value))


class PcieEngineTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.engine = PcieEngine(self.root)
        self.devices = os.path.join(self.root, "sys/bus/pci/devices")

    def device(self, bdf, **attributes):
        base = os.path.join(self.devices, bdf)
        for key, value in attributes.items():
            write(os.path.join(base, key), value)
        return base

    # -- parsing helpers ---------------------------------------------------
    def test_parse_link_speed(self):
        self.assertEqual(parse_link_speed("16.0 GT/s PCIe"), 16.0)
        self.assertEqual(parse_link_speed("2.5 GT/s PCIe"), 2.5)
        self.assertIsNone(parse_link_speed(None))
        self.assertIsNone(parse_link_speed("unknown"))

    def test_parse_aer_counters(self):
        counters = parse_aer("CORRECTABLE_ERR_COR 0\nTOTAL_ERR_COR 4\n")
        self.assertEqual(counters["TOTAL_ERR_COR"], 4)
        self.assertEqual(counters["CORRECTABLE_ERR_COR"], 0)

    def test_no_pci_tree_is_not_supported(self):
        snapshot = self.engine.snapshot()
        self.assertFalse(snapshot["supported"])
        self.assertIn("/sys/bus/pci/devices", snapshot["reason"])
        self.assertEqual(self.engine.link_table(), [])

    # -- link judgement ----------------------------------------------------
    def test_full_width_link_is_not_flagged(self):
        self.device(
            "0000:01:00.0",
            current_link_speed="16.0 GT/s PCIe",
            max_link_speed="16.0 GT/s PCIe",
            current_link_width=16,
            max_link_width=16,
            **{"class": "0x030000"},
        )
        snapshot = self.engine.snapshot()
        self.assertTrue(snapshot["supported"])
        self.assertEqual(snapshot["width_downgraded"], [])
        self.assertFalse(snapshot["devices"][0]["width_downgraded"])

    def test_narrowed_link_is_flagged_as_a_width_downgrade(self):
        self.device(
            "0000:01:00.0",
            current_link_speed="16.0 GT/s PCIe",
            max_link_speed="16.0 GT/s PCIe",
            current_link_width=4,
            max_link_width=16,
            **{"class": "0x030000"},
        )
        snapshot = self.engine.snapshot()
        self.assertEqual(snapshot["width_downgraded"], ["0000:01:00.0"])
        self.assertEqual(snapshot["devices"][0]["class_label"], "Display controller")

    def test_speed_downshift_is_information_not_a_fault(self):
        self.device(
            "0000:02:00.0",
            current_link_speed="2.5 GT/s PCIe",
            max_link_speed="8.0 GT/s PCIe",
            current_link_width=4,
            max_link_width=4,
            **{"class": "0x020000"},
        )
        snapshot = self.engine.snapshot()
        self.assertEqual(snapshot["width_downgraded"], [])
        self.assertEqual(snapshot["speed_downshifted"], ["0000:02:00.0"])
        self.assertIn("idle", snapshot["note"])

    def test_aer_counters_are_summed(self):
        base = self.device(
            "0000:03:00.0",
            current_link_speed="8.0 GT/s PCIe",
            max_link_speed="8.0 GT/s PCIe",
            current_link_width=1,
            max_link_width=1,
            **{"class": "0x010802"},
        )
        write(os.path.join(base, "aer_dev_correctable"), "CORRECTABLE_ERR_COR 3\nTOTAL_ERR_COR 5\n")
        write(os.path.join(base, "aer_dev_fatal"), "TOTAL_ERR_FATAL 2\n")
        snapshot = self.engine.snapshot()
        # bookkeeping keys are excluded, real totals are kept
        self.assertEqual(snapshot["aer_correctable_total"], 5)
        self.assertEqual(snapshot["aer_fatal_total"], 2)

    def test_devices_without_link_data_are_skipped(self):
        self.device("0000:00:00.0", **{"class": "0x060000", "vendor": "0x1022"})
        self.assertFalse(self.engine.snapshot()["supported"])

    def test_link_table_is_human_readable(self):
        self.device(
            "0000:04:00.0",
            current_link_speed="8.0 GT/s PCIe",
            max_link_speed="16.0 GT/s PCIe",
            current_link_width=8,
            max_link_width=16,
            driver=None,
            **{"class": "0x030200"},
        )
        rows = self.engine.link_table()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["link"], "8.0 GT/s PCIe x8")
        self.assertEqual(rows[0]["maximum"], "16.0 GT/s PCIe x16")
        self.assertTrue(rows[0]["width_downgraded"])
        self.assertEqual(rows[0]["class_label"], "3D controller")


if __name__ == "__main__":
    unittest.main()
