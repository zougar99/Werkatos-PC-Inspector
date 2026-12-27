"""PCI Express link health.

The interesting question about a PCIe device is not "is it present?" but "is it
running at the width and generation it was designed for?". A GPU sitting in an
``x1`` slot, a riser that only carries four lanes, or a card that negotiated
PCIe 1.1 instead of 4.0 all look perfectly present to a naive inventory.

Sources are read-only sysfs attributes under ``/sys/bus/pci/devices``.

Two honest caveats are encoded here:

* A **width** downgrade is a real fault signal. The link width only changes if
  the slot, the riser or the card cannot do better.
* A **speed** downgrade can be legitimate. Several platforms drop the link to
  its lowest generation while the device is idle to save power. So speed
  differences are reported as information, never as a warning.
"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

PCI_ROOT = "/sys/bus/pci/devices"

# PCI class code -> something a human can read.
CLASS_LABELS = {
    "0x030000": "Display controller",
    "0x030200": "3D controller",
    "0x020000": "Ethernet controller",
    "0x028000": "Network controller",
    "0x010802": "NVMe controller",
    "0x010601": "SATA controller",
    "0x0c0330": "USB controller",
    "0x040300": "Audio device",
    "0x060000": "Host bridge",
    "0x060400": "PCI bridge",
    "0x060401": "PCI bridge",
    "0x050000": "Memory controller",
    "0x088000": "System peripheral",
}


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


def parse_link_speed(text: Optional[str]) -> Optional[float]:
    """``"16.0 GT/s PCIe"`` -> ``16.0``. Returns ``None`` when unparseable."""
    if not text:
        return None
    token = text.strip().split(" ")[0]
    try:
        return float(token)
    except ValueError:
        return None


def parse_aer(text: Optional[str]) -> Dict[str, int]:
    """Parse a sysfs AER counter block into a dict of counters.

    The file looks like::

        CORRECTABLE_ERR_COR 0
        TOTAL_ERR_COR 4
    """
    counters: Dict[str, int] = {}
    if not text:
        return counters
    for line in text.splitlines():
        parts = line.split()
        if len(parts) != 2:
            continue
        try:
            counters[parts[0]] = int(parts[1])
        except ValueError:
            continue
    return counters


def recoverable_errors(counters: Dict[str, int]) -> int:
    """Sum of the real counters in a block, ignoring internal bookkeeping keys.

    The kernel writes both the raw per-type counters and a ``TOTAL_ERR_*`` line;
    counting the bookkeeping entries as well would double the number shown.
    """
    return sum(
        value
        for key, value in counters.items()
        if not key.startswith(("CORRECTABLE_ERR", "TOTAL_ERR_COR"))
        or key == "TOTAL_ERR_COR"
    )


class PcieEngine:
    """Enumerate PCIe links and judge whether they negotiated what they can do."""

    def __init__(self, root: str = "/") -> None:
        base = "" if root == "/" else root.rstrip("/")
        self.root = base + PCI_ROOT

    def devices(self) -> List[Dict[str, Any]]:
        try:
            entries = sorted(os.listdir(self.root))
        except OSError:
            return []

        devices: List[Dict[str, Any]] = []
        for bdf in entries:
            base = os.path.join(self.root, bdf)
            current_speed_text = _read(os.path.join(base, "current_link_speed"))
            current_width = _read_int(os.path.join(base, "current_link_width"))
            if current_speed_text is None and current_width is None:
                # Bridges without a link, or a virtual device: nothing to judge.
                continue

            max_speed_text = _read(os.path.join(base, "max_link_speed"))
            max_width = _read_int(os.path.join(base, "max_link_width"))
            current_speed = parse_link_speed(current_speed_text)
            max_speed = parse_link_speed(max_speed_text)

            driver_link = os.path.join(base, "driver")
            driver = os.path.basename(os.path.realpath(driver_link)) if os.path.islink(driver_link) else None

            aer_block = parse_aer(_read(os.path.join(base, "aer_dev_correctable")))
            aer_fatal_block = parse_aer(_read(os.path.join(base, "aer_dev_fatal")))
            aer_nonfatal_block = parse_aer(_read(os.path.join(base, "aer_dev_nonfatal")))

            # Correctable and non-fatal errors are both recovered by the kernel;
            # fatal ones mean a transaction was lost, so they are counted apart.
            aer_recoverable = recoverable_errors(aer_block) + recoverable_errors(aer_nonfatal_block)
            aer_fatal = recoverable_errors(aer_fatal_block)
            has_aer = bool(aer_block or aer_fatal_block or aer_nonfatal_block)

            class_code = (_read(os.path.join(base, "class")) or "")[:8].lower()
            width_downgraded = bool(current_width and max_width and current_width < max_width)
            speed_downgraded = bool(current_speed and max_speed and current_speed < max_speed)

            devices.append(
                {
                    "bdf": bdf,
                    "vendor_id": _read(os.path.join(base, "vendor")),
                    "device_id": _read(os.path.join(base, "device")),
                    "class_code": class_code,
                    "class_label": CLASS_LABELS.get(class_code, "PCI device"),
                    "driver": driver,
                    "current_link_speed": current_speed_text,
                    "current_link_speed_gts": current_speed,
                    "max_link_speed": max_speed_text,
                    "max_link_speed_gts": max_speed,
                    "current_link_width": current_width,
                    "max_link_width": max_width,
                    "width_downgraded": width_downgraded,
                    "speed_downgraded": speed_downgraded,
                    "aer_correctable": aer_recoverable if has_aer else None,
                    "aer_fatal": aer_fatal if has_aer else None,
                    "power_state": _read(os.path.join(base, "power_state")),
                }
            )
        return devices

    def snapshot(self) -> Dict[str, Any]:
        devices = self.devices()
        if not devices:
            return {
                "detected": False,
                "supported": False,
                "reason": "No PCIe link data under /sys/bus/pci/devices — this machine exposes no PCI topology.",
            }

        width_downgraded = [d for d in devices if d["width_downgraded"]]
        speed_downshifted = [d for d in devices if d["speed_downgraded"] and not d["width_downgraded"]]
        aer_errors = sum(d["aer_correctable"] or 0 for d in devices)
        aer_fatal = sum(d["aer_fatal"] or 0 for d in devices)

        return {
            "detected": True,
            "supported": True,
            "device_count": len(devices),
            "devices": devices,
            "width_downgraded": [d["bdf"] for d in width_downgraded],
            "speed_downshifted": [d["bdf"] for d in speed_downshifted],
            "aer_correctable_total": aer_errors,
            "aer_fatal_total": aer_fatal,
            "note": (
                "Link width cannot shrink unless the slot, the riser or the card limits it, "
                "so a width downgrade is a fault signal. Link speed can legitimately drop "
                "while a device is idle, so it is reported as information only."
            ),
            "source": "/sys/bus/pci/devices/*/{current,max}_link_{speed,width}, aer_dev_*",
        }

    def link_table(self) -> List[Dict[str, Any]]:
        """Compact rows for the dashboard and reports."""
        rows = []
        for device in self.devices():
            rows.append(
                {
                    "bdf": device["bdf"],
                    "class_label": device["class_label"],
                    "driver": device["driver"],
                    "link": "%s x%s" % (
                        device["current_link_speed"] or "?",
                        device["current_link_width"] if device["current_link_width"] is not None else "?",
                    ),
                    "maximum": "%s x%s" % (
                        device["max_link_speed"] or "?",
                        device["max_link_width"] if device["max_link_width"] is not None else "?",
                    ),
                    "width_downgraded": device["width_downgraded"],
                    "aer_correctable": device["aer_correctable"],
                }
            )
        return rows
