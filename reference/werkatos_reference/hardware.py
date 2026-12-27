"""Hardware detection engine.

Reads the Linux pseudo-filesystems directly (/proc, /sys) so that detection
works on a stock Arch ISO with no extra packages installed. Optional external
tools (dmidecode, smartctl, lspci) are only used as *enrichment* through
adapters, never as the sole source of truth.

Every component carries a ``source`` field naming where the data came from, so
the dashboard can show provenance instead of asking the user to trust it.
"""

from __future__ import annotations

import glob
import os
import socket
import platform
from typing import Any, Dict, List, Optional

from . import parsers
from .pcie import PcieEngine
from .power import PowerEngine

PROC = "/proc"
SYS = "/sys"


def _read(path: str) -> Optional[str]:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except (OSError, UnicodeError):
        return None


def _read_stripped(path: str) -> Optional[str]:
    value = _read(path)
    return value.strip() if value is not None else None


def _read_int(path: str) -> Optional[int]:
    value = _read_stripped(path)
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def unsupported(reason: str) -> Dict[str, Any]:
    """Standard envelope for a component this machine does not expose."""
    return {"detected": False, "supported": False, "reason": reason}


class HardwareDetector:
    """Snapshot the machine's hardware inventory."""

    def __init__(self, root: str = "/") -> None:
        # ``root`` exists so tests can point the detector at a fixture tree.
        self.root = root
        self.proc = os.path.join(root, "proc") if root != "/" else PROC
        self.sys = os.path.join(root, "sys") if root != "/" else SYS
        # Power and PCIe need their own state (energy deltas) so they are engines
        # rather than plain reads; the detector only exposes their snapshot.
        self.power_engine = PowerEngine(root)
        self.pcie_engine = PcieEngine(root)
        # Filesystem usage must never be read from the host when a fixture tree
        # is in use, or a test would silently report the container's disks.
        self.reads_live_system = root == "/"

    # -- system ------------------------------------------------------------
    def system(self) -> Dict[str, Any]:
        uptime = parsers.parse_uptime(_read(os.path.join(self.proc, "uptime")) or "")
        load = parsers.parse_loadavg(_read(os.path.join(self.proc, "loadavg")) or "")
        os_release_text = _read("/etc/os-release") or ""
        os_release = parsers.parse_os_release(os_release_text)

        return {
            "hostname": socket.gethostname(),
            "os_name": os_release.get("PRETTY_NAME") or platform.platform(),
            "os_id": os_release.get("ID"),
            "kernel": platform.release(),
            "architecture": platform.machine(),
            "uptime_seconds": uptime,
            "load": load,
            "boot_mode": self.boot_mode(),
            "source": "/proc/uptime, /proc/loadavg, /etc/os-release, uname",
        }

    def boot_mode(self) -> str:
        if os.path.isdir(os.path.join(self.sys, "firmware", "efi")):
            return "UEFI"
        return "BIOS/CSM"

    # -- cpu ---------------------------------------------------------------
    def cpu(self) -> Dict[str, Any]:
        text = _read(os.path.join(self.proc, "cpuinfo"))
        if not text:
            return unsupported("/proc/cpuinfo not readable")

        info = parsers.parse_cpuinfo(text)
        if not info.get("model") and not info.get("logical_cores"):
            return unsupported("/proc/cpuinfo contained no CPU records")

        frequencies = self._cpu_frequencies()
        caches = self._cpu_caches()

        return {
            "detected": True,
            "supported": True,
            "model": info["model"],
            "vendor": info["vendor"],
            "logical_cores": info["logical_cores"],
            "physical_cores": info["physical_cores"],
            "base_mhz": info["base_mhz"],
            "current_mhz": frequencies.get("average_mhz"),
            "per_core_mhz": frequencies.get("per_core_mhz") or [],
            "max_mhz": frequencies.get("max_mhz"),
            "caches": caches,
            "flags": info.get("flags", []),
            "source": "/proc/cpuinfo, /sys/devices/system/cpu",
        }

    def _cpu_frequencies(self) -> Dict[str, Any]:
        per_core: List[int] = []
        max_khz: Optional[int] = None
        for cpu_dir in sorted(glob.glob(os.path.join(self.sys, "devices/system/cpu/cpu[0-9]*"))):
            freq_path = os.path.join(cpu_dir, "cpufreq", "scaling_cur_freq")
            khz = _read_int(freq_path)
            if khz is None:
                khz = _read_int(os.path.join(cpu_dir, "cpufreq", "cpuinfo_cur_freq"))
            if khz:
                per_core.append(int(khz / 1000))
            if max_khz is None:
                max_khz = _read_int(os.path.join(cpu_dir, "cpufreq", "cpuinfo_max_freq"))

        average = int(sum(per_core) / len(per_core)) if per_core else None
        return {
            "average_mhz": average,
            "per_core_mhz": per_core,
            "max_mhz": int(max_khz / 1000) if max_khz else None,
        }

    def _cpu_caches(self) -> List[Dict[str, Any]]:
        caches: List[Dict[str, Any]] = []
        seen = set()
        for cache_dir in sorted(glob.glob(os.path.join(self.sys, "devices/system/cpu/cpu0/cache/index*"))):
            level = _read_int(os.path.join(cache_dir, "level"))
            size_raw = _read_stripped(os.path.join(cache_dir, "size"))
            kind = _read_stripped(os.path.join(cache_dir, "type"))
            if level is None or not size_raw:
                continue
            key = (level, size_raw, kind)
            if key in seen:
                continue
            seen.add(key)
            caches.append(
                {
                    "level": level,
                    "type": (kind or "").lower() or None,
                    "size": size_raw,
                }
            )
        return caches

    # -- memory ------------------------------------------------------------
    def memory(self) -> Dict[str, Any]:
        text = _read(os.path.join(self.proc, "meminfo"))
        if not text:
            return unsupported("/proc/meminfo not readable")
        info = parsers.parse_meminfo(text)
        if info.get("total_bytes") is None:
            return unsupported("/proc/meminfo had no MemTotal")

        info.update(
            {
                "detected": True,
                "supported": True,
                "total_human": parsers.human_bytes(info["total_bytes"]),
                "used_human": parsers.human_bytes(info.get("used_bytes")),
                "modules": self._memory_modules(),
                "source": "/proc/meminfo, /sys/devices/system/edac",
            }
        )
        return info

    def _memory_modules(self) -> List[Dict[str, Any]]:
        """DIMM population from EDAC, when the platform exposes it.

        EDAC only reports per-DIMM sizes on some server platforms; desktops
        usually need dmidecode with root, which is a Phase 4 adapter.
        """
        modules: List[Dict[str, Any]] = []
        for mc_dir in sorted(glob.glob(os.path.join(self.sys, "devices/system/edac/mc/mc*"))):
            for dimm_dir in sorted(glob.glob(os.path.join(mc_dir, "dimm*"))):
                size_mb = _read_int(os.path.join(dimm_dir, "size"))
                if not size_mb:
                    continue
                modules.append(
                    {
                        "label": _read_stripped(os.path.join(dimm_dir, "dimm_label")) or os.path.basename(dimm_dir),
                        "size_bytes": size_mb * 1024 * 1024,
                        "location": os.path.basename(mc_dir),
                    }
                )
        return modules

    # -- storage -----------------------------------------------------------
    def storage(self) -> Dict[str, Any]:
        mounts = parsers.parse_mounts(_read(os.path.join(self.proc, "mounts")) or "")
        devices: List[Dict[str, Any]] = []

        for block_dir in sorted(glob.glob(os.path.join(self.sys, "block", "*"))):
            name = os.path.basename(block_dir)
            if name.startswith(("loop", "ram", "zram")):
                continue

            sectors = _read_int(os.path.join(block_dir, "size"))
            rotational = _read_int(os.path.join(block_dir, "queue", "rotational"))
            removable = _read_int(os.path.join(block_dir, "removable"))
            model = _read_stripped(os.path.join(block_dir, "device", "model"))
            vendor = _read_stripped(os.path.join(block_dir, "device", "vendor"))
            serial = _read_stripped(os.path.join(block_dir, "device", "serial"))
            device_type = parsers.classify_block_device(name, rotational, removable)

            partitions: List[Dict[str, Any]] = []
            for part_dir in sorted(glob.glob(os.path.join(block_dir, name + "*"))):
                part_name = os.path.basename(part_dir)
                if part_name == name:
                    continue
                part_sectors = _read_int(os.path.join(part_dir, "size"))
                partitions.append(
                    {
                        "name": part_name,
                        "size_bytes": parsers.parse_block_sizes(part_sectors),
                        "size_human": parsers.human_bytes(parsers.parse_block_sizes(part_sectors)),
                    }
                )

            devices.append(
                {
                    "name": name,
                    "path": "/dev/" + name,
                    "type": device_type,
                    "size_bytes": parsers.parse_block_sizes(sectors),
                    "size_human": parsers.human_bytes(parsers.parse_block_sizes(sectors)),
                    "rotational": bool(rotational) if rotational is not None else None,
                    "removable": bool(removable) if removable is not None else None,
                    "model": model or None,
                    "vendor": vendor or None,
                    "serial": serial or None,
                    "partitions": partitions,
                    "mounts": mounts.get(name, []),
                    "smart_supported": device_type in ("SSD", "HDD", "NVMe"),
                }
            )

        if not devices:
            return unsupported("/sys/block exposed no block devices")

        total = sum(d["size_bytes"] or 0 for d in devices)
        return {
            "detected": True,
            "supported": True,
            "device_count": len(devices),
            "total_bytes": total,
            "total_human": parsers.human_bytes(total),
            "devices": devices,
            "filesystems": self.filesystems(),
            "source": "/sys/block, /proc/mounts, statvfs",
        }

    # -- battery -----------------------------------------------------------
    def battery(self) -> Dict[str, Any]:
        battery_dirs = []
        for supply_dir in sorted(glob.glob(os.path.join(self.sys, "class", "power_supply", "*"))):
            if (_read_stripped(os.path.join(supply_dir, "type")) or "").lower() == "battery":
                battery_dirs.append(supply_dir)

        if not battery_dirs:
            return unsupported("No battery found in /sys/class/power_supply (normal on desktops)")

        batteries = []
        for supply_dir in battery_dirs:
            capacity = _read_int(os.path.join(supply_dir, "capacity"))
            status = _read_stripped(os.path.join(supply_dir, "status"))
            energy_full = _read_int(os.path.join(supply_dir, "energy_full"))
            energy_design = _read_int(os.path.join(supply_dir, "energy_full_design"))
            if energy_full is None:
                energy_full = _read_int(os.path.join(supply_dir, "charge_full"))
            if energy_design is None:
                energy_design = _read_int(os.path.join(supply_dir, "charge_full_design"))

            wear_percent = None
            health_percent = None
            if energy_full and energy_design:
                health_percent = round(energy_full / energy_design * 100.0, 1)
                wear_percent = round(max(0.0, 100.0 - health_percent), 1)

            power_now = _read_int(os.path.join(supply_dir, "power_now"))
            energy_now = _read_int(os.path.join(supply_dir, "energy_now"))
            if power_now is None:
                power_now = _read_int(os.path.join(supply_dir, "power_avg"))

            eta_seconds = None
            if power_now and energy_now and status in ("Discharging", "Charging"):
                remaining = energy_design - energy_now if status == "Charging" else energy_now
                if power_now > 0:
                    eta_seconds = int(remaining / power_now * 3600)

            batteries.append(
                {
                    "name": os.path.basename(supply_dir),
                    "manufacturer": _read_stripped(os.path.join(supply_dir, "manufacturer")),
                    "model": _read_stripped(os.path.join(supply_dir, "model_name")),
                    "technology": _read_stripped(os.path.join(supply_dir, "technology")),
                    "status": status,
                    "capacity_percent": capacity,
                    "energy_full": energy_full,
                    "energy_design": energy_design,
                    "health_percent": health_percent,
                    "wear_percent": wear_percent,
                    "cycle_count": _read_int(os.path.join(supply_dir, "cycle_count")),
                    "power_now_uw": power_now,
                    "eta_seconds": eta_seconds,
                }
            )

        primary = batteries[0]
        return {
            "detected": True,
            "supported": True,
            "available": True,
            "battery_count": len(batteries),
            "batteries": batteries,
            "capacity_percent": primary.get("capacity_percent"),
            "status": primary.get("status"),
            "wear_percent": primary.get("wear_percent"),
            "health_percent": primary.get("health_percent"),
            "cycle_count": primary.get("cycle_count"),
            "eta_seconds": primary.get("eta_seconds"),
            "source": "/sys/class/power_supply",
        }

    # -- motherboard / firmware -------------------------------------------
    def motherboard(self) -> Dict[str, Any]:
        raw: Dict[str, str] = {}
        for field in parsers.DMI_FIELDS:
            value = _read_stripped(os.path.join(self.sys, "class", "dmi", "id", field))
            if value is not None:
                raw[field] = value

        dmi = parsers.parse_dmi(raw)
        if not dmi:
            return unsupported(
                "DMI/SMBIOS strings unreadable (needs root or firmware hides them) — dmidecode adapter is Phase 4"
            )

        return {
            "detected": True,
            "supported": True,
            "system_vendor": dmi.get("system_vendor"),
            "product_name": dmi.get("product_name"),
            "product_version": dmi.get("product_version"),
            "board_vendor": dmi.get("board_vendor"),
            "board_name": dmi.get("board_name"),
            "bios_vendor": dmi.get("bios_vendor"),
            "bios_version": dmi.get("bios_version"),
            "bios_date": dmi.get("bios_date"),
            "source": "/sys/class/dmi/id",
        }

    def firmware(self) -> Dict[str, Any]:
        mode = self.boot_mode()
        acpi_version = _read_stripped(os.path.join(self.sys, "firmware", "acpi", "tables", "dsdt", "header")) 
        return {
            "detected": True,
            "supported": True,
            "boot_mode": mode,
            "efi_vars_present": os.path.isdir(os.path.join(self.sys, "firmware", "efi", "efivars")),
            "secure_boot": self._secure_boot(),
            "acpi_tables_exposed": acpi_version is not None,
            "source": "/sys/firmware/efi, /sys/class/dmi/id",
        }

    def _secure_boot(self) -> Optional[bool]:
        text = _read(os.path.join(self.sys, "firmware", "efi", "efivars",
                                  "SecureBoot-8be4df61-93ca-11d2-aa0d-00e098032b8c"))
        if text is None:
            return None
        return text.strip().endswith("\x01")

    # -- cooling -----------------------------------------------------------
    def cooling(self) -> Dict[str, Any]:
        """Thermal capability, derived from hwmon.

        A machine "supports" cooling diagnostics when at least one hwmon chip
        exposes a real reading. Fan headers are reported separately because many
        laptops expose temperatures but not fan speed.
        """
        temperatures: List[Dict[str, Any]] = []
        fans: List[Dict[str, Any]] = []
        for chip_dir in sorted(glob.glob(os.path.join(self.sys, "class", "hwmon", "hwmon*"))):
            chip = (_read_stripped(os.path.join(chip_dir, "name")) or "").lower()
            for channel_file in sorted(glob.glob(os.path.join(chip_dir, "temp*_input"))):
                channel = os.path.basename(channel_file)[: -len("_input")]
                try:
                    millidegrees = int((_read(channel_file) or "").strip())
                except ValueError:
                    continue
                if millidegrees == 0:
                    continue
                label = (_read_stripped(os.path.join(chip_dir, channel + "_label")) or channel)
                temperatures.append({"chip": chip, "label": label, "celsius": round(millidegrees / 1000.0, 1)})
            for channel_file in sorted(glob.glob(os.path.join(chip_dir, "fan*_input"))):
                channel = os.path.basename(channel_file)[: -len("_input")]
                try:
                    rpm = int((_read(channel_file) or "").strip())
                except ValueError:
                    continue
                label = (_read_stripped(os.path.join(chip_dir, channel + "_label")) or channel)
                fans.append({"chip": chip, "label": label, "rpm": rpm})

        if not temperatures and not fans:
            return unsupported(
                "No hwmon sensors exposed (common in virtual machines, or the platform driver is not loaded)"
            )

        hottest = max(temperatures, key=lambda t: t["celsius"]) if temperatures else None
        return {
            "detected": True,
            "supported": True,
            "temperature_count": len(temperatures),
            "fan_count": len(fans),
            "hottest_celsius": hottest["celsius"] if hottest else None,
            "hottest_label": hottest["label"] if hottest else None,
            "temperatures": temperatures,
            "fans": fans,
            "source": "/sys/class/hwmon",
        }

    # -- pci ---------------------------------------------------------------
    def pci(self) -> Dict[str, Any]:
        devices: List[Dict[str, Any]] = []
        base = os.path.join(self.sys, "bus", "pci", "devices")
        for device_dir in sorted(glob.glob(os.path.join(base, "*"))):
            class_raw = _read_stripped(os.path.join(device_dir, "class"))
            vendor_id = _read_stripped(os.path.join(device_dir, "vendor"))
            device_id = _read_stripped(os.path.join(device_dir, "device"))
            slot = os.path.basename(device_dir)
            driver_link = os.path.join(device_dir, "driver")
            driver = os.path.basename(os.path.realpath(driver_link)) if os.path.exists(driver_link) else None

            devices.append(
                {
                    "slot": slot,
                    "vendor_id": vendor_id,
                    "device_id": device_id,
                    "class": class_raw,
                    "class_name": parsers.classify_pci_class(class_raw),
                    "driver": driver,
                    "vendor_name": _read_stripped(os.path.join(device_dir, "vendor_name")),
                    "device_name": _read_stripped(os.path.join(device_dir, "device_name")),
                }
            )

        if not devices:
            return unsupported("/sys/bus/pci exposed no devices (container or virtual machine)")

        by_category: Dict[str, int] = {}
        for device in devices:
            category = device["class_name"].split(" (")[0]
            by_category[category] = by_category.get(category, 0) + 1

        return {
            "detected": True,
            "supported": True,
            "device_count": len(devices),
            "by_category": by_category,
            "devices": devices,
            "source": "/sys/bus/pci/devices",
        }

    # -- gpu (derived from PCI + DRM) -------------------------------------
    def gpu(self) -> Dict[str, Any]:
        pci = self.pci()
        if not pci.get("supported"):
            return unsupported("PCI bus not enumerated, cannot identify a GPU")

        controllers = [
            d for d in pci.get("devices", [])
            if (d.get("class") or "").startswith(("0x03", "0x0300"))
        ]

        connectors: List[Dict[str, Any]] = []
        drm_base = os.path.join(self.sys, "class", "drm")
        for connector_dir in sorted(glob.glob(os.path.join(drm_base, "card*-*"))):
            name = os.path.basename(connector_dir)
            connectors.append(
                parsers.parse_drm_connector(
                    name,
                    _read_stripped(os.path.join(connector_dir, "status")),
                    _read_stripped(os.path.join(connector_dir, "enabled")),
                    _read(os.path.join(connector_dir, "modes")) or "",
                )
            )

        if not controllers and not connectors:
            return unsupported("No PCI display controller and no DRM connector exposed")

        primary = controllers[0] if controllers else {}
        return {
            "detected": bool(controllers),
            "supported": bool(controllers),
            "controller_count": len(controllers),
            "model": primary.get("device_name"),
            "vendor_name": primary.get("vendor_name"),
            "driver": primary.get("driver"),
            "pci_slot": primary.get("slot"),
            "vram": None,  # requires a driver-specific query (Phase 2 adapter)
            "connectors": connectors,
            "display_connected": any(c["connected"] for c in connectors),
            "source": "/sys/bus/pci/devices, /sys/class/drm",
        }

    # -- display -----------------------------------------------------------
    def display(self) -> Dict[str, Any]:
        connectors: List[Dict[str, Any]] = []
        for connector_dir in sorted(glob.glob(os.path.join(self.sys, "class", "drm", "card*-*"))):
            connectors.append(
                parsers.parse_drm_connector(
                    os.path.basename(connector_dir),
                    _read_stripped(os.path.join(connector_dir, "status")),
                    _read_stripped(os.path.join(connector_dir, "enabled")),
                    _read(os.path.join(connector_dir, "modes")) or "",
                )
            )
        if not connectors:
            return unsupported("No DRM connectors in /sys/class/drm")
        connected = [c for c in connectors if c["connected"]]
        return {
            "detected": True,
            "supported": True,
            "connector_count": len(connectors),
            "connected_count": len(connected),
            "connectors": connectors,
            "active_resolutions": [c["modes"][0] for c in connected if c["modes"]],
            "source": "/sys/class/drm",
        }

    # -- input -------------------------------------------------------------
    def input_devices(self) -> Dict[str, Any]:
        text = _read(os.path.join(self.proc, "bus", "input", "devices"))
        if not text:
            return unsupported("/proc/bus/input/devices not readable")
        devices = parsers.parse_input_devices(text)
        if not devices:
            return unsupported("/proc/bus/input/devices listed no devices")
        return {
            "detected": True,
            "supported": True,
            "device_count": len(devices),
            "keyboards": sum(1 for d in devices if d["kind"] == "keyboard"),
            "pointers": sum(1 for d in devices if d["kind"] == "pointer"),
            "devices": devices,
            "source": "/proc/bus/input/devices",
        }

    # -- audio -------------------------------------------------------------
    def audio(self) -> Dict[str, Any]:
        text = _read(os.path.join(self.proc, "asound", "cards"))
        if text is None:
            return unsupported("No /proc/asound/cards (no ALSA sound card loaded)")
        cards = parsers.parse_asound_cards(text)
        if not cards:
            return unsupported("/proc/asound/cards listed no cards")
        return {
            "detected": True,
            "supported": True,
            "card_count": len(cards),
            "cards": cards,
            "source": "/proc/asound/cards",
        }

    # -- usb ---------------------------------------------------------------
    def usb(self) -> Dict[str, Any]:
        devices: List[Dict[str, Any]] = []
        base = os.path.join(self.sys, "bus", "usb", "devices")
        for device_dir in sorted(glob.glob(os.path.join(base, "*"))):
            name = os.path.basename(device_dir)
            if "-" not in name:
                continue  # root hubs
            devices.append(
                {
                    "bus_port": name,
                    "vendor_id": _read_stripped(os.path.join(device_dir, "idVendor")),
                    "product_id": _read_stripped(os.path.join(device_dir, "idProduct")),
                    "manufacturer": _read_stripped(os.path.join(device_dir, "manufacturer")),
                    "product": _read_stripped(os.path.join(device_dir, "product")),
                    "speed_mbps": _read_int(os.path.join(device_dir, "speed")),
                }
            )
        if not devices:
            return unsupported("No USB devices in /sys/bus/usb/devices (container or none attached)")
        return {
            "detected": True,
            "supported": True,
            "device_count": len(devices),
            "devices": devices,
            "source": "/sys/bus/usb/devices",
        }

    # -- network -----------------------------------------------------------
    def network(self) -> Dict[str, Any]:
        interfaces: List[Dict[str, Any]] = []
        base = os.path.join(self.sys, "class", "net")
        for iface_dir in sorted(glob.glob(os.path.join(base, "*"))):
            name = os.path.basename(iface_dir)
            if name == "lo":
                continue
            state = _read_stripped(os.path.join(iface_dir, "operstate"))
            mac = _read_stripped(os.path.join(iface_dir, "address"))
            speed = _read_int(os.path.join(iface_dir, "speed"))
            wireless = os.path.isdir(os.path.join(iface_dir, "wireless")) or os.path.isdir(
                os.path.join(iface_dir, "phy80211")
            )
            interfaces.append(
                {
                    "name": name,
                    "operstate": state,
                    "up": state == "up",
                    "mac": mac,
                    "speed_mbps": speed,
                    "wireless": wireless,
                }
            )
        if not interfaces:
            return unsupported("/sys/class/net exposed no interfaces")
        return {
            "detected": True,
            "supported": True,
            "interface_count": len(interfaces),
            "interfaces_up": sum(1 for i in interfaces if i["up"]),
            "interfaces": interfaces,
            "source": "/sys/class/net",
        }

    # -- filesystems -------------------------------------------------------
    def filesystems(self) -> List[Dict[str, Any]]:
        """Real filesystems with their free space, measured with statvfs.

        Pseudo filesystems are excluded: reporting that /proc is 0% full is
        noise, and a user asked for storage health is asking about disks.
        """
        text = _read(os.path.join(self.proc, "self", "mounts")) or _read(os.path.join(self.proc, "mounts")) or ""
        pseudo = {
            "proc", "sysfs", "devtmpfs", "devpts", "tmpfs", "cgroup", "cgroup2",
            "securityfs", "pstore", "bpf", "debugfs", "tracefs", "hugetlbfs",
            "mqueue", "configfs", "fusectl", "autofs", "binfmt_misc", "overlay",
            "ramfs", "nsfs", "efivarfs", "squashfs", "fuse.gvfsd-fuse", "fuse.portal",
        }
        seen = set()
        entries: List[Dict[str, Any]] = []

        for line in text.splitlines():
            parts = line.split()
            if len(parts) < 3:
                continue
            device, mount, fstype = parts[0], parts[1].replace("\\040", " "), parts[2]
            if fstype in pseudo or not device.startswith("/dev/"):
                continue
            if mount in seen:
                continue
            seen.add(mount)

            entry: Dict[str, Any] = {"device": device, "mount": mount, "fstype": fstype}
            if self.reads_live_system:
                try:
                    stat = os.statvfs(mount)
                    total = stat.f_blocks * stat.f_frsize
                    free = stat.f_bavail * stat.f_frsize
                    available = stat.f_bfree * stat.f_frsize
                    used = max(0, total - available)
                    entry.update(
                        {
                            "total_bytes": total,
                            "free_bytes": free,
                            "used_bytes": used,
                            "used_percent": round(used / total * 100.0, 1) if total else None,
                            "total_human": parsers.human_bytes(total),
                            "free_human": parsers.human_bytes(free),
                        }
                    )
                except OSError as exc:
                    entry["error"] = str(exc)
            entries.append(entry)

        return entries

    # -- power and PCIe ----------------------------------------------------
    def power(self) -> Dict[str, Any]:
        return self.power_engine.snapshot()

    def pcie(self) -> Dict[str, Any]:
        return self.pcie_engine.snapshot()

    # -- full inventory ----------------------------------------------------
    def inventory(self) -> Dict[str, Any]:
        return {
            "system": self.system(),
            "cpu": self.cpu(),
            "gpu": self.gpu(),
            "memory": self.memory(),
            "storage": self.storage(),
            "battery": self.battery(),
            "motherboard": self.motherboard(),
            "firmware": self.firmware(),
            "cooling": self.cooling(),
            "network": self.network(),
            "usb": self.usb(),
            "audio": self.audio(),
            "display": self.display(),
            "input": self.input_devices(),
            "pci": self.pci(),
            "pcie": self.pcie(),
            "power": self.power(),
        }

    def coverage(self, inventory: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """How many components this machine actually exposes.

        This is *detection* coverage, not a health score — the dashboard labels
        it as such so it is never confused with the test-verified verdict.
        """
        inv = inventory or self.inventory()
        keys = [
            "cpu", "gpu", "memory", "storage", "battery", "motherboard",
            "firmware", "network", "usb", "audio", "display", "input", "cooling", "pci",
            "pcie", "power",
        ]
        supported = [k for k in keys if inv.get(k, {}).get("supported")]
        return {
            "detected": len(supported),
            "total": len(keys),
            "percent": round(len(supported) / len(keys) * 100.0, 1),
            "supported": supported,
            "not_supported": [k for k in keys if k not in supported],
        }
