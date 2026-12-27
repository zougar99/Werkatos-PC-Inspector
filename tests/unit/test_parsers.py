"""Unit tests for the pure parsing layer.

Fixtures mirror real kernel output shapes. The parsers are the foundation of
every hardware claim the product makes, so they get exhaustive coverage.
"""

import unittest

from werkatos_reference import parsers


MEMINFO = """MemTotal:        4000000 kB
MemFree:          400000 kB
MemAvailable:    3000000 kB
Buffers:          100000 kB
Cached:          1200000 kB
SwapCached:            0 kB
SwapTotal:       2000000 kB
SwapFree:        1500000 kB
"""

CPUINFO_X86 = """processor\t: 0
vendor_id\t: GenuineIntel
model name\t: Intel(R) Core(TM) i7-8550U CPU @ 1.80GHz
cpu MHz\t\t: 1992.000
physical id\t: 0
core id\t\t: 0
flags\t\t: fpu vme de pse sse4_2

processor\t: 1
vendor_id\t: GenuineIntel
model name\t: Intel(R) Core(TM) i7-8550U CPU @ 1.80GHz
cpu MHz\t\t: 1992.000
physical id\t: 0
core id\t\t: 1
flags\t\t: fpu vme de pse sse4_2

processor\t: 2
vendor_id\t: GenuineIntel
model name\t: Intel(R) Core(TM) i7-8550U CPU @ 1.80GHz
cpu MHz\t\t: 1992.000
physical id\t: 0
core id\t\t: 0

processor\t: 3
vendor_id\t: GenuineIntel
model name\t: Intel(R) Core(TM) i7-8550U CPU @ 1.80GHz
cpu MHz\t\t: 1992.000
physical id\t: 0
core id\t\t: 1
"""

PROC_STAT_A = """cpu  100 0 100 800 0 0 0 0 0 0
cpu0 50 0 50 400 0 0 0 0 0 0
cpu1 50 0 50 400 0 0 0 0 0 0
intr 12345
"""

PROC_STAT_B = """cpu  140 0 140 820 0 0 0 0 0 0
cpu0 90 0 70 410 0 0 0 0 0 0
cpu1 50 0 70 410 0 0 0 0 0 0
intr 12400
"""


class MeminfoTests(unittest.TestCase):
    def test_totals_and_usage(self):
        info = parsers.parse_meminfo(MEMINFO)
        self.assertEqual(info["total_bytes"], 4000000 * 1024)
        self.assertEqual(info["available_bytes"], 3000000 * 1024)
        self.assertEqual(info["used_bytes"], 1000000 * 1024)
        self.assertAlmostEqual(info["usage_percent"], 25.0)

    def test_swap(self):
        info = parsers.parse_meminfo(MEMINFO)
        self.assertEqual(info["swap_total_bytes"], 2000000 * 1024)
        self.assertEqual(info["swap_used_bytes"], 500000 * 1024)

    def test_empty_input_returns_none_not_zero(self):
        info = parsers.parse_meminfo("")
        self.assertIsNone(info["total_bytes"])
        self.assertIsNone(info["usage_percent"])


class CpuinfoTests(unittest.TestCase):
    def test_identity(self):
        info = parsers.parse_cpuinfo(CPUINFO_X86)
        self.assertEqual(info["model"], "Intel(R) Core(TM) i7-8550U CPU @ 1.80GHz")
        self.assertEqual(info["vendor"], "GenuineIntel")

    def test_physical_cores_deduplicated(self):
        info = parsers.parse_cpuinfo(CPUINFO_X86)
        self.assertEqual(info["logical_cores"], 4)
        # Only two distinct (physical id, core id) pairs exist.
        self.assertEqual(info["physical_cores"], 2)

    def test_empty(self):
        info = parsers.parse_cpuinfo("")
        self.assertEqual(info["logical_cores"], 0)
        self.assertIsNone(info["model"])


class ProcStatTests(unittest.TestCase):
    def test_parse(self):
        stats = parsers.parse_proc_stat(PROC_STAT_A)
        self.assertIn("cpu", stats)
        self.assertIn("cpu0", stats)
        self.assertEqual(stats["cpu"]["total"], 1000)
        self.assertEqual(stats["cpu"]["idle"], 800)

    def test_usage_delta(self):
        usage = parsers.cpu_usage_delta(
            parsers.parse_proc_stat(PROC_STAT_A), parsers.parse_proc_stat(PROC_STAT_B)
        )
        # total delta 100 jiffies, idle delta 20 -> 80% busy
        self.assertAlmostEqual(usage["usage_percent"], 80.0)
        self.assertEqual(len(usage["per_core_percent"]), 2)

    def test_no_delta_returns_none(self):
        usage = parsers.cpu_usage_delta({}, parsers.parse_proc_stat(PROC_STAT_A))
        self.assertIsNone(usage["usage_percent"])
        self.assertEqual(usage["per_core_percent"], [])


class DmiTests(unittest.TestCase):
    def test_placeholders_dropped(self):
        dmi = parsers.parse_dmi({
            "sys_vendor": "To Be Filled By O.E.M.",
            "product_name": "  Laptop  15  ",
            "board_vendor": "Default string",
            "bios_version": "1.2.3",
        })
        self.assertNotIn("system_vendor", dmi)
        self.assertEqual(dmi["product_name"], "Laptop 15")
        self.assertNotIn("board_vendor", dmi)
        self.assertEqual(dmi["bios_version"], "1.2.3")

    def test_all_placeholders_empty(self):
        self.assertEqual(parsers.parse_dmi({"sys_vendor": "Unknown"}), {})


class BlockDeviceTests(unittest.TestCase):
    def test_classification(self):
        self.assertEqual(parsers.classify_block_device("nvme0n1", None, 0), "NVMe")
        self.assertEqual(parsers.classify_block_device("sda", 0, 0), "SSD")
        self.assertEqual(parsers.classify_block_device("sdb", 1, 0), "HDD")
        self.assertEqual(parsers.classify_block_device("sdc", None, 1), "USB / Removable")
        self.assertEqual(parsers.classify_block_device("loop0", None, 0), "Virtual")

    def test_sector_conversion(self):
        self.assertEqual(parsers.parse_block_sizes(2048), 1048576)
        self.assertIsNone(parsers.parse_block_sizes(None))

    def test_mounts_strip_partitions(self):
        mounts = parsers.parse_mounts(
            "/dev/nvme0n1p2 / ext4 rw,relatime 0 0\n"
            "/dev/nvme0n1p1 /boot/efi vfat rw 0 0\n"
            "/dev/sda1 /mnt/data ext4 rw 0 0\n"
            "tmpfs /run tmpfs rw 0 0\n"
        )
        self.assertEqual(mounts["nvme0n1"], ["/", "/boot/efi"])
        self.assertEqual(mounts["sda"], ["/mnt/data"])


class HwmonTests(unittest.TestCase):
    def test_temperature_scaling(self):
        channel = parsers.parse_hwmon_channel("temp1", "58000")
        self.assertEqual(channel["kind"], "temperature")
        self.assertEqual(channel["value"], 58.0)

    def test_zero_reading_is_not_a_measurement(self):
        self.assertIsNone(parsers.parse_hwmon_channel("temp1", "0")["value"])

    def test_fan_rpm(self):
        self.assertEqual(parsers.parse_hwmon_channel("fan1", "1200")["value"], 1200.0)

    def test_unknown_channel_ignored(self):
        self.assertIsNone(parsers.parse_hwmon_channel("curr1", "500"))


class InputDeviceTests(unittest.TestCase):
    FIXTURE = """I: Bus=0011 Vendor=0001 Product=0001 Version=ab41
N: Name="AT Translated Set 2 keyboard"
H: Handlers=sysrq kbd leds event0

I: Bus=0011 Vendor=0002 Product=0008 Version=0000
N: Name="PS/2 Synaptics TouchPad"
H: Handlers=mouse0 event5

"""

    def test_kinds(self):
        devices = parsers.parse_input_devices(self.FIXTURE)
        self.assertEqual(len(devices), 2)
        self.assertEqual(devices[0]["kind"], "keyboard")
        self.assertEqual(devices[1]["kind"], "pointer")
        self.assertEqual(devices[0]["name"], "AT Translated Set 2 keyboard")


class AudioAndDisplayTests(unittest.TestCase):
    def test_asound(self):
        cards = parsers.parse_asound_cards(
            " 0 [PCH            ]: HDA-Intel - HDA Intel PCH\n"
            "                      HDA Intel PCH at 0xf7f10000 irq 30\n"
            " 1 [HDMI           ]: HDA-Intel - HDA Intel HDMI\n"
        )
        self.assertEqual(len(cards), 2)
        self.assertEqual(cards[0]["id"], "PCH")
        self.assertEqual(cards[0]["driver"], "HDA-Intel")

    def test_drm_connector(self):
        connector = parsers.parse_drm_connector("card0-eDP-1", "connected\n", "enabled\n", "1920x1080\n")
        self.assertTrue(connector["connected"])
        self.assertEqual(connector["modes"], ["1920x1080"])


class NetworkRateTests(unittest.TestCase):
    def test_first_sample_is_none(self):
        rates = parsers.compute_rates(None, {"rx_bytes": 100, "tx_bytes": 50}, 1.0)
        self.assertIsNone(rates["rx_bps"])

    def test_rate_math(self):
        rates = parsers.compute_rates(
            {"rx_bytes": 1000, "tx_bytes": 500},
            {"rx_bytes": 3048, "tx_bytes": 1524},
            2.0,
        )
        self.assertEqual(rates["rx_bps"], 1024)
        self.assertEqual(rates["tx_bps"], 512)

    def test_counter_reset_never_negative(self):
        rates = parsers.compute_rates(
            {"rx_bytes": 5000, "tx_bytes": 5000},
            {"rx_bytes": 10, "tx_bytes": 10},
            1.0,
        )
        self.assertEqual(rates["rx_bps"], 0)


class FormattingTests(unittest.TestCase):
    def test_human_bytes(self):
        self.assertEqual(parsers.human_bytes(512), "512 B")
        self.assertEqual(parsers.human_bytes(1024), "1.0 KiB")
        self.assertEqual(parsers.human_bytes(17179869184), "16.0 GiB")
        self.assertIsNone(parsers.human_bytes(None))


class PciClassTests(unittest.TestCase):
    def test_known_and_family(self):
        self.assertEqual(parsers.classify_pci_class("0x030000"), "Display Controller (VGA)")
        self.assertEqual(parsers.classify_pci_class("0x020000"), "Ethernet Controller")
        self.assertEqual(parsers.classify_pci_class("0x0b4000"), "Other")
        self.assertEqual(parsers.classify_pci_class(None), "Unknown")


if __name__ == "__main__":
    unittest.main()
