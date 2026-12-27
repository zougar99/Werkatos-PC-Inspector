"""Werkatos PC Inspector — local API server (Phase 1 reference implementation).

Design constraints that come straight from the architecture document:

* Binds to 127.0.0.1 by default. Remote access is opt-in via --host, never a
  default, because this service can run privileged diagnostics.
* Talks JSON only. No HTML templating, no server-side state in the UI.
* Never executes a shell. Every external program it may eventually call goes
  through a fixed-argv adapter (see adapters.py); the HTTP surface cannot name a
  command.
* Streams live data over Server-Sent Events so the UI does not poll.

Run it with::

    PYTHONPATH=reference python3 -m werkatos_reference.server --port 8765
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import queue
import re
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse

from . import parsers, reports
from .advice import AdviceEngine
from .changes import ChangeEngine
from .database import Database, fingerprint, utc_now
from .hardware import HardwareDetector
from .health import HealthEngine
from .orchestrator import SafetyError, TestOrchestrator
from .sensors import SensorEngine

API_PREFIX = "/api/v1"
DEFAULT_PORT = 8765
STATIC_ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web-dashboard")

# Packages the product intends to integrate, with license and phase. The
# endpoint reports what is *installed*; this table is the roadmap reference.
PACKAGE_CATALOG: List[Dict[str, Any]] = [
    {"name": "lshw", "license": "GPL-2.0", "purpose": "Hardware inventory", "phase": 1},
    {"name": "pciutils", "license": "GPL-2.0", "purpose": "PCI enumeration (lspci)", "phase": 1},
    {"name": "usbutils", "license": "GPL-2.0", "purpose": "USB enumeration (lsusb)", "phase": 1},
    {"name": "dmidecode", "license": "GPL-2.0", "purpose": "DMI/SMBIOS (needs root)", "phase": 4},
    {"name": "lm_sensors", "license": "GPL-2.0", "purpose": "Temperature / fan sensors", "phase": 2},
    {"name": "smartmontools", "license": "GPL-2.0", "purpose": "SMART health", "phase": 3},
    {"name": "nvme-cli", "license": "GPL-2.0", "purpose": "NVMe health log", "phase": 3},
    {"name": "stress-ng", "license": "GPL-2.0", "purpose": "CPU stress profiles", "phase": 3},
    {"name": "memtester", "license": "GPL-2.0", "purpose": "RAM fault detection", "phase": 3},
    {"name": "fio", "license": "GPL-2.0", "purpose": "Storage throughput", "phase": 3},
    {"name": "glmark2", "license": "GPL-3.0", "purpose": "GPU benchmark", "phase": 3},
    {"name": "vulkan-tools", "license": "Apache-2.0", "purpose": "Vulkan capability probe", "phase": 3},
    {"name": "iperf3", "license": "BSD-3-Clause", "purpose": "Network throughput", "phase": 4},
    {"name": "ethtool", "license": "GPL-2.0", "purpose": "Link capabilities", "phase": 4},
    {"name": "fwupd", "license": "LGPL-2.1", "purpose": "Firmware updates", "phase": 6},
    {"name": "upower", "license": "GPL-2.0", "purpose": "Battery details", "phase": 2},
]


class EventBus:
    """Fan-out for orchestrator events to every connected SSE client."""

    def __init__(self) -> None:
        self._subscribers: List["queue.Queue[Tuple[str, Dict[str, Any]]]"] = []
        self._lock = threading.Lock()

    def subscribe(self) -> "queue.Queue[Tuple[str, Dict[str, Any]]]":
        channel: "queue.Queue[Tuple[str, Dict[str, Any]]]" = queue.Queue(maxsize=512)
        with self._lock:
            self._subscribers.append(channel)
        return channel

    def unsubscribe(self, channel: "queue.Queue[Tuple[str, Dict[str, Any]]]") -> None:
        with self._lock:
            if channel in self._subscribers:
                self._subscribers.remove(channel)

    def publish(self, event: str, payload: Dict[str, Any]) -> None:
        with self._lock:
            subscribers = list(self._subscribers)
        for channel in subscribers:
            try:
                channel.put_nowait((event, payload))
            except queue.Full:
                pass


class WerkatosService:
    """Wires the engines together and owns application state."""

    def __init__(self, db_path: str) -> None:
        self.db = Database(db_path)
        self.detector = HardwareDetector()
        self.sensors = SensorEngine()
        self.bus = EventBus()
        self.orchestrator = TestOrchestrator(self.db, self.detector, self.sensors, self.bus.publish)
        self.started_at = utc_now()
        self._last_inventory: Optional[Dict[str, Any]] = None
        self._inventory_at: Optional[float] = None
        self._monitor_thread: Optional[threading.Thread] = None
        self._stop_monitor = threading.Event()

    # -- inventory ---------------------------------------------------------
    def inventory(self, refresh: bool = False) -> Dict[str, Any]:
        """Cache the inventory for a few seconds — /sys reads are cheap but the
        dashboard asks several endpoints per refresh."""
        now = time.time()
        if refresh or self._last_inventory is None or (self._inventory_at or 0) < now - 5:
            self._last_inventory = self.detector.inventory()
            self._inventory_at = now
        return self._last_inventory

    def record_snapshot(self) -> Dict[str, Any]:
        inventory = self.inventory(refresh=True)
        self.db.save_snapshot(inventory)
        return inventory

    # -- aggregated views --------------------------------------------------
    def overview(self) -> Dict[str, Any]:
        inventory = self.inventory()
        live = self.sensors.snapshot()
        memory = inventory.get("memory") or {}
        battery = inventory.get("battery") or {}
        storage = inventory.get("storage") or {}
        cpu = inventory.get("cpu") or {}
        sensors_block = self.sensors.hwmon_channels()
        verdict = self.verdict()
        change_summary = self.changes()
        latest_change = (change_summary.get("latest") or {}) if change_summary.get("available") else {}

        return {
            "system": inventory.get("system"),
            "cpu": {
                "detected": cpu.get("supported", False),
                "model": cpu.get("model"),
                "vendor": cpu.get("vendor"),
                "logical_cores": cpu.get("logical_cores"),
                "physical_cores": cpu.get("physical_cores"),
                "current_mhz": live.get("cpu_mhz"),
                "per_core_mhz": live.get("cpu_per_core_mhz"),
                "usage_percent": live.get("cpu_usage_percent"),
                "per_core_percent": live.get("cpu_per_core_percent"),
                "temperature_c": sensors_block.get("hottest_celsius"),
                "temperature_label": sensors_block.get("hottest_label"),
                "source": cpu.get("source"),
            },
            "gpu": inventory.get("gpu"),
            "memory": {
                "detected": memory.get("supported", False),
                "total_bytes": memory.get("total_bytes"),
                "used_bytes": memory.get("used_bytes"),
                "available_bytes": memory.get("available_bytes"),
                "usage_percent": memory.get("usage_percent"),
                "swap_total_bytes": memory.get("swap_total_bytes"),
                "swap_used_bytes": memory.get("swap_used_bytes"),
                "modules": memory.get("modules"),
            },
            "storage": {
                "detected": storage.get("supported", False),
                "device_count": storage.get("device_count"),
                "total_bytes": storage.get("total_bytes"),
                "devices": storage.get("devices"),
            },
            "battery": battery if battery.get("supported") else {
                "detected": False,
                "available": False,
                "reason": battery.get("reason"),
            },
            "sensors": {
                "supported": sensors_block.get("supported"),
                "hottest_celsius": sensors_block.get("hottest_celsius"),
                "hottest_label": sensors_block.get("hottest_label"),
                "temperatures": sensors_block.get("temperatures"),
                "fans": sensors_block.get("fans"),
                "source": sensors_block.get("source"),
            },
            "network": inventory.get("network"),
            "motherboard": inventory.get("motherboard"),
            "firmware": inventory.get("firmware"),
            "input": inventory.get("input"),
            "audio": inventory.get("audio"),
            "display": inventory.get("display"),
            "pcie": inventory.get("pcie"),
            "power": {
                "detected": (inventory.get("power") or {}).get("supported", False),
                "supported": (inventory.get("power") or {}).get("supported", False),
                "package_watts": ((inventory.get("power") or {}).get("rapl") or {}).get("total_watts"),
                "zones": ((inventory.get("power") or {}).get("rapl") or {}).get("zones"),
                "battery": (inventory.get("power") or {}).get("battery"),
                "cpu_policy": (inventory.get("power") or {}).get("cpu_policy"),
                "reason": (inventory.get("power") or {}).get("reason"),
            },
            "changes": {
                "available": bool(change_summary.get("available")),
                "headline": latest_change.get("headline") or change_summary.get("reason"),
                "total": latest_change.get("total") or 0,
                "by_severity": latest_change.get("by_severity") or {},
            },
            "network_rates": live.get("network"),
            "health": {
                "state": verdict["state"],
                "headline": verdict["headline"],
                "coverage_percent": verdict["coverage_percent"],
                "counts": verdict["counts"],
            },
            "coverage": self.detector.coverage(inventory),
            "recent_tests": self.db.recent_results(5),
            "generated_at": utc_now(),
        }

    def verdict(self) -> Dict[str, Any]:
        engine = HealthEngine(self.inventory(), self.db.latest_results_by_module())
        return engine.verdict()

    # -- phases 2 additions ------------------------------------------------
    def changes(self) -> Dict[str, Any]:
        """What moved between the stored snapshots, newest comparison first."""
        return ChangeEngine().since(self.db.latest_snapshots(6))

    def advice(self) -> Dict[str, Any]:
        engine = AdviceEngine(
            self.inventory(),
            self.verdict(),
            self.changes(),
            self.db.recent_results(50),
        )
        return engine.report()

    # -- background monitor ------------------------------------------------
    def start_monitor(self, interval: float = 3.0) -> None:
        if self._monitor_thread and self._monitor_thread.is_alive():
            return

        def loop() -> None:
            while not self._stop_monitor.is_set():
                try:
                    channels = self.sensors.hwmon_channels()
                    self.db.record_sensors(channels.get("temperatures", []) + channels.get("fans", []))
                    hottest = channels.get("hottest_celsius")
                    if hottest is not None and hottest >= 95:
                        self.db.add_alert("critical", "cooling",
                                          "Temperature %.1f°C exceeds the 95°C critical threshold" % hottest, hottest)
                    elif hottest is not None and hottest >= 90:
                        self.db.add_alert("warning", "cooling",
                                          "Temperature %.1f°C exceeds the 90°C warning threshold" % hottest, hottest)
                except Exception:
                    pass
                self._stop_monitor.wait(interval)

        self._monitor_thread = threading.Thread(target=loop, name="werkatos-monitor", daemon=True)
        self._monitor_thread.start()

    def stop_monitor(self) -> None:
        self._stop_monitor.set()


# ---------------------------------------------------------------------------
# HTTP layer
# ---------------------------------------------------------------------------


class WerkatosHandler(BaseHTTPRequestHandler):
    service: WerkatosService
    auth_token: Optional[str] = None
    server_version = "Werkatos/0.1"

    # -- helpers -----------------------------------------------------------
    def log_message(self, fmt: str, *args: Any) -> None:  # quieter default logging
        if os.environ.get("WERKATOS_VERBOSE"):
            super().log_message(fmt, *args)

    def _send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)
        self.service.db.audit(self.command, self.path, status)

    def _send_error(self, status: int, code: str, message: str) -> None:
        self._send_json({"error": {"code": code, "message": message, "status": status}}, status)

    def _authorised(self) -> bool:
        if not self.auth_token:
            return True
        header = self.headers.get("Authorization", "")
        return header == "Bearer " + self.auth_token

    def _read_json(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}

    # -- routing -----------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802 (http.server API)
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def _dispatch(self, method: str) -> None:
        parsed = urlparse(self.path)
        path = unquote(parsed.path)
        query = parse_qs(parsed.query)

        if not path.startswith(API_PREFIX):
            if method == "GET":
                self._serve_static(path)
            else:
                self._send_error(404, "NOT_FOUND", "Unknown path")
            return

        if not self._authorised():
            self._send_error(401, "UNAUTHORISED", "Missing or invalid bearer token")
            return

        route = path[len(API_PREFIX):] or "/"
        try:
            self._route(method, route, query)
        except SafetyError as exc:
            self._send_error(400, "SAFETY_POLICY", str(exc))
        except BrokenPipeError:
            pass
        except Exception as exc:  # keep the server alive, report honestly
            self._send_error(500, "INTERNAL", "%s: %s" % (type(exc).__name__, exc))

    def _route(self, method: str, route: str, query: Dict[str, List[str]]) -> None:
        svc = self.service

        if method == "GET" and route == "/health":
            versions = svc.db.versions()
            self._send_json({
                "status": "ok",
                "service": "werkatos-core (reference)",
                "version": versions.get("backend", "0.1.0-phase1"),
                "schema_version": versions.get("schema"),
                "started_at": svc.started_at,
                "uptime_seconds": _uptime_seconds(svc.started_at),
                "offline": True,
                "bind": "local-only",
            })
            return

        if method == "GET" and route == "/system/overview":
            self._send_json(svc.overview())
            return

        if method == "GET" and route == "/system/sensors":
            snapshot = svc.sensors.snapshot()
            snapshot["inventory_sensors"] = (svc.inventory().get("sensors") or {})
            self._send_json(snapshot)
            return

        if method == "GET" and route == "/system/processes":
            self._send_json({"processes": svc.sensors.top_processes(), "source": "/proc/[pid]/stat"})
            return

        if method == "GET" and route == "/system/audit-log":
            limit = _int_query(query, "limit", 100)
            self._send_json({"entries": svc.db.list_audit(limit)})
            return

        if method == "GET" and route == "/system/sensors/history":
            limit = _int_query(query, "limit", 200)
            self._send_json({"readings": svc.db.sensor_history(limit)})
            return

        if method == "GET" and route == "/system/power":
            power = dict(svc.inventory().get("power") or {})
            power["measured_at"] = utc_now()
            self._send_json(power)
            return

        if method == "POST" and route == "/system/power/measure":
            # An explicit measurement costs ~0.75 s; the polling endpoint above
            # stays cheap and returns whatever the last sample produced.
            plateau = svc.detector.power_engine.plateau(samples=3, interval=0.25)
            plateau["measured_at"] = utc_now()
            plateau["source"] = "/sys/class/powercap/*/energy_uj (three samples)"
            self._send_json(plateau)
            return

        if method == "GET" and route == "/system/pcie":
            snapshot = dict(svc.inventory().get("pcie") or {})
            snapshot["link_table"] = svc.detector.pcie_engine.link_table() if snapshot.get("supported") else []
            self._send_json(snapshot)
            return

        if method == "GET" and route == "/system/changes":
            summary = svc.changes()
            if summary.get("available"):
                limit = _int_query(query, "limit", 25)
                summary["timeline"] = [
                    dict(entry, entries=entry.get("entries", [])[:limit])
                    for entry in summary.get("timeline", [])
                ][:5]
            self._send_json(summary)
            return

        if method == "GET" and route == "/advice":
            self._send_json(svc.advice())
            return

        if method == "GET" and route == "/system/update":
            versions = svc.db.versions()
            self._send_json({
                "current_version": versions.get("backend", "0.1.0-phase1"),
                "channel": "stable",
                "online_check": {"supported": False, "reason": "Update manager is Phase 6"},
                "offline_usb": {"supported": False, "reason": "Update manager is Phase 6"},
                "signature_verification": {"supported": False, "reason": "Phase 6"},
            })
            return

        if method == "GET" and route == "/hardware":
            inventory = svc.inventory()
            self._send_json({
                "inventory": inventory,
                "coverage": svc.detector.coverage(inventory),
                "snapshot_count": svc.db.snapshot_count(),
            })
            return

        if method == "GET" and route == "/hardware/history":
            diff = svc.db.diff_latest_snapshots()
            if diff is None:
                self._send_json({
                    "available": False,
                    "reason": "Fewer than two snapshots stored — nothing to compare yet.",
                })
                return
            diff["available"] = True
            self._send_json(diff)
            return

        for component in ("memory", "storage", "battery", "cpu", "gpu", "pci", "usb", "network"):
            if method == "GET" and route == "/" + component:
                self._send_json(svc.inventory().get(component) or {})
                return

        if method == "GET" and route == "/diagnostics/modules":
            self._send_json({"modules": svc.orchestrator.modules_catalogue()})
            return

        if method == "GET" and route == "/health/verdict":
            self._send_json(svc.verdict())
            return

        if method == "GET" and route == "/tests":
            limit = _int_query(query, "limit", 50)
            self._send_json({
                "tests": svc.orchestrator.list(limit),
                "recent_results": svc.db.recent_results(limit),
            })
            return

        if method == "POST" and route == "/tests/suite":
            body = self._read_json()
            profile = body.get("profile", "standard")
            options = body.get("options") or {}
            only_missing = bool(body.get("only_missing", False))

            tested: List[str] = []
            if only_missing:
                tested = list(svc.db.latest_results_by_module().keys())

            suite = svc.orchestrator.start_suite(
                profile=profile,
                options=options if isinstance(options, dict) else {},
                only_missing=only_missing,
                tested=tested,
            )
            suite["queued_at"] = utc_now()
            self._send_json(suite, status=202)
            return

        if method == "POST" and route == "/tests":
            body = self._read_json()
            module = body.get("module")
            profile = body.get("profile", "quick")
            if not isinstance(module, str) or not module:
                self._send_error(400, "VALIDATION", "Field 'module' is required.")
                return
            options = body.get("options") or {}
            if "allow_stress" in body:
                options["allow_stress"] = bool(body["allow_stress"])
            if "duration_seconds" in body:
                options["duration_seconds"] = body["duration_seconds"]
            if "destructive" in body:
                options["destructive"] = bool(body["destructive"])
            session = svc.orchestrator.start(module, profile, options)
            self._send_json(session, 202)
            return

        match = re.match(r"^/tests/([0-9a-fA-F-]{8,})/(stop|pause|resume)$", route)
        if method == "POST" and match:
            session_id, action = match.group(1), match.group(2)
            handler = {
                "stop": svc.orchestrator.stop,
                "pause": svc.orchestrator.pause,
                "resume": svc.orchestrator.resume,
            }[action]
            if handler(session_id):
                self._send_json({"id": session_id, "action": action, "accepted": True}, 202)
            else:
                self._send_error(409, "CONFLICT", "Test %s cannot be %sed from its current state." % (session_id, action))
            return

        match = re.match(r"^/tests/([0-9a-fA-F-]{8,})$", route)
        if method == "GET" and match:
            session = svc.orchestrator.get(match.group(1))
            if not session:
                self._send_error(404, "NOT_FOUND", "Unknown test session")
                return
            self._send_json(session)
            return

        if method == "GET" and route == "/reports":
            self._send_json({
                "reports": svc.db.list_reports(50),
                "results": svc.db.recent_results(50),
            })
            return

        match = re.match(r"^/reports/([0-9a-fA-F-]{8,})(\.pdf|\.json|\.html)?$", route)
        if method == "GET" and match:
            session_id = match.group(1)
            report = reports.build_session_report(svc.db, session_id)
            if not report:
                self._send_error(404, "NOT_FOUND", "Unknown test session")
                return
            suffix = match.group(2) or ""
            if suffix == ".html":
                payload = reports.render_html(report, svc.advice()).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(payload)
                svc.db.audit("GET", self.path, 200)
                return

            if suffix == ".pdf":
                session = report.get("session") or {}
                session["hostname"] = (svc.inventory().get("system") or {}).get("hostname")
                payload = reports.render_pdf(report)
                self.send_response(200)
                self.send_header("Content-Type", "application/pdf")
                self.send_header("Content-Disposition", 'attachment; filename="werkatos-%s.pdf"' % session_id[:8])
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(payload)
                svc.db.audit("GET", self.path, 200)
                return
            self._send_json(report)
            return

        if method == "GET" and route == "/packages":
            installed = {p["name"]: p for p in svc.db.list_packages()}
            catalog = []
            for entry in PACKAGE_CATALOG:
                record = installed.get(entry["name"])
                catalog.append({
                    **entry,
                    "installed": bool(record),
                    "version": (record or {}).get("version"),
                    "adapter_active": entry["phase"] <= 1,
                })
            self._send_json({
                "packages": catalog,
                "installed_count": sum(1 for p in catalog if p["installed"]),
                "total": len(catalog),
            })
            return

        if method == "GET" and route == "/alerts":
            self._send_json({"alerts": svc.db.list_alerts(20)})
            return

        match = re.match(r"^/alerts/(\d+)/ack$", route)
        if method == "POST" and match:
            ok = svc.db.acknowledge_alert(int(match.group(1)))
            self._send_json({"acknowledged": ok})
            return

        if method == "GET" and route == "/events":
            self._stream_events()
            return

        self._send_error(404, "NOT_FOUND", "No route for %s %s" % (method, route))

    # -- SSE ---------------------------------------------------------------
    def _stream_events(self) -> None:
        channel = self.service.bus.subscribe()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        try:
            self._write_event("hello", {"server_time": utc_now()})
            while True:
                try:
                    event, payload = channel.get(timeout=2.0)
                    self._write_event(event, payload)
                except queue.Empty:
                    live = self.service.sensors.hwmon_channels()
                    snapshot = self.service.sensors.snapshot()
                    self._write_event("snapshot", {
                        "cpu_usage_percent": snapshot.get("cpu_usage_percent"),
                        "per_core_percent": snapshot.get("cpu_per_core_percent"),
                        "cpu_mhz": snapshot.get("cpu_mhz"),
                        "hottest_celsius": live.get("hottest_celsius"),
                        "temperatures": live.get("temperatures"),
                        "fans": live.get("fans"),
                        "network": snapshot.get("network"),
                        "healthy_state": self.service.verdict()["state"],
                        "server_time": utc_now(),
                    })
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.service.bus.unsubscribe(channel)

    def _write_event(self, event: str, payload: Dict[str, Any]) -> None:
        chunk = b"event: " + event.encode() + b"\ndata: " + json.dumps(payload, default=str).encode() + b"\n\n"
        self.wfile.write(chunk)
        self.wfile.flush()

    # -- static files ------------------------------------------------------
    def _serve_static(self, path: str) -> None:
        if path in ("", "/"):
            path = "/index.html"
        relative = path.lstrip("/")
        candidate = os.path.normpath(os.path.join(STATIC_ROOT, relative))
        if not candidate.startswith(STATIC_ROOT) or not os.path.isfile(candidate):
            self.send_response(404)
            body = b"Not found"
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        content_type = mimetypes.guess_type(candidate)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type in ("application/javascript", "application/json"):
            content_type += "; charset=utf-8"
        try:
            with open(candidate, "rb") as handle:
                body = handle.read()
        except OSError:
            self.send_response(500)
            self.end_headers()
            return

        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        # The dashboard is a single-page app; never let a stale asset survive.
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        self.send_header("Pragma", "no-cache")
        self.end_headers()
        self.wfile.write(body)


def _uptime_seconds(started_at: str) -> int:
    try:
        started = time.strptime(started_at, "%Y-%m-%dT%H:%M:%SZ")
        return int(time.time() - time.mktime(started))
    except (ValueError, OverflowError):
        return 0


def _int_query(query: Dict[str, List[str]], key: str, default: int) -> int:
    try:
        return int(query.get(key, [str(default)])[0])
    except (ValueError, IndexError):
        return default


def create_server(
    host: str = "127.0.0.1",
    port: int = DEFAULT_PORT,
    db_path: str = "data/werkatos.db",
    auth_token: Optional[str] = None,
) -> ThreadingHTTPServer:
    service = WerkatosService(db_path)
    service.orchestrator.start_worker()
    service.start_monitor()
    service.record_snapshot()
    service.db.set_version("backend", "0.1.0-phase1")
    service.db.set_version("frontend", "0.1.0-phase1")

    handler = type("BoundWerkatosHandler", (WerkatosHandler,), {
        "service": service,
        "auth_token": auth_token or os.environ.get("WERKATOS_TOKEN"),
    })

    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    server.service = service  # type: ignore[attr-defined]
    return server


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Werkatos PC Inspector local API + dashboard")
    parser.add_argument("--host", default="127.0.0.1",
                        help="Bind address (default 127.0.0.1 — local only, by design)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--db", default=os.environ.get("WERKATOS_DB", "data/werkatos.db"))
    parser.add_argument("--token", default=None, help="Require a bearer token on every API call")
    args = parser.parse_args(argv)

    server = create_server(args.host, args.port, args.db, args.token)
    host, port = server.server_address[:2]
    print("Werkatos PC Inspector — local API")
    print("  dashboard : http://%s:%d/" % (host, port))
    print("  api       : http://%s:%d/api/v1/health" % (host, port))
    print("  database  : %s" % os.path.abspath(args.db))
    print("  binding   : %s (local only unless --host was changed)" % host)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nshutting down")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
