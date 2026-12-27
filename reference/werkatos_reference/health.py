"""Evidence-based health verdict engine.

The central promise of Werkatos PC Inspector is accuracy: the product must never
call a component "healthy" just because it was detected. A component is only
``ok`` when a real test produced passing evidence for it.

Verdict vocabulary (shared with contracts/openapi.yaml):

    ok             verified by a passing test
    attention      tested, but at least one check warned
    fail           tested and failed, or a critical signal (SMART FAILED, dead battery)
    not_supported  the machine does not expose this component at all
    not_tested     the component exists but has no test evidence yet
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

# Modules produced by the orchestrator -> component they provide evidence for.
MODULE_TO_COMPONENT = {
    "cpu": "cpu",
    "memory": "memory",
    "storage": "storage",
    "gpu": "gpu",
    "battery": "battery",
    "network": "network",
    "display": "display",
    "cooling": "cooling",
    "input": "input",
    "audio": "audio",
    "motherboard": "motherboard",
    "firmware": "firmware",
    "system": "system",
    "power": "power",
    "pcie": "pcie",
}

# Human labels for metric keys so the UI never shows raw snake_case.
METRIC_LABELS = {
    "cpu_usage_percent": ("CPU usage", "%"),
    "pattern_mb_s": ("Pattern", "MB/s"),
    "memory_written_mb": ("Pattern size", "MB"),
    "read_mb_s": ("Read", "MB/s"),
    "write_mb_s": ("Write", "MB/s"),
    "smart_health": ("SMART health", None),
    "wear_percent": ("Wear", "%"),
    "health_percent": ("Battery health", "%"),
    "cycle_count": ("Cycles", None),
    "gateway_latency_ms": ("Gateway", "ms"),
    "interfaces_up": ("Interfaces up", None),
    "hottest_celsius": ("Hottest sensor", "°C"),
    "thermal_headroom": ("Thermal headroom", "°C"),
    "per_core_spread": ("Core spread", "%"),
    "connected_count": ("Connected", None),
    "device_count": ("Devices", None),
    "card_count": ("Cards", None),
    "load_1": ("Load (1 min)", None),
    "cores_sampled": ("Cores sampled", None),
    "samples": ("Samples", None),
    "package_watts": ("Package power", "W"),
    "idle_spread_watts": ("Idle spread", "W"),
    "battery_power_w": ("Battery draw", "W"),
    "link_devices": ("PCIe links", None),
    "width_downgraded": ("Downgraded links", None),
    "aer_correctable_total": ("AER correctable", None),
    "aer_fatal_total": ("AER fatal", None),
}

# Metric keys that are pure noise at zero and should not be shown as chips.
NOISE_WHEN_ZERO = {"cpu_usage_percent", "per_core_spread"}

COMPONENT_LABELS = {
    "system": "System",
    "cpu": "CPU",
    "gpu": "GPU",
    "memory": "Memory",
    "storage": "Storage",
    "battery": "Battery",
    "motherboard": "Motherboard",
    "firmware": "Firmware",
    "network": "Network",
    "usb": "USB",
    "audio": "Audio",
    "display": "Display",
    "input": "Input Devices",
    "cooling": "Cooling",
    "pci": "PCI / PCIe",
    "pcie": "PCIe Links",
    "power": "Power",
}

STATUS_LABELS = {
    "ok": "OK",
    "attention": "Attention",
    "fail": "Fail",
    "not_supported": "Not Supported",
    "not_tested": "Not Tested",
}


def humanise_metric(key: str, value: Any) -> Optional[Dict[str, Any]]:
    """Turn a raw metric key/value into a display chip, or ``None`` to skip it."""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if not isinstance(value, (int, float)):
        text = str(value)
        return {"key": key, "label": METRIC_LABELS.get(key, (key, None))[0], "value": text, "unit": None}
    if value == 0 and key in NOISE_WHEN_ZERO:
        return None

    label, unit = METRIC_LABELS.get(key, (key.replace("_", " ").capitalize(), None))
    if key in ("memory_written_mb", "pattern_mb_s", "read_mb_s", "write_mb_s"):
        text = "%.1f" % value
    elif key in ("wear_percent", "health_percent", "cpu_usage_percent", "per_core_spread", "thermal_headroom"):
        text = "%.1f" % value
    elif isinstance(value, float) and not float(value).is_integer():
        text = "%.1f" % value
    else:
        text = "%d" % int(value)
    return {"key": key, "label": label, "value": text, "unit": unit}


def _last_test_block(result: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not result:
        return None
    evidence = result.get("evidence") or {}
    chips: List[Dict[str, Any]] = []
    for key, value in (evidence.get("metrics") or {}).items():
        chip = humanise_metric(key, value)
        if chip:
            chips.append(chip)
    return {
        "session_id": result.get("session_id"),
        "verdict": result.get("verdict"),
        "profile": evidence.get("profile") or result.get("profile"),
        "created_at": result.get("created_at"),
        "checks_passed": result.get("checks_passed"),
        "checks_total": result.get("checks_total"),
        "chips": chips[:4],
    }


class HealthEngine:
    """Combine a hardware inventory with test evidence into a verdict."""

    def __init__(self, inventory: Dict[str, Any], latest_results: Dict[str, Dict[str, Any]]) -> None:
        self.inventory = inventory or {}
        self.results = latest_results or {}

    # -- component evaluation ---------------------------------------------
    def _component(self, component: str) -> Dict[str, Any]:
        label = COMPONENT_LABELS.get(component, component.title())
        data = self.inventory.get(component) or {}
        supported = bool(data.get("supported"))
        result = self.results.get(component)

        entry: Dict[str, Any] = {
            "component": component,
            "label": label,
            "supported": supported,
            "last_test": _last_test_block(result),
        }

        if not supported:
            entry.update(
                {
                    "status": "not_supported",
                    "status_label": STATUS_LABELS["not_supported"],
                    "summary": data.get("reason") or "Not exposed by this machine — no evidence source.",
                    "testable": False,
                }
            )
            return entry

        if result is None:
            entry.update(
                {
                    "status": "not_tested",
                    "status_label": STATUS_LABELS["not_tested"],
                    "summary": "Hardware detected but never tested — detection alone is not a health verdict.",
                    "testable": True,
                }
            )
            return entry

        verdict = (result.get("verdict") or "NOT_TESTED").upper()
        checks_total = result.get("checks_total") or 0
        checks_passed = result.get("checks_passed") or 0

        if verdict == "PASS":
            entry.update(
                {
                    "status": "ok",
                    "status_label": STATUS_LABELS["ok"],
                    "summary": "Verified by a passing test (%d/%d checks)." % (checks_passed, checks_total),
                    "testable": True,
                }
            )
        elif verdict == "WARNING":
            failed = max(0, checks_total - checks_passed)
            entry.update(
                {
                    "status": "attention",
                    "status_label": STATUS_LABELS["attention"],
                    "summary": "%d of %d checks did not pass." % (failed or 1, checks_total or 1),
                    "testable": True,
                }
            )
        elif verdict == "FAIL":
            entry.update(
                {
                    "status": "fail",
                    "status_label": STATUS_LABELS["fail"],
                    "summary": "Test failed — see the failing checks in Tests & Reports.",
                    "testable": True,
                }
            )
        else:
            # NOT_SUPPORTED / NOT_TESTED from the test itself.
            entry.update(
                {
                    "status": "not_tested",
                    "status_label": STATUS_LABELS["not_tested"],
                    "summary": result.get("evidence", {}).get("summary")
                    or "The test produced no usable evidence for this component.",
                    "testable": True,
                }
            )
        return entry

    def components(self) -> List[Dict[str, Any]]:
        order = [
            "cpu", "gpu", "memory", "storage", "battery", "motherboard", "firmware",
            "network", "display", "cooling", "input", "audio", "pcie", "power",
        ]
        return [self._component(name) for name in order]

    # -- overall verdict ---------------------------------------------------
    def verdict(self) -> Dict[str, Any]:
        components = self.components()
        testable = [c for c in components if c["supported"]]
        verified = [c for c in testable if c["status"] in ("ok", "attention", "fail")]

        coverage = round(len(verified) / len(testable) * 100.0, 1) if testable else 0.0

        fails = [c["component"] for c in testable if c["status"] == "fail"]
        attentions = [c["component"] for c in testable if c["status"] == "attention"]
        untested = [c["component"] for c in testable if c["status"] == "not_tested"]

        if fails:
            state = "problem_found"
            headline = "Problem Found"
            detail = "A test failed on: %s." % ", ".join(COMPONENT_LABELS.get(c, c) for c in fails)
        elif attentions and not untested:
            state = "attention_needed"
            headline = "Attention Needed"
            detail = "All components were tested. Review required for: %s." % ", ".join(
                COMPONENT_LABELS.get(c, c) for c in attentions
            )
        elif attentions:
            state = "attention_needed"
            headline = "Attention Needed"
            detail = "Review required for %s; %d component(s) are still untested." % (
                ", ".join(COMPONENT_LABELS.get(c, c) for c in attentions),
                len(untested),
            )
        elif untested:
            state = "not_fully_tested"
            headline = "Not Fully Tested"
            detail = "%d component(s) have no test evidence yet: %s." % (
                len(untested),
                ", ".join(COMPONENT_LABELS.get(c, c) for c in untested),
            )
        else:
            state = "no_problems_detected"
            headline = "No Problems Detected"
            detail = "Every testable component passed a real test."

        # What the user should press next, computed here so every frontend shows
        # the same instruction instead of inventing its own.
        if fails:
            next_action = "Open Tests & Reports and read the failing checks for %s." % ", ".join(
                COMPONENT_LABELS.get(c, c) for c in fails
            )
        elif untested:
            next_action = "Run the full diagnostic to collect evidence for %d component(s): %s." % (
                len(untested),
                ", ".join(COMPONENT_LABELS.get(c, c) for c in untested),
            )
        elif attentions:
            next_action = "Review the attention items: %s." % ", ".join(
                COMPONENT_LABELS.get(c, c) for c in attentions
            )
        else:
            next_action = "Nothing to do: every testable component passed a real test."

        return {
            "state": state,
            "headline": headline,
            "detail": detail,
            "next_action": next_action,
            "untested_components": untested,
            "attention_components": attentions,
            "coverage_percent": coverage,
            "verified_count": len(verified),
            "testable_count": len(testable),
            "not_supported_count": len(components) - len(testable),
            "counts": {
                "ok": sum(1 for c in components if c["status"] == "ok"),
                "attention": len(attentions),
                "fail": len(fails),
                "not_tested": sum(1 for c in components if c["status"] == "not_tested"),
                "not_supported": sum(1 for c in components if c["status"] == "not_supported"),
            },
            "components": components,
            "generated_from": "inventory + stored test evidence",
        }
