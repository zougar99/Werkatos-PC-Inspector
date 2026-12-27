"""Pure parsing helpers for Werkatos PC Inspector.

Every function in this module takes raw text (the contents of a /proc or /sys
file) and returns plain Python data. Nothing here touches the filesystem, which
keeps the logic unit-testable against fixtures and reusable by the Rust port.

Rule of this codebase: if a value cannot be read, it is reported as ``None`` or
the device is reported ``not_supported``. We never invent hardware values.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------------------
# /proc/meminfo
# ---------------------------------------------------------------------------


def parse_meminfo(text: str) -> Dict[str, Any]:
    """Parse /proc/meminfo into byte counts.

    MemTotal/MemAvailable are the only fields we rely on for utilisation.
    Missing fields stay ``None`` rather than defaulting to zero, so the API can
    distinguish "no swap" from "could not read swap".
    """
    raw: Dict[str, int] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, _, rest = line.partition(":")
        parts = rest.split()
        if not parts:
            continue
        try:
            value = int(parts[0])
        except ValueError:
            continue
        # meminfo values are in kB unless the unit says otherwise.
        raw[key.strip()] = value * 1024

    total = raw.get("MemTotal")
    available = raw.get("MemAvailable")
    free = raw.get("MemFree")
    buffers = raw.get("Buffers") or 0
    cached = raw.get("Cached") or 0

    used = None
    if total is not None and available is not None:
        used = max(0, total - available)
    elif total is not None and free is not None:
        used = max(0, total - free - buffers - cached)

    usage_percent = None
    if total and used is not None:
        usage_percent = round(used / total * 100.0, 1)

    swap_total = raw.get("SwapTotal")
    swap_free = raw.get("SwapFree")
    swap_used = None
    if swap_total is not None and swap_free is not None:
        swap_used = max(0, swap_total - swap_free)

    return {
        "total_bytes": total,
        "used_bytes": used,
        "available_bytes": available,
        "free_bytes": free,
        "buffers_bytes": buffers or None,
        "cached_bytes": cached or None,
        "usage_percent": usage_percent,
        "swap_total_bytes": swap_total,
        "swap_used_bytes": swap_used,
    }


# ---------------------------------------------------------------------------
# /proc/cpuinfo
# ---------------------------------------------------------------------------


def parse_cpuinfo(text: str) -> Dict[str, Any]:
    """Extract CPU identity from /proc/cpuinfo.

    Physical core count is derived from unique (physical id, core id) pairs,
    because the number of "processor" blocks counts hyperthreads, not cores.
    """
    blocks: List[Dict[str, str]] = []
    current: Dict[str, str] = {}

    for line in text.splitlines():
        if not line.strip():
            if current:
                blocks.append(current)
                current = {}
            continue
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        current[key.strip().lower()] = value.strip()
    if current:
        blocks.append(current)

    if not blocks:
        return {
            "model": None,
            "vendor": None,
            "logical_cores": 0,
            "physical_cores": None,
            "architecture": None,
        }

    first = blocks[0]
    model = first.get("model name") or first.get("cpu model") or first.get("processor")
    # ARM kernels put the human name in "Hardware"/"Model".
    if model is None or model.isdigit():
        model = first.get("hardware") or first.get("model") or model

    physical = set()
    for block in blocks:
        phys_id = block.get("physical id")
        core_id = block.get("core id")
        if phys_id is not None and core_id is not None:
            physical.add((phys_id, core_id))

    base_mhz = None
    for key in ("cpu mhz", "clock", "bogomips"):
        value = first.get(key)
        if value:
            try:
                base_mhz = float(value)
                break
            except ValueError:
                continue

    return {
        "model": model,
        "vendor": first.get("vendor_id") or first.get("cpu implementer"),
        "logical_cores": len(blocks),
        "physical_cores": len(physical) if physical else None,
        "base_mhz": round(base_mhz, 1) if base_mhz else None,
        "architecture": first.get("cpu architecture"),
        "cache_size": first.get("cache size"),
        "flags": sorted(first.get("flags", "").split()) if first.get("flags") else [],
    }


# ---------------------------------------------------------------------------
# /proc/stat  (CPU utilisation deltas)
# ---------------------------------------------------------------------------


def parse_proc_stat(text: str) -> Dict[str, Dict[str, int]]:
    """Return per-CPU jiffy counters: {"cpu": {...}, "cpu0": {...}}.

    Each entry holds ``total`` (sum of all fields) and ``idle``
    (idle + iowait), which is all we need for a delta-based utilisation.
    """
    result: Dict[str, Dict[str, int]] = {}
    for line in text.splitlines():
        if not line.startswith("cpu"):
            continue
        parts = line.split()
        label = parts[0]
        try:
            values = [int(v) for v in parts[1:]]
        except ValueError:
            continue
        if len(values) < 4:
            continue
        # user nice system idle iowait irq softirq steal guest guest_nice
        idle = values[3] + (values[4] if len(values) > 4 else 0)
        total = sum(values[:8])
        result[label] = {"total": total, "idle": idle}
    return result


def cpu_usage_delta(
    previous: Dict[str, Dict[str, int]], current: Dict[str, Dict[str, int]]
) -> Dict[str, Any]:
    """Compute utilisation percentages between two /proc/stat snapshots."""

    def percent(label: str) -> Optional[float]:
        before = previous.get(label)
        after = current.get(label)
        if not before or not after:
            return None
        d_total = after["total"] - before["total"]
        d_idle = after["idle"] - before["idle"]
        if d_total <= 0:
            return None
        usage = (d_total - d_idle) / d_total * 100.0
        return round(max(0.0, min(100.0, usage)), 1)

    overall = percent("cpu")
    per_core: List[float] = []
    index = 0
    while True:
        value = percent("cpu%d" % index)
        if value is None:
            break
        per_core.append(value)
        index += 1

    return {"usage_percent": overall, "per_core_percent": per_core}


# ---------------------------------------------------------------------------
# /sys/class/dmi/id/*
# ---------------------------------------------------------------------------

DMI_FIELDS = {
    "sys_vendor": "system_vendor",
    "product_name": "product_name",
    "product_version": "product_version",
    "board_vendor": "board_vendor",
    "board_name": "board_name",
    "bios_vendor": "bios_vendor",
    "bios_version": "bios_version",
    "bios_date": "bios_date",
}


def parse_dmi(values: Dict[str, str]) -> Dict[str, Any]:
    """Normalise DMI/SMBIOS strings supplied by the caller.

    DMI strings from firmware are frequently padded with spaces or set to
    placeholder values like "To Be Filled By O.E.M."; those are dropped because
    they are not evidence of anything useful.
    """
    placeholders = {
        "to be filled by o.e.m.",
        "system manufacturer",
        "system product name",
        "default string",
        "not specified",
        "none",
        "unknown",
        "",
    }

    result: Dict[str, Any] = {}
    for source, target in DMI_FIELDS.items():
        raw = values.get(source)
        if raw is None:
            continue
        cleaned = " ".join(str(raw).split()).strip()
        if cleaned.lower() in placeholders:
            continue
        result[target] = cleaned

    return result


# ---------------------------------------------------------------------------
# /sys/block/* and /proc/mounts
# ---------------------------------------------------------------------------

VIRTUAL_BLOCK_PREFIXES = ("loop", "ram", "zram", "dm-", "md", "sr")


def classify_block_device(name: str, rotational: Optional[int], removable: Optional[int]) -> str:
    """Map a kernel block device name to a human transport/family label."""
    if name.startswith("nvme"):
        return "NVMe"
    if name.startswith("mmcblk"):
        return "eMMC"
    if name.startswith("sr"):
        return "Optical"
    if name.startswith(("loop", "ram", "zram", "dm-", "md")):
        return "Virtual"
    if removable == 1:
        return "USB / Removable"
    if rotational == 1:
        return "HDD"
    if rotational == 0:
        return "SSD"
    return "Unknown"


def parse_block_sizes(sectors: Optional[int]) -> Optional[int]:
    """Convert a 512-byte-sector count to bytes."""
    if sectors is None:
        return None
    return int(sectors) * 512


_DEV_PATH = re.compile(r"/dev/(?P<dev>[A-Za-z0-9]+)")


def parse_mounts(text: str) -> Dict[str, List[str]]:
    """Map base block device name -> mount points, from /proc/mounts."""
    mounts: Dict[str, List[str]] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        source, target = parts[0], parts[1]
        if not source.startswith("/dev/"):
            continue
        match = _DEV_PATH.match(source)
        if not match:
            continue
        # /dev/nvme0n1p2 -> nvme0n1 ; /dev/sda1 -> sda
        dev = match.group("dev")
        base = re.sub(r"p?\d+$", "", dev) if not dev.startswith("nvme") else re.sub(r"p\d+$", "", dev)
        mounts.setdefault(base, []).append(target)
    return mounts


# ---------------------------------------------------------------------------
# /sys/class/hwmon  (temperatures, fans, voltages)
# ---------------------------------------------------------------------------


def parse_hwmon_channel(channel: str, raw_value: str) -> Optional[Dict[str, Any]]:
    """Decode one hwmon channel reading into a normalised measurement.

    hwmon reports millidegrees, millivolts and microwatts. Values equal to zero
    are treated as "channel exposed but not reading" and returned as ``None``
    value rather than as a real 0 degrees reading.
    """
    try:
        value = int(raw_value.strip())
    except (ValueError, AttributeError):
        return None

    if channel.startswith("temp"):
        kind, unit, scale = "temperature", "celsius", 1000.0
    elif channel.startswith("fan"):
        kind, unit, scale = "fan", "rpm", 1.0
    elif channel.startswith("in"):
        kind, unit, scale = "voltage", "volt", 1000.0
    elif channel.startswith("power"):
        kind, unit, scale = "power", "watt", 1_000_000.0
    else:
        return None

    scaled = round(value / scale, 2)
    return {
        "channel": channel,
        "kind": kind,
        "unit": unit,
        "value": scaled if value != 0 else None,
    }


# ---------------------------------------------------------------------------
# /proc/bus/input/devices
# ---------------------------------------------------------------------------


def parse_input_devices(text: str) -> List[Dict[str, Any]]:
    """Parse /proc/bus/input/devices into device records with a guessed kind."""
    devices: List[Dict[str, Any]] = []
    current: Dict[str, Any] = {}

    def flush() -> None:
        if not current:
            return
        name = current.get("name")
        handlers = current.get("handlers", [])
        kind = "unknown"
        lowered = (name or "").lower()
        if "kbd" in handlers or "keyboard" in lowered:
            kind = "keyboard"
        elif "mouse" in handlers or "mouse" in lowered or "touchpad" in lowered:
            kind = "pointer"
        elif "event" in handlers and ("button" in lowered or "power" in lowered):
            kind = "button"
        devices.append(
            {
                "name": name,
                "bus": current.get("bus"),
                "vendor": current.get("vendor"),
                "product": current.get("product"),
                "handlers": handlers,
                "kind": kind,
            }
        )

    for line in text.splitlines():
        if not line.strip():
            flush()
            current = {}
            continue
        if line.startswith("I:"):
            for token in line[2:].split():
                if "=" in token:
                    key, _, value = token.partition("=")
                    current[key.lower()] = value
        elif line.startswith("N:"):
            _, _, value = line.partition("=")
            current["name"] = value.strip().strip('"')
        elif line.startswith("H:"):
            _, _, value = line.partition("=")
            current["handlers"] = value.split()
    flush()
    return devices


# ---------------------------------------------------------------------------
# /proc/asound/cards  and  /sys/class/drm
# ---------------------------------------------------------------------------


def parse_asound_cards(text: str) -> List[Dict[str, Any]]:
    """Parse /proc/asound/cards.

    Format is::

         0 [PCH            ]: HDA-Intel - HDA Intel PCH
                              HDA Intel PCH at 0xf7f10000 irq 30
    """
    cards: List[Dict[str, Any]] = []
    pattern = re.compile(r"^\s*(\d+)\s+\[([^\]]*)\]:\s+(\S+)\s+-\s+(.*)$")
    for line in text.splitlines():
        match = pattern.match(line)
        if not match:
            continue
        cards.append(
            {
                "index": int(match.group(1)),
                "id": match.group(2).strip(),
                "driver": match.group(3).strip(),
                "description": match.group(4).strip(),
            }
        )
    return cards


def parse_drm_connector(name: str, status: Optional[str], enabled: Optional[str], modes: str) -> Dict[str, Any]:
    """Normalise a DRM connector entry (display output)."""
    return {
        "name": name,
        "status": (status or "unknown").strip() or "unknown",
        "connected": (status or "").strip() == "connected",
        "enabled": (enabled or "").strip(),
        "modes": [m.strip() for m in modes.splitlines() if m.strip()],
    }


# ---------------------------------------------------------------------------
# Network counters
# ---------------------------------------------------------------------------


def parse_net_counters(rx_bytes: int, tx_bytes: int) -> Dict[str, int]:
    return {"rx_bytes": rx_bytes, "tx_bytes": tx_bytes}


def compute_rates(
    previous: Optional[Dict[str, int]], current: Dict[str, int], elapsed_seconds: float
) -> Dict[str, Optional[int]]:
    """Convert cumulative counters into per-second rates.

    The first sample has no baseline, so rates are ``None`` — an honest "not
    measured yet" instead of a fake zero.
    """
    if previous is None or elapsed_seconds <= 0:
        return {"rx_bps": None, "tx_bps": None}
    rx = max(0, current["rx_bytes"] - previous["rx_bytes"])
    tx = max(0, current["tx_bytes"] - previous["tx_bytes"])
    return {
        "rx_bps": int(rx / elapsed_seconds),
        "tx_bps": int(tx / elapsed_seconds),
    }


# ---------------------------------------------------------------------------
# /proc/uptime, /proc/loadavg, /proc/version
# ---------------------------------------------------------------------------


def parse_uptime(text: str) -> Optional[int]:
    parts = text.split()
    if not parts:
        return None
    try:
        return int(float(parts[0]))
    except ValueError:
        return None


def parse_loadavg(text: str) -> Dict[str, Optional[float]]:
    parts = text.split()
    if len(parts) < 3:
        return {"load_1": None, "load_5": None, "load_15": None}
    try:
        return {
            "load_1": float(parts[0]),
            "load_5": float(parts[1]),
            "load_15": float(parts[2]),
        }
    except ValueError:
        return {"load_1": None, "load_5": None, "load_15": None}


def parse_os_release(text: str) -> Dict[str, str]:
    result: Dict[str, str] = {}
    for line in text.splitlines():
        if "=" not in line or line.startswith("#"):
            continue
        key, _, value = line.partition("=")
        result[key.strip()] = value.strip().strip('"')
    return result


# ---------------------------------------------------------------------------
# PCI
# ---------------------------------------------------------------------------

PCI_CLASS_NAMES = {
    "0x030000": "Display Controller (VGA)",
    "0x030200": "Display Controller (3D)",
    "0x040300": "Audio Device",
    "0x020000": "Ethernet Controller",
    "0x028000": "Network Controller (Wi-Fi)",
    "0x010802": "NVMe Storage Controller",
    "0x010601": "SATA Controller",
    "0x0c0330": "USB 3.0 Controller",
    "0x0c0320": "USB 2.0 Controller",
    "0x060000": "Host Bridge",
    "0x060100": "ISA Bridge",
    "0x060400": "PCI Bridge",
    "0x0c0500": "SMBus Controller",
    "0x030000x": "Display Controller",
}


def classify_pci_class(class_code: Optional[str]) -> str:
    if not class_code:
        return "Unknown"
    code = class_code.strip().lower()
    if code in PCI_CLASS_NAMES:
        return PCI_CLASS_NAMES[code]
    major = code[:4]
    return {
        "0x03": "Display Controller",
        "0x04": "Multimedia Controller",
        "0x02": "Network Controller",
        "0x01": "Storage Controller",
        "0x0c": "Serial Bus Controller",
        "0x06": "Bridge",
    }.get(major, "Other")


def parse_hex_int(value: Optional[str]) -> Optional[int]:
    if value is None:
        return None
    try:
        return int(value.strip(), 16)
    except (ValueError, AttributeError):
        return None


# ---------------------------------------------------------------------------
# Formatters used by the API and the UI
# ---------------------------------------------------------------------------


def human_bytes(value: Optional[int]) -> Optional[str]:
    if value is None:
        return None
    units = ["B", "KiB", "MiB", "GiB", "TiB", "PiB"]
    amount = float(value)
    for unit in units:
        if amount < 1024 or unit == units[-1]:
            return "%.1f %s" % (amount, unit) if unit != "B" else "%d B" % amount
        amount /= 1024
    return None


def human_rate(value: Optional[int]) -> Optional[str]:
    if value is None:
        return None
    return human_bytes(value) + "/s"
