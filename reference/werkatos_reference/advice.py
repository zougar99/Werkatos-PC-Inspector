"""Deterministic advice engine.

Every recommendation here is the output of a rule that reads a measured value
and compares it to a documented threshold. There is no model, no network call
and no guessing: given the same evidence, the same advice comes out.

Each item states:

* ``evidence`` — the component, metric, value and the sysfs/Linux source it came
  from, so the user can check it themselves;
* ``confidence`` — ``measured`` when the number came from a real sample,
  ``inferred`` when the conclusion follows from a capability statement (for
  example "SMART is not readable without smartmontools");
* ``actions`` — steps for the human. **Nothing is ever executed automatically**:
  the frontend cannot run commands and the backend refuses destructive work
  without explicit consent, so advice stays advice.

Severity vocabulary matches the verdict engine: ``critical``, ``warning``,
``info``.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

# Thresholds are policy, not magic numbers, so they live in one place and are
# quoted in the rationale shown to the user.
THERMAL_WARNING_C = 85.0
THERMAL_CRITICAL_C = 92.0
BATTERY_WEAR_WARNING = 30.0
BATTERY_WEAR_CRITICAL = 60.0
MEMORY_PRESSURE_PERCENT = 90.0
SWAP_PRESSURE_PERCENT = 50.0
DISK_FREE_WARNING_PERCENT = 10.0
DISK_FREE_CRITICAL_PERCENT = 5.0
AER_CORRECTABLE_WARNING = 100
SLOW_SSD_READ_MB_S = 100.0

SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2}


def advice(
    identifier: str,
    severity: str,
    title: str,
    rationale: str,
    actions: List[str],
    evidence: Dict[str, Any],
    confidence: str = "measured",
) -> Dict[str, Any]:
    return {
        "id": identifier,
        "severity": severity,
        "title": title,
        "rationale": rationale,
        "actions": actions,
        "evidence": evidence,
        "confidence": confidence,
        # Written explicitly so no reader can believe the tool acts on its own.
        "automatically_applied": False,
    }


class AdviceEngine:
    """Turn an inventory plus evidence into a ranked list of next steps."""

    def __init__(
        self,
        inventory: Dict[str, Any],
        verdict: Optional[Dict[str, Any]] = None,
        changes: Optional[Dict[str, Any]] = None,
        results: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        self.inventory = inventory or {}
        self.verdict = verdict or {}
        self.changes = changes or {}
        self.results = results or []

    # -- helpers -----------------------------------------------------------
    def _component(self, name: str) -> Dict[str, Any]:
        return self.inventory.get(name) or {}

    def _result_metric(self, module: str, key: str) -> Optional[float]:
        for result in self.results:
            evidence = result.get("evidence") or {}
            if evidence.get("module") != module:
                continue
            value = (evidence.get("metrics") or {}).get(key)
            if isinstance(value, (int, float)):
                return float(value)
        return None

    # -- rules -------------------------------------------------------------
    def _failed_tests(self) -> List[Dict[str, Any]]:
        items = []
        for component in self.verdict.get("components") or []:
            if component.get("status") != "fail":
                continue
            items.append(
                advice(
                    "verdict.failed.%s" % component.get("component"),
                    "critical",
                    "%s failed its test" % component.get("label", component.get("component")),
                    "A real test produced failing evidence for this component. That is a measured "
                    "result, not a detection heuristic.",
                    [
                        "Open Tests & Reports and read the failing check.",
                        "Export the session report and attach it when asking for service.",
                    ],
                    {"component": component.get("component"), "status": "fail"},
                )
            )
        return items

    def _untested(self) -> List[Dict[str, Any]]:
        untested = [
            c for c in (self.verdict.get("components") or [])
            if c.get("status") == "not_tested" and c.get("supported")
        ]
        if not untested:
            return []
        names = ", ".join(c.get("label") or c.get("component") for c in untested[:5])
        return [
            advice(
                "verdict.untested",
                "info",
                "%d component(s) detected but never tested" % len(untested),
                "Detection is not a health verdict. Until a test runs, the honest state of %s is "
                "unknown." % names,
                ["Run Diagnostics → Standard to collect evidence for every testable component."],
                {"components": [c.get("component") for c in untested]},
                confidence="measured",
            )
        ]

    def _thermal(self) -> List[Dict[str, Any]]:
        cooling = self._component("cooling")
        hottest = cooling.get("hottest_celsius")
        if not isinstance(hottest, (int, float)):
            return []
        if hottest >= THERMAL_CRITICAL_C:
            severity = "critical"
        elif hottest >= THERMAL_WARNING_C:
            severity = "warning"
        else:
            return []
        return [
            advice(
                "cooling.hot",
                severity,
                "Hottest sensor is %.1f °C" % hottest,
                "The warning threshold is %.0f °C and the critical threshold is %.0f °C. Sustained "
                "temperatures above these shorten component life and trigger throttling."
                % (THERMAL_WARNING_C, THERMAL_CRITICAL_C),
                [
                    "Clean the intake and exhaust vents, then re-check.",
                    "Confirm every fan reports RPM under Monitoring.",
                    "Re-run Diagnostics → Cooling to measure headroom again.",
                ],
                {"component": "cooling", "metric": "hottest_celsius", "value": hottest, "source": cooling.get("source")},
            )
        ]

    def _battery(self) -> List[Dict[str, Any]]:
        battery = self._component("battery")
        if not battery.get("supported"):
            return []
        wear = battery.get("wear_percent")
        items = []
        if isinstance(wear, (int, float)) and wear >= BATTERY_WEAR_WARNING:
            severity = "critical" if wear >= BATTERY_WEAR_CRITICAL else "warning"
            items.append(
                advice(
                    "battery.wear",
                    severity,
                    "Battery has lost %.0f%% of its design capacity" % wear,
                    "Wear is measured as energy_full against energy_design from "
                    "/sys/class/power_supply. Above %.0f%% the runtime drop becomes noticeable; "
                    "above %.0f%% the pack usually needs replacing."
                    % (BATTERY_WEAR_WARNING, BATTERY_WEAR_CRITICAL),
                    [
                        "Check runtime on battery against your normal workload.",
                        "Replace the pack if runtime no longer covers your day.",
                    ],
                    {
                        "component": "battery",
                        "metric": "wear_percent",
                        "value": wear,
                        "source": battery.get("source"),
                    },
                )
            )
        cycles = battery.get("cycle_count")
        if isinstance(cycles, int) and cycles >= 800:
            items.append(
                advice(
                    "battery.cycles",
                    "info",
                    "%d charge cycles recorded" % cycles,
                    "Most consumer cells are rated for roughly 300–1000 cycles. This is context, "
                    "not a fault: wear percentage is the number that matters.",
                    ["No action needed while wear stays low."],
                    {"component": "battery", "metric": "cycle_count", "value": cycles},
                )
            )
        return items

    def _memory(self) -> List[Dict[str, Any]]:
        memory = self._component("memory")
        items = []
        usage = memory.get("usage_percent")
        if isinstance(usage, (int, float)) and usage >= MEMORY_PRESSURE_PERCENT:
            items.append(
                advice(
                    "memory.pressure",
                    "warning",
                    "Memory usage is at %.0f%%" % usage,
                    "Sustained pressure above %.0f%% forces the kernel to reclaim pages and makes "
                    "the machine feel slow even when the CPU is idle." % MEMORY_PRESSURE_PERCENT,
                    [
                        "Close the largest consumers shown under Monitoring → Processes.",
                        "Add RAM if this is your normal workload.",
                    ],
                    {"component": "memory", "metric": "usage_percent", "value": usage},
                )
            )
        swap_total = memory.get("swap_total_bytes") or 0
        swap_used = memory.get("swap_used_bytes") or 0
        if swap_total and swap_used / swap_total * 100.0 >= SWAP_PRESSURE_PERCENT:
            items.append(
                advice(
                    "memory.swap",
                    "info",
                    "%.0f%% of swap is in use" % (swap_used / swap_total * 100.0),
                    "Heavy swap use is a symptom of memory pressure, and on an SSD it also costs "
                    "write endurance.",
                    ["Reduce resident memory or enlarge swap deliberately."],
                    {"component": "memory", "metric": "swap_used_bytes", "value": swap_used},
                )
            )
        return items

    def _storage(self) -> List[Dict[str, Any]]:
        storage = self._component("storage")
        if not storage.get("supported"):
            return []
        items = []

        for filesystem in storage.get("filesystems") or []:
            used_percent = filesystem.get("used_percent")
            if not isinstance(used_percent, (int, float)):
                continue
            free_percent = 100.0 - used_percent
            if free_percent >= DISK_FREE_WARNING_PERCENT:
                continue
            severity = "critical" if free_percent <= DISK_FREE_CRITICAL_PERCENT else "warning"
            items.append(
                advice(
                    "storage.free_space.%s" % (filesystem.get("mount") or "root"),
                    severity,
                    "%s has %.0f%% free" % (filesystem.get("mount") or "the root filesystem", free_percent),
                    "Free space below %.0f%% makes writes slow and can break updates; below %.0f%% "
                    "the system may fail to log or boot cleanly."
                    % (DISK_FREE_WARNING_PERCENT, DISK_FREE_CRITICAL_PERCENT),
                    [
                        "Clear caches and old kernels, or move large files elsewhere.",
                        "Check the largest directories before deleting anything.",
                    ],
                    {
                        "component": "storage",
                        "metric": "used_percent",
                        "value": used_percent,
                        "source": "/proc/self/mounts + statvfs",
                    },
                )
            )

        read_speed = self._result_metric("storage", "read_mb_s")
        rotational = any((device.get("rotational") is False) for device in storage.get("devices") or [])
        if read_speed is not None and rotational and read_speed < SLOW_SSD_READ_MB_S:
            items.append(
                advice(
                    "storage.slow_reads",
                    "warning",
                    "Sequential read measured at %.0f MB/s" % read_speed,
                    "A healthy SATA SSD usually sustains several hundred MB/s; below %.0f MB/s "
                    "suggests a worn cell, a bad cable or a link running at the wrong speed."
                    % SLOW_SSD_READ_MB_S,
                    [
                        "Re-run the storage test to rule out a one-off measurement.",
                        "Check the drive's SMART attributes once smartmontools is installed.",
                    ],
                    {"component": "storage", "metric": "read_mb_s", "value": read_speed},
                )
            )
        return items

    def _pcie(self) -> List[Dict[str, Any]]:
        pcie = self._component("pcie")
        if not pcie.get("supported"):
            return []
        items = []

        for bdf in pcie.get("width_downgraded") or []:
            device = next((d for d in pcie.get("devices") or [] if d.get("bdf") == bdf), {})
            items.append(
                advice(
                    "pcie.width.%s" % bdf,
                    "warning",
                    "%s links at x%s but supports x%s"
                    % (bdf, device.get("current_link_width"), device.get("max_link_width")),
                    "Link width only shrinks when the slot, the riser or the card cannot provide "
                    "more lanes, so this is a real limitation rather than an idle power state.",
                    [
                        "Reseat the card and check the slot's lane allocation in the manual.",
                        "On a laptop, confirm no M.2 slot sharing is disabling lanes.",
                    ],
                    {
                        "component": "pcie",
                        "metric": "current_link_width",
                        "value": device.get("current_link_width"),
                        "source": "/sys/bus/pci/devices/%s/current_link_width" % bdf,
                    },
                )
            )

        fatal = pcie.get("aer_fatal_total") or 0
        correctable = pcie.get("aer_correctable_total") or 0
        if fatal:
            items.append(
                advice(
                    "pcie.aer_fatal",
                    "critical",
                    "%d fatal PCIe error(s) recorded" % fatal,
                    "Fatal AER errors mean a transaction could not be completed. Linux usually "
                    "resets the link; repeated occurrences point at a hardware or firmware fault.",
                    [
                        "Note the affected device under Hardware → PCIe.",
                        "Update the platform firmware, then re-run Diagnostics → PCIe.",
                    ],
                    {"component": "pcie", "metric": "aer_fatal_total", "value": fatal},
                )
            )
        elif correctable > AER_CORRECTABLE_WARNING:
            items.append(
                advice(
                    "pcie.aer_correctable",
                    "warning",
                    "%d correctable PCIe errors recorded" % correctable,
                    "Correctable errors are recovered automatically, but a climbing count usually "
                    "means a marginal cable, riser or slot.",
                    ["Reseat the card, then watch whether the counter keeps climbing."],
                    {"component": "pcie", "metric": "aer_correctable_total", "value": correctable},
                )
            )
        return items

    def _power(self) -> List[Dict[str, Any]]:
        power = self._component("power")
        items = []
        if power and not power.get("supported"):
            items.append(
                advice(
                    "power.no_telemetry",
                    "info",
                    "Package power cannot be measured here",
                    power.get("reason")
                    or "Neither RAPL nor a battery power node is exposed by this machine.",
                    ["This is a platform limitation, not a fault. Battery and thermal data still work."],
                    {"component": "power", "metric": "supported", "value": False},
                    confidence="inferred",
                )
            )
            return items

        policy = power.get("cpu_policy") or {}
        battery = self._component("battery")
        if policy.get("governor") == "performance" and battery.get("status") == "Discharging":
            items.append(
                advice(
                    "power.governor_on_battery",
                    "info",
                    "CPU governor is 'performance' while on battery",
                    "Measured from /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor. The "
                    "performance governor keeps clocks high regardless of load, which costs "
                    "runtime on battery.",
                    ["Switch to the balanced or powersave governor for battery use."],
                    {"component": "power", "metric": "governor", "value": "performance"},
                )
            )
        return items

    def _firmware(self) -> List[Dict[str, Any]]:
        firmware = self._component("firmware")
        items = []
        if firmware.get("secure_boot") is False:
            items.append(
                advice(
                    "firmware.secure_boot_off",
                    "info",
                    "Secure Boot is disabled",
                    "Read from /sys/firmware/efi/efivars. This is a choice, not a defect — but it "
                    "changes what an attacker can do with early boot code.",
                    ["Enable Secure Boot in firmware settings if your distribution supports it."],
                    {"component": "firmware", "metric": "secure_boot", "value": False},
                )
            )
        return items

    def _changes(self) -> List[Dict[str, Any]]:
        high = ((self.changes.get("by_severity") or {}).get("high")) or 0
        if not high:
            return []
        return [
            advice(
                "changes.structural",
                "info",
                "%d structural change(s) since the previous snapshot" % high,
                "Serial numbers, firmware versions, drivers or whole components changed. These are "
                "the changes that break comparisons between sessions.",
                ["Open the What Changed panel to see both sides of every change."],
                {"component": "system", "metric": "changes_high", "value": high},
            )
        ]

    # -- public ------------------------------------------------------------
    def items(self) -> List[Dict[str, Any]]:
        found: List[Dict[str, Any]] = []
        for rule in (
            self._failed_tests,
            self._thermal,
            self._battery,
            self._memory,
            self._storage,
            self._pcie,
            self._power,
            self._firmware,
            self._changes,
            self._untested,
        ):
            try:
                found.extend(rule())
            except Exception:  # a broken rule must never take the API down
                continue

        found.sort(key=lambda item: (SEVERITY_ORDER.get(item["severity"], 9), item["id"]))
        return found

    def report(self) -> Dict[str, Any]:
        items = self.items()
        counts = {"critical": 0, "warning": 0, "info": 0}
        for item in items:
            counts[item["severity"]] = counts.get(item["severity"], 0) + 1

        if counts["critical"]:
            headline = "%d critical finding(s) need attention now." % counts["critical"]
        elif counts["warning"]:
            headline = "%d recommendation(s) worth acting on." % counts["warning"]
        elif items:
            headline = "Nothing urgent — %d informational note(s)." % counts["info"]
        else:
            headline = "No recommendation: nothing measured crossed a threshold."

        return {
            "headline": headline,
            "counts": counts,
            "items": items,
            "total": len(items),
            "policy": {
                "mode": "deterministic-rules",
                "network_required": False,
                "thresholds": {
                    "thermal_warning_c": THERMAL_WARNING_C,
                    "thermal_critical_c": THERMAL_CRITICAL_C,
                    "battery_wear_warning_percent": BATTERY_WEAR_WARNING,
                    "battery_wear_critical_percent": BATTERY_WEAR_CRITICAL,
                    "memory_pressure_percent": MEMORY_PRESSURE_PERCENT,
                    "disk_free_warning_percent": DISK_FREE_WARNING_PERCENT,
                },
            },
        }
