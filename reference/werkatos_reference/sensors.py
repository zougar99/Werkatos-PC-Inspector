"""Live sensor engine.

Provides the measurements that must be *sampled* rather than read once:
CPU utilisation (delta over time), network throughput, per-process CPU/RAM and
the cooling channels exposed by hwmon.

The engine keeps small amounts of state between calls (previous CPU jiffies and
previous network counters) because rates and percentages are meaningless without
a baseline. The first call after start reports ``None`` for those values, which
the UI shows as "measuring…" instead of inventing a number.
"""

from __future__ import annotations

import glob
import os
import time
from typing import Any, Dict, List, Optional

from . import parsers

PROC = "/proc"
SYS = "/sys"


def _read(path: str) -> Optional[str]:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except (OSError, UnicodeError):
        return None


def _read_int(path: str) -> Optional[int]:
    text = _read(path)
    if text is None:
        return None
    try:
        return int(text.strip())
    except ValueError:
        return None


class SensorEngine:
    """Stateful sampler for live metrics."""

    def __init__(self, root: str = "/") -> None:
        self.proc = os.path.join(root, "proc") if root != "/" else PROC
        self.sys = os.path.join(root, "sys") if root != "/" else SYS
        self._previous_cpu: Optional[Dict[str, Dict[str, int]]] = None
        self._previous_net: Optional[Dict[str, int]] = None
        self._previous_net_at: Optional[float] = None

    # -- cpu ---------------------------------------------------------------
    def cpu_usage(self) -> Dict[str, Any]:
        text = _read(os.path.join(self.proc, "stat"))
        if not text:
            return {"usage_percent": None, "per_core_percent": [], "supported": False}

        current = parsers.parse_proc_stat(text)
        if self._previous_cpu is None:
            # Prime the baseline and wait briefly so the first sample is real.
            self._previous_cpu = current
            time.sleep(0.12)
            text = _read(os.path.join(self.proc, "stat"))
            current = parsers.parse_proc_stat(text) if text else current

        usage = parsers.cpu_usage_delta(self._previous_cpu, current)
        self._previous_cpu = current
        usage["supported"] = usage.get("usage_percent") is not None
        return usage

    def cpu_frequency(self) -> Dict[str, Any]:
        per_core: List[int] = []
        for cpu_dir in sorted(glob.glob(os.path.join(self.sys, "devices/system/cpu/cpu[0-9]*"))):
            khz = _read_int(os.path.join(cpu_dir, "cpufreq", "scaling_cur_freq"))
            if khz:
                per_core.append(int(khz / 1000))
        return {
            "average_mhz": int(sum(per_core) / len(per_core)) if per_core else None,
            "per_core_mhz": per_core,
            "supported": bool(per_core),
        }

    # -- thermal / fans / voltages ----------------------------------------
    def hwmon_channels(self) -> Dict[str, Any]:
        """Read every hwmon channel we understand.

        Returns temperatures, fans and voltages grouped by chip so the UI can
        show "coretemp · Package id 0 = 58°C" rather than anonymous numbers.
        """
        chips: List[Dict[str, Any]] = []
        temperatures: List[Dict[str, Any]] = []
        fans: List[Dict[str, Any]] = []
        voltages: List[Dict[str, Any]] = []

        for chip_dir in sorted(glob.glob(os.path.join(self.sys, "class", "hwmon", "hwmon*"))):
            chip_name = (_read(os.path.join(chip_dir, "name")) or "").strip() or os.path.basename(chip_dir)
            channels: List[Dict[str, Any]] = []

            for channel_file in sorted(glob.glob(os.path.join(chip_dir, "*_input"))):
                channel = os.path.basename(channel_file)[: -len("_input")]
                parsed = parsers.parse_hwmon_channel(channel, _read(channel_file) or "")
                if not parsed:
                    continue
                label = (_read(os.path.join(chip_dir, channel + "_label")) or "").strip() or channel
                parsed["label"] = label
                parsed["chip"] = chip_name
                channels.append(parsed)

                if parsed["kind"] == "temperature" and parsed["value"] is not None:
                    temperatures.append(parsed)
                elif parsed["kind"] == "fan" and parsed["value"] is not None:
                    fans.append(parsed)
                elif parsed["kind"] == "voltage" and parsed["value"] is not None:
                    voltages.append(parsed)

            if channels:
                chips.append({"name": chip_name, "channels": channels})

        hottest = max(temperatures, key=lambda t: t["value"]) if temperatures else None
        return {
            "supported": bool(chips),
            "chips": chips,
            "temperatures": temperatures,
            "fans": fans,
            "voltages": voltages,
            "hottest_celsius": hottest["value"] if hottest else None,
            "hottest_label": hottest["label"] if hottest else None,
            "hottest_chip": hottest["chip"] if hottest else None,
            "source": "/sys/class/hwmon",
        }

    # -- network -----------------------------------------------------------
    def _net_totals(self) -> Dict[str, int]:
        total_rx = 0
        total_tx = 0
        for stat_path in glob.glob(os.path.join(self.sys, "class", "net", "*", "statistics", "rx_bytes")):
            name = stat_path.split(os.sep)[-3]
            if name == "lo":
                continue
            total_rx += _read_int(stat_path) or 0
        for stat_path in glob.glob(os.path.join(self.sys, "class", "net", "*", "statistics", "tx_bytes")):
            name = stat_path.split(os.sep)[-3]
            if name == "lo":
                continue
            total_tx += _read_int(stat_path) or 0
        return {"rx_bytes": total_rx, "tx_bytes": total_tx}

    def network_rates(self) -> Dict[str, Any]:
        now = time.monotonic()
        current = self._net_totals()
        rates = parsers.compute_rates(
            self._previous_net,
            current,
            (now - self._previous_net_at) if self._previous_net_at else 0.0,
        )
        self._previous_net = current
        self._previous_net_at = now
        return {
            "supported": True,
            "rx_bytes_total": current["rx_bytes"],
            "tx_bytes_total": current["tx_bytes"],
            "rx_bps": rates["rx_bps"],
            "tx_bps": rates["tx_bps"],
            "source": "/sys/class/net/*/statistics",
        }

    # -- processes ---------------------------------------------------------
    def top_processes(self, sample_seconds: float = 0.5, limit: int = 6) -> List[Dict[str, Any]]:
        """Sample /proc twice to compute real per-process CPU percentages."""

        def snapshot() -> Dict[int, Dict[str, Any]]:
            rows: Dict[int, Dict[str, Any]] = {}
            for entry in glob.glob(os.path.join(self.proc, "[0-9]*")):
                pid = int(os.path.basename(entry))
                stat = _read(os.path.join(entry, "stat"))
                if not stat:
                    continue
                # comm may contain spaces/parentheses, so split after the last ')'.
                close = stat.rfind(")")
                fields = stat[close + 2 :].split()
                if len(fields) < 22:
                    continue
                try:
                    utime = int(fields[11])
                    stime = int(fields[12])
                    rss_pages = int(fields[21])
                except (IndexError, ValueError):
                    continue
                comm = stat[stat.find("(") + 1 : close]
                if comm.startswith("[") or comm.startswith("kworker") or comm.startswith("ksoftirq"):
                    continue  # kernel threads are noise for this panel
                rows[pid] = {
                    "pid": pid,
                    "name": comm,
                    "ticks": utime + stime,
                    "rss_bytes": rss_pages * 4096,
                }
            return rows

        first = snapshot()
        time.sleep(max(0.05, sample_seconds))
        second = snapshot()

        clock_ticks = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
        elapsed = max(1e-6, sample_seconds)
        cores = os.cpu_count() or 1

        results: List[Dict[str, Any]] = []
        for pid, row in second.items():
            before = first.get(pid)
            if before is None:
                continue
            delta = row["ticks"] - before["ticks"]
            cpu_percent = (delta / clock_ticks) / elapsed / cores * 100.0
            results.append(
                {
                    "pid": pid,
                    "name": row["name"],
                    "cpu_percent": round(max(0.0, min(100.0, cpu_percent)), 1),
                    "rss_bytes": row["rss_bytes"],
                    "rss_human": parsers.human_bytes(row["rss_bytes"]),
                }
            )

        results.sort(key=lambda r: (r["cpu_percent"], r["rss_bytes"]), reverse=True)
        return results[:limit]

    # -- aggregate ---------------------------------------------------------
    def snapshot(self) -> Dict[str, Any]:
        cpu = self.cpu_usage()
        freq = self.cpu_frequency()
        hwmon = self.hwmon_channels()
        net = self.network_rates()
        return {
            "cpu_usage_percent": cpu.get("usage_percent"),
            "cpu_per_core_percent": cpu.get("per_core_percent", []),
            "cpu_mhz": freq.get("average_mhz"),
            "cpu_per_core_mhz": freq.get("per_core_mhz", []),
            "hottest_celsius": hwmon.get("hottest_celsius"),
            "hottest_label": hwmon.get("hottest_label"),
            "temperatures": hwmon.get("temperatures", []),
            "fans": hwmon.get("fans", []),
            "network": net,
            "sensors_supported": hwmon.get("supported", False),
        }
