"""Semantic change detection between hardware snapshots.

"Nothing changed" is the answer users rarely get from support tools, and yet it
is the question that solves most cases: *did the machine behave like this
yesterday?*. This module compares two inventories structurally instead of
comparing their JSON strings.

Design rules:

* **Volatile values are excluded.** Uptime, usage percentages, live clocks and
  throughput change every second; reporting them as "changes" would drown the
  one line that matters.
* **Every entry keeps both sides.** The UI can show "16 GB -> 8 GB" rather than
  a vague "memory changed".
* **Severity is derived from what changed, not from how large it is.** A
  firmware version bump matters; a disk that grew by 200 MB does not.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

# Values that are expected to move on every read.
VOLATILE_KEYS = {
    "uptime_seconds",
    "load",
    "usage_percent",
    "used_bytes",
    "available_bytes",
    "free_bytes",
    "current_mhz",
    "current_link_speed",
    "current_link_width",
    "per_core_percent",
    "per_core_mhz",
    "temperature_c",
    "hottest_celsius",
    "hottest_label",
    "thermal_headroom",
    "watts",
    "energy_uj",
    "power_w",
    "package_watts",
    "total_watts",
    "samples",
    "measured_zones",
    "speed_mbps",
    "rx_bytes",
    "tx_bytes",
    "timestamp",
    "created_at",
    "generated_at",
    "generated_from",
    "recorded_at",
    "sampled_at",
    "readings",
    "processes",
    "generated_by",
    "cached_at",
    "latency_ms",
    "count",
    "power_state",
    # Live memory and disk accounting: real values, but they move by themselves
    # and are not a change in the machine.
    "buffers_bytes",
    "cached_bytes",
    "used_human",
    "free_human",
    "total_human",
    "size_human",
    "used_percent",
    "swap_used_bytes",
    "capacity_percent",
    "power_now_uw",
    "eta_seconds",
    "status",
    "cycle_count",
}

# Keys whose change means "the machine is not the machine it was".
HIGH_SEVERITY_KEYS = {
    "serial",
    "firmware",
    "bios",
    "bios_version",
    "version",
    "driver",
    "kernel",
    "model",
    "vendor",
    "product_name",
    "board_name",
    "hostname",
    "architecture",
    "boot_mode",
    "secure_boot",
    # A component appearing or disappearing is structural, whatever its name.
    "supported",
    "detected",
}

MEDIUM_SEVERITY_KEYS = {
    "total_bytes",
    "size_bytes",
    "capacity_percent",
    "health_percent",
    "wear_percent",
    "logical_cores",
    "physical_cores",
    "speed_mhz",
    "modules",
    "devices",
}

# Used to match list entries between snapshots.
IDENTITY_KEYS = ("bdf", "name", "device", "zone", "id", "model", "mount", "port", "interface", "chip", "label")


def _identity(item: Any) -> Optional[str]:
    if not isinstance(item, dict):
        return None
    for key in IDENTITY_KEYS:
        value = item.get(key)
        if isinstance(value, str) and value:
            return "%s=%s" % (key, value)
    return None


def _severity(path: str, kind: str) -> str:
    leaf = path.rsplit(".", 1)[-1].split("[", 1)[0]
    if leaf in HIGH_SEVERITY_KEYS:
        return "high"
    if kind in ("added", "removed"):
        # A component appearing or disappearing is structural, not cosmetic.
        return "high" if path.count(".") <= 1 else "medium"
    if leaf in MEDIUM_SEVERITY_KEYS:
        return "medium"
    return "info"


def _short(value: Any, limit: int = 60) -> Any:
    """Keep diff entries small enough to render; complex values are summarised."""
    if isinstance(value, (dict, list)):
        if isinstance(value, list):
            names = [item.get("name") or item.get("bdf") or item.get("zone") for item in value if isinstance(item, dict)]
            names = [name for name in names if name]
            if names and len(names) <= 4 and all(isinstance(n, str) for n in names):
                return ", ".join(names)
            return "%d item(s)" % len(value)
        keys = sorted(value.keys())
        return "{%s}" % ", ".join(keys[:4]) + ("…" if len(keys) > 4 else "") if keys else "{}"
    if isinstance(value, str) and len(value) > limit:
        return value[: limit - 1] + "…"
    return value


def compare(previous: Any, current: Any, path: str = "") -> List[Dict[str, Any]]:
    """Structural diff of two JSON-shaped inventories."""
    entries: List[Dict[str, Any]] = []
    _walk(previous, current, path, entries, depth=0)
    return entries


def _walk(previous: Any, current: Any, path: str, entries: List[Dict[str, Any]], depth: int) -> None:
    if depth > 10:
        return

    if isinstance(previous, dict) and isinstance(current, dict):
        for key in sorted(set(previous) | set(current)):
            child = "%s.%s" % (path, key) if path else key
            if key in VOLATILE_KEYS:
                continue
            if key not in previous:
                entries.append(_entry(child, "added", None, current[key]))
            elif key not in current:
                entries.append(_entry(child, "removed", previous[key], None))
            else:
                _walk(previous[key], current[key], child, entries, depth + 1)
        return

    if isinstance(previous, list) and isinstance(current, list):
        if not any(isinstance(item, (dict, list)) for item in previous + current):
            if previous != current:
                entries.append(_entry(path, "changed", previous, current))
            return

        before: Dict[str, Any] = {}
        after: Dict[str, Any] = {}
        for index, item in enumerate(previous):
            before[_identity(item) or "index=%d" % index] = item
        for index, item in enumerate(current):
            after[_identity(item) or "index=%d" % index] = item

        for key in sorted(set(before) | set(after)):
            child = "%s[%s]" % (path, key)
            if key not in before:
                entries.append(_entry(child, "added", None, after[key]))
            elif key not in after:
                entries.append(_entry(child, "removed", before[key], None))
            else:
                _walk(before[key], after[key], child, entries, depth + 1)
        return

    if previous != current:
        entries.append(_entry(path, "changed", previous, current))


def _entry(path: str, kind: str, previous: Any, current: Any) -> Dict[str, Any]:
    return {
        "path": path,
        "kind": kind,
        "severity": _severity(path, kind),
        "previous": _short(previous),
        "current": _short(current),
    }


def component_of(path: str) -> str:
    return path.split(".", 1)[0].split("[", 1)[0] or "system"


def summarise(entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Counts and a one-line headline the dashboard can print as-is."""
    high = [e for e in entries if e["severity"] == "high"]
    medium = [e for e in entries if e["severity"] == "medium"]
    components = sorted({component_of(e["path"]) for e in entries})

    if not entries:
        headline = "No hardware changes since the previous snapshot."
    elif high:
        headline = "%d structural change(s) since the previous snapshot — %s." % (
            len(high),
            ", ".join(sorted({component_of(e["path"]) for e in high}))[:120],
        )
    else:
        headline = "%d minor change(s) since the previous snapshot." % len(entries)

    return {
        "total": len(entries),
        "by_severity": {"high": len(high), "medium": len(medium), "info": len(entries) - len(high) - len(medium)},
        "components": components,
        "headline": headline,
        "entries": entries,
    }


class ChangeEngine:
    """Compare snapshots and describe what moved."""

    def between(self, previous: Optional[Dict[str, Any]], current: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        if not previous or not current:
            return {
                "available": False,
                "reason": "A second snapshot is needed before anything can be compared.",
                "entries": [],
                "total": 0,
            }
        entries = compare(previous, current)
        summary = summarise(entries)
        summary["available"] = True
        summary["reason"] = None
        return summary

    def since(self, snapshots: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Compare a newest-first list of stored snapshots pairwise.

        Produces a timeline whose first entry is the most recent comparison,
        which is what the "What changed?" panel renders.
        """
        timeline: List[Dict[str, Any]] = []
        for index in range(len(snapshots) - 1):
            newer = snapshots[index]
            older = snapshots[index + 1]
            summary = self.between(older.get("payload"), newer.get("payload"))
            if not summary.get("available"):
                continue
            timeline.append(
                {
                    "from": {"id": older.get("id"), "created_at": older.get("created_at")},
                    "to": {"id": newer.get("id"), "created_at": newer.get("created_at")},
                    "total": summary["total"],
                    "by_severity": summary["by_severity"],
                    "headline": summary["headline"],
                    "entries": summary["entries"][:25],
                }
            )

        if not timeline:
            latest = self.between(
                snapshots[0].get("payload") if len(snapshots) > 1 else None,
                snapshots[0].get("payload") if snapshots else None,
            )
            return {
                "available": False,
                "reason": latest.get("reason") or "No comparable snapshots stored yet.",
                "timeline": [],
            }

        return {"available": True, "reason": None, "timeline": timeline, "latest": timeline[0]}
