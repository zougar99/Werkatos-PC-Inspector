"""Power and energy telemetry.

Two rules shape this module.

1. **Watts are a rate, not a reading.** An energy counter only becomes a watt
   figure once two samples are separated in time, so the first call returns
   ``None`` for every watt value. Reporting ``0 W`` because nothing has been
   measured yet would be a lie the user cannot detect.
2. **No tool, no guess.** RAPL is read from ``/sys/class/powercap`` when the
   kernel exposes it. If the machine does not, the answer is ``supported:
   False`` with the reason — never an estimate derived from CPU load.

Everything here is read-only sysfs. Nothing is written, no shell is involved.
"""

from __future__ import annotations

import os
import time
from typing import Any, Dict, List, Optional

POWERCAP = "/sys/class/powercap"
CPU_ROOT = "/sys/devices/system/cpu"
POWER_SUPPLY = "/sys/class/power_supply"
PLATFORM_PROFILE = "/sys/firmware/acpi/platform_profile"

MICRO = 1_000_000.0


def _read(path: str) -> Optional[str]:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read().strip()
    except (OSError, UnicodeError):
        return None


def _read_int(path: str) -> Optional[int]:
    value = _read(path)
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _read_float(path: str) -> Optional[float]:
    value = _read(path)
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _unsupported(reason: str) -> Dict[str, Any]:
    return {"detected": False, "supported": False, "reason": reason}


class PowerEngine:
    """Read energy counters and power policy, and turn them into watts."""

    def __init__(self, root: str = "/") -> None:
        base = "" if root == "/" else root.rstrip("/")
        self.powercap = base + POWERCAP
        self.cpu_root = base + CPU_ROOT
        self.power_supply = base + POWER_SUPPLY
        self.platform_profile_path = base + PLATFORM_PROFILE
        # zone path -> (energy_uj, monotonic timestamp of that sample)
        self._last: Dict[str, tuple] = {}

    # -- RAPL --------------------------------------------------------------
    def energy_zones(self) -> List[Dict[str, Any]]:
        """Every powercap zone that exposes a readable energy counter."""
        zones: List[Dict[str, Any]] = []
        try:
            entries = sorted(os.listdir(self.powercap))
        except OSError:
            return zones

        for entry in entries:
            base = os.path.join(self.powercap, entry)
            energy = _read_int(os.path.join(base, "energy_uj"))
            if energy is None:
                continue
            zones.append(
                {
                    "path": entry,
                    "zone": _read(os.path.join(base, "name")) or entry,
                    "energy_uj": energy,
                    # Used to correct counter wraparound; optional by kernel version.
                    "max_energy_range_uj": _read_int(os.path.join(base, "max_energy_range_uj")),
                }
            )
        return zones

    def sample(self) -> Dict[str, Any]:
        """Compute watts from the delta against the previous sample.

        The first call has no delta and therefore reports ``null``. Callers that
        want a guaranteed figure should use :meth:`measure`.
        """
        now = time.monotonic()
        zones = self.energy_zones()
        if not zones:
            return _unsupported(
                "No RAPL energy counters under /sys/class/powercap — the kernel or "
                "the platform does not expose package power on this machine."
            )

        readings: List[Dict[str, Any]] = []
        total = 0.0
        measured = 0
        for zone in zones:
            path = zone["path"]
            previous = self._last.get(path)
            self._last[path] = (zone["energy_uj"], now)

            watts: Optional[float] = None
            if previous is not None:
                previous_energy, previous_time = previous
                elapsed = now - previous_time
                delta = zone["energy_uj"] - previous_energy
                # A 32-bit microjoule counter wraps on busy machines; the kernel
                # publishes the range so the wrap can be corrected exactly.
                wrap = zone.get("max_energy_range_uj")
                if delta < 0 and wrap:
                    delta += wrap
                if delta < 0:
                    delta = 0
                if elapsed > 0.05:
                    watts = round(delta / MICRO / elapsed, 2)
                    total += watts
                    measured += 1

            readings.append(
                {
                    "zone": zone["zone"],
                    "path": path,
                    "watts": watts,
                    "energy_uj": zone["energy_uj"],
                }
            )

        return {
            "detected": True,
            "supported": True,
            "zones": readings,
            "total_watts": round(total, 2) if measured else None,
            "measured_zones": measured,
            "reason": None if measured else "First sample taken — watts need two samples in time.",
            "source": "/sys/class/powercap/*/energy_uj",
        }

    def measure(self, interval: float = 0.3) -> Dict[str, Any]:
        """Take a baseline, wait, then report real watts."""
        self.sample()
        time.sleep(max(0.1, min(interval, 2.0)))
        return self.sample()

    # -- battery power -----------------------------------------------------
    def battery_power(self) -> Dict[str, Any]:
        try:
            entries = sorted(os.listdir(self.power_supply))
        except OSError:
            return _unsupported("No /sys/class/power_supply on this machine.")

        batteries = [entry for entry in entries if entry.upper().startswith("BAT")]
        if not batteries:
            return _unsupported("No battery node under /sys/class/power_supply.")

        base = os.path.join(self.power_supply, batteries[0])
        watts = None
        power_now = _read_int(os.path.join(base, "power_now"))
        if power_now is not None:
            # sysfs exposes microwatts here on every kernel that implements it.
            watts = round(power_now / MICRO, 2)
        else:
            current = _read_int(os.path.join(base, "current_now"))
            voltage = _read_int(os.path.join(base, "voltage_now"))
            if current is not None and voltage is not None and voltage > 0:
                watts = round(current * voltage / 1e12, 2)

        return {
            "detected": True,
            "supported": True,
            "battery": batteries[0],
            "power_w": watts,
            "status": _read(os.path.join(base, "status")),
            "capacity_percent": _read_int(os.path.join(base, "capacity")),
            "reason": None if watts is not None else "This battery does not expose power_now or current_now.",
            "source": "/sys/class/power_supply/%s" % batteries[0],
        }

    # -- CPU power policy --------------------------------------------------
    def cpu_policy(self) -> Dict[str, Any]:
        governors = set()
        epp_values = set()
        drivers = set()

        cpu_dir = os.path.join(self.cpu_root, "cpu0")
        driver_link = os.path.join(cpu_dir, "cpufreq", "policy0", "driver")
        if os.path.islink(driver_link):
            drivers.add(os.path.basename(os.path.realpath(driver_link)))

        try:
            cpus = [name for name in os.listdir(self.cpu_root) if name.startswith("cpu") and name[3:].isdigit()]
        except OSError:
            cpus = []

        for name in cpus:
            policy = os.path.join(self.cpu_root, name, "cpufreq")
            governor = _read(os.path.join(policy, "scaling_governor"))
            if governor:
                governors.add(governor)
            epp = _read(os.path.join(policy, "energy_performance_preference"))
            if epp:
                epp_values.add(epp)

        profile = _read(self.platform_profile_path)
        available_profiles = _read(self.platform_profile_path + "_choices")

        if not governors and not profile:
            return _unsupported("No cpufreq governor and no ACPI platform profile are exposed.")

        return {
            "detected": True,
            "supported": True,
            "drivers": sorted(drivers),
            "governors": sorted(governors),
            "governor": sorted(governors)[0] if governors else None,
            "epp": sorted(epp_values)[0] if epp_values else None,
            "platform_profile": profile,
            "platform_profiles_available": available_profiles,
            "source": "/sys/devices/system/cpu/cpu*/cpufreq, /sys/firmware/acpi/platform_profile",
        }

    # -- combined view -----------------------------------------------------
    def snapshot(self) -> Dict[str, Any]:
        rapl = self.sample()
        battery = self.battery_power()
        policy = self.cpu_policy()
        supported = bool(rapl.get("supported") or battery.get("supported") or policy.get("supported"))

        reasons = [
            block.get("reason")
            for block in (rapl, battery, policy)
            if not block.get("supported") and block.get("reason")
        ]

        return {
            "detected": supported,
            "supported": supported,
            "rapl": rapl,
            "battery": battery,
            "cpu_policy": policy,
            # Instantaneous watts across every RAPL zone that produced a delta.
            "package_watts": rapl.get("total_watts"),
            "reason": None if supported else "; ".join(reasons) or "No power telemetry available.",
            "source": "/sys/class/powercap, /sys/class/power_supply, /sys/devices/system/cpu/cpu*/cpufreq",
        }

    def plateau(self, samples: int = 3, interval: float = 0.25) -> Dict[str, Any]:
        """Sample repeatedly and report the spread.

        A machine whose package power swings wildly at idle is usually fighting
        a thermal or power limit; a flat line is what a healthy idle state
        looks like. Only real samples are reported.
        """
        readings: List[float] = []
        for index in range(max(2, min(samples, 6))):
            if index:
                time.sleep(max(0.1, min(interval, 1.0)))
            sample = self.sample()
            watts = sample.get("total_watts")
            if watts is not None:
                readings.append(float(watts))

        if not readings:
            return {
                "available": False,
                "reason": "No RAPL zone produced two samples — package power is not measurable here.",
                "samples": [],
            }

        low = min(readings)
        high = max(readings)
        return {
            "available": True,
            "samples": [round(value, 2) for value in readings],
            "min_watts": round(low, 2),
            "max_watts": round(high, 2),
            "average_watts": round(sum(readings) / len(readings), 2),
            "spread_watts": round(high - low, 2),
            "spread_percent": round((high - low) / low * 100.0, 1) if low > 0 else None,
        }
