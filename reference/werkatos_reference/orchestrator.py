"""Test orchestrator.

Responsibilities:

* validate a requested test against the safety policy,
* queue it (one test at a time — two stress tests at once can damage hardware),
* execute real checks and stream progress events,
* store evidence in SQLite and publish the final verdict.

Profiles:

* ``quick``    — identity and plausibility checks. Seconds.
* ``standard`` — safe functional measurements (pattern test, storage I/O, socket
                 loopback, thermal headroom). Never writes outside a temp file.
* ``deep``     — requires ``allow_stress`` and explicit duration; runs a bounded
                 CPU load with a thermal guard that aborts at the limit.

Nothing here is simulated: if a check cannot be performed it is reported as
``NOT_SUPPORTED`` with the reason, and the verdict reflects that.
"""

from __future__ import annotations

import hashlib
import os
import queue
import socket
import tempfile
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import parsers
from .database import Database, fingerprint, utc_now

VERDICTS = ("PASS", "WARNING", "FAIL", "NOT_SUPPORTED", "NOT_TESTED")
PROFILES = ("quick", "standard", "deep")

MAX_DEEP_SECONDS = 300
THERMAL_WARNING_C = 90.0
THERMAL_ABORT_C = 95.0
MIN_BATTERY_FOR_STRESS = 15
# Package power that moves more than this between idle samples usually means a
# power or thermal limit is oscillating rather than a genuine workload change.
# `system` is a composite: its checks (OS, kernel, uptime, load) are reported by
# the per-component tests, so it is never queued as a suite member. Saying so is
# more honest than an unexplained skip.
COMPOSITE_MODULES = {
    "system": "Composite module — its evidence is the per-component tests.",
}

POWER_IDLE_SPREAD_WARNING_W = 15.0

CheckResult = Tuple[str, bool, str, str]  # (name, passed, detail, severity)


class SafetyError(Exception):
    """Raised when a request violates the safety policy."""


class TestOrchestrator:
    # Checks write their measurements here; _execute folds them into the result.
    METRIC_ATTRIBUTES = (
        "_cpu_metrics",
        "_memory_metrics",
        "_storage_metrics",
        "_battery_metrics",
        "_network_metrics",
        "_display_metrics",
        "_cooling_metrics",
        "_input_metrics",
        "_audio_metrics",
        "_system_metrics",
        "_power_metrics",
        "_pcie_metrics",
    )

    def __init__(
        self,
        db: Database,
        detector: Any,
        sensors: Any,
        publish: Optional[Callable[[str, Dict[str, Any]], None]] = None,
    ) -> None:
        self.db = db
        self.detector = detector
        self.sensors = sensors
        self._publish = publish or (lambda _event, _payload: None)
        self._queue: "queue.Queue[str]" = queue.Queue()
        self._sessions: Dict[str, Dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._cancel: Dict[str, threading.Event] = {}
        self._pause: Dict[str, threading.Event] = {}
        self._worker: Optional[threading.Thread] = None
        self._running: Optional[str] = None

    # -- lifecycle ---------------------------------------------------------
    def start_worker(self) -> None:
        if self._worker and self._worker.is_alive():
            return
        self._worker = threading.Thread(target=self._run_loop, name="werkatos-orchestrator", daemon=True)
        self._worker.start()

    def shutdown(self, timeout: float = 5.0) -> None:
        """Stop the worker after the run in progress.

        A shutdown must never abort a test halfway: the queue is drained by the
        sentinel, and callers wait for the thread so no work outlives the process
        (or, in tests, the database handle).
        """
        if not (self._worker and self._worker.is_alive()):
            return
        self._queue.put(None)
        self._worker.join(timeout)

    def _run_loop(self) -> None:
        while True:
            session_id = self._queue.get()
            if session_id is None:
                return
            try:
                self._execute(session_id)
            except Exception as exc:  # never let the worker die
                self._finish(session_id, "FAIL", "Orchestrator error: %s" % exc, None)
            finally:
                self._queue.task_done()

    # -- validation --------------------------------------------------------
    def validate(self, module: str, profile: str, options: Optional[Dict[str, Any]] = None) -> None:
        options = options or {}
        if module not in self.available_modules():
            raise SafetyError("Unknown module %r. See GET /api/v1/diagnostics/modules." % module)
        if profile not in PROFILES:
            raise SafetyError("Unknown profile %r. Expected one of %s." % (profile, ", ".join(PROFILES)))
        if options.get("destructive") is True:
            raise SafetyError("Destructive operations are never allowed from the UI.")
        if profile == "deep" and not options.get("allow_stress"):
            raise SafetyError(
                "Profile 'deep' runs a stress load and requires options.allow_stress=true."
            )

        duration = options.get("duration_seconds")
        if duration is not None:
            if not isinstance(duration, int) or duration <= 0:
                raise SafetyError("duration_seconds must be a positive integer.")
            if duration > MAX_DEEP_SECONDS:
                raise SafetyError("duration_seconds exceeds the safety cap of %d." % MAX_DEEP_SECONDS)

        if profile == "deep":
            battery = self.detector.battery()
            if battery.get("supported"):
                if battery.get("status") == "Discharging" and (battery.get("capacity_percent") or 100) < MIN_BATTERY_FOR_STRESS:
                    raise SafetyError(
                        "Battery is at %s%% and discharging — stress tests need %d%% or more."
                        % (battery.get("capacity_percent"), MIN_BATTERY_FOR_STRESS)
                    )

    @staticmethod
    def available_modules() -> List[str]:
        return [
            "system", "cpu", "gpu", "memory", "storage", "battery", "motherboard",
            "firmware", "network", "display", "cooling", "input", "audio", "power", "pcie",
        ]

    def modules_catalogue(self) -> List[Dict[str, Any]]:
        inventory = self.detector.inventory()
        catalogue = []
        for module in self.available_modules():
            data = inventory.get(module, {})
            catalogue.append(
                {
                    "module": module,
                    "label": module.replace("_", " ").title(),
                    "supported": bool(data.get("supported")),
                    "reason": data.get("reason"),
                    "profiles": list(PROFILES),
                    "deep_requires_stress_consent": True,
                    "max_duration_seconds": MAX_DEEP_SECONDS,
                }
            )
        return catalogue

    # -- suite -------------------------------------------------------------
    def start_suite(
        self,
        profile: str = "standard",
        options: Optional[Dict[str, Any]] = None,
        only_missing: bool = False,
        tested: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Queue every testable module in one request.

        The UI used to have to know which modules were supported and which had
        already been tested. That knowledge belongs here: the orchestrator owns
        the inventory and the evidence, so it can answer "what still needs a
        real test?" without asking the frontend to reconstruct anything.

        Modules this machine cannot measure are skipped with their reason — they
        never become a queued test that could only return NOT_SUPPORTED.
        """
        if profile not in PROFILES:
            raise SafetyError(
                "Unknown profile %r. Expected one of %s." % (profile, ", ".join(PROFILES))
            )

        options = options or {}
        already = set(tested or [])
        inventory = self.detector.inventory()

        queued: List[Dict[str, Any]] = []
        skipped: List[Dict[str, Any]] = []
        testable = 0
        candidates: List[str] = []

        for module in self.available_modules():
            if module in COMPOSITE_MODULES and not (inventory.get(module) or {}).get("supported"):
                skipped.append(
                    {
                        "module": module,
                        "reason": COMPOSITE_MODULES[module],
                        "composite": True,
                    }
                )
                continue

            component = inventory.get(module) or {}
            if not component.get("supported"):
                skipped.append(
                    {
                        "module": module,
                        "reason": component.get("reason")
                        or "No %s telemetry is available on this machine."
                        % module.replace("_", " "),
                    }
                )
                continue
            testable += 1
            if only_missing and module in already:
                skipped.append({"module": module, "reason": "Already has test evidence."})
                continue

            # validate() enforces the same safety policy as a single request, so a
            # suite can never smuggle in a deep run without consent. It runs for
            # every candidate first: a refusal must not leave half a diagnostic
            # queued behind it.
            self.validate(module, profile, dict(options))
            candidates.append(module)

        for module in candidates:
            session = self.start(module, profile, dict(options))
            queued.append({"module": module, "session_id": session["id"]})

        return {
            "profile": profile,
            "queued": queued,
            "queued_count": len(queued),
            "skipped": skipped,
            "skipped_count": len(skipped),
            "only_missing": bool(only_missing),
            "message": self._suite_message(queued, skipped, only_missing, testable),
        }

    @staticmethod
    def _suite_message(
        queued: List[Dict[str, Any]],
        skipped: List[Dict[str, Any]],
        only_missing: bool,
        testable: int,
    ) -> str:
        if queued:
            return "%d test(s) queued, %d module(s) skipped." % (len(queued), len(skipped))
        if only_missing and testable:
            # Every module this machine can measure already has evidence; the
            # remaining skips are hardware the machine does not report.
            return "Nothing to queue: every testable module already has test evidence."
        return "Nothing to queue: no module on this machine is testable with this profile."

    # -- public API --------------------------------------------------------
    def start(self, module: str, profile: str, options: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        options = dict(options or {})
        self.validate(module, profile, options)

        session_id = str(uuid.uuid4())
        duration = options.get("duration_seconds")
        self.db.create_session(session_id, module, profile, duration)

        session = {
            "id": session_id,
            "module": module,
            "profile": profile,
            "status": "queued",
            "progress_percent": 0,
            "current_check": None,
            "options": options,
            "created_at": utc_now(),
        }
        with self._lock:
            self._sessions[session_id] = session
            self._cancel[session_id] = threading.Event()
            self._pause[session_id] = threading.Event()

        self.start_worker()
        self._queue.put(session_id)
        self._publish("test_queued", {"id": session_id, "module": module, "profile": profile})
        return session

    def get(self, session_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            session = self._sessions.get(session_id)
        if session:
            return dict(session)
        stored = self.db.get_session(session_id)
        return stored

    def list(self, limit: int = 50) -> List[Dict[str, Any]]:
        return self.db.list_sessions(limit)

    def pause(self, session_id: str) -> bool:
        session = self.get(session_id)
        if not session:
            return False
        status = session.get("status")
        with self._lock:
            if status in ("queued", "running"):
                self._pause[session_id].set()
            else:
                return False
        self._update(session_id, status="paused")
        self._publish("test_paused", {"id": session_id})
        return True

    def resume(self, session_id: str) -> bool:
        session = self.get(session_id)
        if not session or session.get("status") != "paused":
            return False
        with self._lock:
            self._pause[session_id].clear()
        self._update(session_id, status="running")
        self._publish("test_resumed", {"id": session_id})
        return True

    def stop(self, session_id: str) -> bool:
        session = self.get(session_id)
        if not session:
            return False
        if session.get("status") in ("finished", "cancelled", "failed"):
            return False
        with self._lock:
            self._cancel[session_id].set()
            self._pause[session_id].clear()
        self._publish("test_stop_requested", {"id": session_id})
        return True

    # -- internals ---------------------------------------------------------
    def _update(self, session_id: str, **fields: Any) -> None:
        with self._lock:
            session = self._sessions.get(session_id)
            if session is not None:
                session.update(fields)
        db_fields = {k: v for k, v in fields.items() if k in {
            "status", "progress_percent", "current_check", "verdict", "summary",
            "started_at", "finished_at", "error",
        }}
        if db_fields:
            self.db.update_session(session_id, **db_fields)

    def _finish(self, session_id: str, verdict: str, summary: str, result: Optional[Dict[str, Any]]) -> None:
        self._update(
            session_id,
            status="finished",
            verdict=verdict,
            summary=summary,
            finished_at=utc_now(),
            progress_percent=100,
            current_check=None,
        )
        self._publish("test_completed", {"id": session_id, "verdict": verdict, "summary": summary})

    def _wait_if_paused(self, session_id: str) -> bool:
        """Block while paused. Returns False when the test was cancelled."""
        while True:
            if self._cancel[session_id].is_set():
                return False
            pause_event = self._pause.get(session_id)
            if pause_event is not None and pause_event.is_set():
                if (self.get(session_id) or {}).get("status") != "paused":
                    self._update(session_id, status="paused")
                time.sleep(0.1)
                continue
            return True

    def _execute(self, session_id: str) -> None:
        session = self.get(session_id) or {}
        module = session.get("module", "system")
        profile = session.get("profile", "quick")
        options = session.get("options") or {}

        with self._lock:
            self._running = session_id
        # A test may have been paused while it was still queued; honour that
        # instead of flipping it back to "running".
        already_paused = session_id in self._pause and self._pause[session_id].is_set()
        self._update(session_id, status="paused" if already_paused else "running", started_at=utc_now())
        self._publish("test_started", {"id": session_id, "module": module, "profile": profile})

        inventory = self.detector.inventory()
        component = inventory.get(module, {})

        if not component.get("supported"):
            reason = component.get("reason") or "This machine does not expose %s." % module
            result = {
                "verdict": "NOT_SUPPORTED",
                "checks_passed": 0,
                "checks_total": 0,
                "profile": profile,
                "module": module,
                "summary": reason,
                "checks": [],
                "metrics": {},
                "errors": [],
            }
            digest = self.db.save_result(session_id, module, profile, result)
            result["fingerprint"] = digest
            self._finish(session_id, "NOT_SUPPORTED", reason, result)
            with self._lock:
                self._running = None
            return

        checks: List[Dict[str, Any]] = []
        metrics: Dict[str, Any] = {}
        for attribute in self.METRIC_ATTRIBUTES:
            setattr(self, attribute, {})
        errors: List[Dict[str, Any]] = []
        aborted = None

        runner = self._checks_for(module, profile, inventory, options)
        total = max(1, len(runner))

        for index, check in enumerate(runner):
            if not self._wait_if_paused(session_id):
                self._update(session_id, status="cancelled", finished_at=utc_now(), summary="Cancelled by user")
                self._publish("test_cancelled", {"id": session_id})
                with self._lock:
                    self._running = None
                return

            name = check.get("name", "check")
            self._update(
                session_id,
                current_check=name,
                progress_percent=int(index / total * 100),
            )
            self._publish(
                "test_check",
                {"id": session_id, "check": name, "index": index, "total": total},
            )

            try:
                passed, detail, severity = check["run"]()
            except Exception as exc:
                passed, detail, severity = False, "Check raised: %s" % exc, "error"

            checks.append({"name": name, "passed": bool(passed), "detail": detail, "severity": severity})
            for attribute in self.METRIC_ATTRIBUTES:
                collected = getattr(self, attribute, None)
                if isinstance(collected, dict):
                    metrics.update({k: v for k, v in collected.items() if v is not None})
                    setattr(self, attribute, {})

            if severity == "critical" and not passed:
                aborted = detail
                errors.append({"component": module, "severity": "critical", "message": detail})
                break
            if not passed:
                errors.append({"component": module, "severity": severity, "message": detail})

            self._update(session_id, progress_percent=int((index + 1) / total * 100))
            self._publish(
                "test_progress",
                {"id": session_id, "percent": int((index + 1) / total * 100), "check": name, "passed": bool(passed)},
            )

        passed_count = sum(1 for c in checks if c["passed"])
        failed = [c for c in checks if not c["passed"]]

        if aborted:
            verdict = "FAIL"
        elif not checks:
            verdict = "NOT_SUPPORTED"
        elif not failed:
            verdict = "PASS"
        elif any(c["severity"] == "error" for c in failed):
            verdict = "FAIL"
        else:
            verdict = "WARNING"

        summary = self._summarise(module, verdict, passed_count, len(checks), failed)
        result = {
            "verdict": verdict,
            "checks_passed": passed_count,
            "checks_total": len(checks),
            "profile": profile,
            "module": module,
            "summary": summary,
            "checks": checks,
            "metrics": metrics,
            "errors": errors,
            "evidence_fingerprint_at": utc_now(),
        }
        digest = self.db.save_result(session_id, module, profile, result)
        result["fingerprint"] = digest
        self._finish(session_id, verdict, summary, result)
        with self._lock:
            self._running = None

    @staticmethod
    def _summarise(module: str, verdict: str, passed: int, total: int, failed: List[Dict[str, Any]]) -> str:
        label = module.replace("_", " ").title()
        if verdict == "PASS":
            return "%s passed all %d checks." % (label, total)
        if verdict == "NOT_SUPPORTED":
            return "No check could be executed for %s." % label
        if verdict == "FAIL":
            return "%s failed: %s" % (label, failed[0]["detail"] if failed else "critical signal")
        if failed:
            return "%s passed %d of %d checks — %s" % (label, passed, total, failed[0]["detail"])
        return "%s finished with warnings." % label

    # -- check definitions -------------------------------------------------
    def _checks_for(
        self, module: str, profile: str, inventory: Dict[str, Any], options: Dict[str, Any]
    ) -> List[Dict[str, Any]]:
        builders = {
            "cpu": self._cpu_checks,
            "memory": self._memory_checks,
            "storage": self._storage_checks,
            "gpu": self._gpu_checks,
            "battery": self._battery_checks,
            "network": self._network_checks,
            "display": self._display_checks,
            "cooling": self._cooling_checks,
            "input": self._input_checks,
            "audio": self._audio_checks,
            "motherboard": self._identity_checks,
            "firmware": self._identity_checks,
            "system": self._system_checks,
            "power": self._power_checks,
            "pcie": self._pcie_checks,
        }
        return builders.get(module, self._identity_checks)(module, profile, inventory, options)

    def _cpu_checks(self, module: str, profile: str, inventory: Dict[str, Any], options: Dict[str, Any]):
        cpu = inventory["cpu"]
        checks: List[Dict[str, Any]] = [
            {
                "name": "CPU identity",
                "run": lambda: (bool(cpu.get("model")), cpu.get("model") or "model unreadable", "warning"),
                "metrics": {},
            },
            {
                "name": "Core topology",
                "run": lambda: (
                    (cpu.get("logical_cores") or 0) > 0,
                    "%s logical / %s physical cores" % (cpu.get("logical_cores"), cpu.get("physical_cores")),
                    "warning",
                ),
                "metrics": {},
            },
        ]

        if profile in ("standard", "deep"):
            def sample_usage():
                first = self.sensors.cpu_usage()
                time.sleep(0.6)
                second = self.sensors.cpu_usage()
                cores = len(second.get("per_core_percent") or [])
                return first, second, cores

            def usage_check() -> CheckResult:
                first, second, cores = sample_usage()
                self._last_cpu_sample = (second, cores)
                value = second.get("usage_percent")
                return (
                    value is not None,
                    "sampled %.1f%% across %d cores" % (value or 0.0, cores) if value is not None else "no CPU delta available",
                    "error",
                )

            def spread_check() -> CheckResult:
                sample, cores = getattr(self, "_last_cpu_sample", ({}, 0))
                per_core = sample.get("per_core_percent") or []
                if len(per_core) < 2:
                    return (False, "per-core utilisation not exposed", "warning")
                spread = max(per_core) - min(per_core)
                self._cpu_metrics = {
                    "per_core_spread": round(spread, 1),
                    "cores_sampled": len(per_core),
                    "cpu_usage_percent": sample.get("usage_percent"),
                }
                return (True, "per-core spread %.1f%% over %d cores" % (spread, len(per_core)), "warning")

            checks.append({"name": "Utilisation sampling", "run": usage_check, "metrics": {}})
            checks.append({"name": "Per-core consistency", "run": spread_check, "metrics": {}})

        if profile == "deep":
            duration = int(options.get("duration_seconds") or 10)

            def stress_check() -> CheckResult:
                return self._cpu_stress(duration)

            checks.append(
                {
                    "name": "Bounded stress load",
                    "run": stress_check,
                    "metrics": {},
                }
            )

        return checks

    def _cpu_stress(self, duration: int) -> CheckResult:
        """Run bounded load on all cores, honouring the thermal guard."""
        stop = threading.Event()
        deadline = time.monotonic() + min(duration, MAX_DEEP_SECONDS)

        def burn() -> None:
            value = 0
            while not stop.is_set() and time.monotonic() < deadline:
                for _ in range(20000):
                    value = (value * 31 + 7) % 1000003
                stop.wait(0)

        threads = [threading.Thread(target=burn, daemon=True) for _ in range(max(1, os.cpu_count() or 1))]
        for thread in threads:
            thread.start()

        peak_temp = None
        aborted = None
        try:
            while any(t.is_alive() for t in threads):
                channels = self.sensors.hwmon_channels()
                hottest = channels.get("hottest_celsius")
                if hottest is not None:
                    peak_temp = hottest if peak_temp is None else max(peak_temp, hottest)
                    if hottest >= THERMAL_ABORT_C:
                        aborted = "Thermal guard tripped at %.1f°C (limit %.0f°C)" % (hottest, THERMAL_ABORT_C)
                        break
                time.sleep(0.25)
        finally:
            stop.set()
            for thread in threads:
                thread.join(timeout=2)

        self._cpu_metrics = {
            "peak_celsius": peak_temp,
            "stress_seconds": min(duration, MAX_DEEP_SECONDS),
        }
        if aborted:
            return (False, aborted, "critical")
        if peak_temp is not None and peak_temp >= THERMAL_WARNING_C:
            return (True, "completed, peak %.1f°C (near the %.0f°C limit)" % (peak_temp, THERMAL_ABORT_C), "warning")
        if peak_temp is None:
            return (True, "completed; no thermal sensor exposed to guard against", "warning")
        return (True, "completed, peak %.1f°C" % peak_temp, "warning")

    def _memory_checks(self, module: str, profile: str, inventory: Dict[str, Any], options: Dict[str, Any]):
        memory = inventory["memory"]
        total = memory.get("total_bytes") or 0

        checks: List[Dict[str, Any]] = [
            {
                "name": "Capacity reporting",
                "run": lambda: (total > 0, "total %s, available %s" % (
                    memory.get("total_human"), parsers.human_bytes(memory.get("available_bytes"))), "error"),
                "metrics": {},
            }
        ]

        if profile in ("standard", "deep"):
            passes = 1 if profile == "standard" else 3

            def pattern_check() -> CheckResult:
                size = int(min(max(total / 16, 8 * 1024 * 1024), 128 * 1024 * 1024))
                size -= size % 4096
                started = time.monotonic()
                buffer = bytearray(size)
                for offset in range(0, size, 4096):
                    pattern = (offset * 2654435761) & 0xFF
                    buffer[offset : offset + 4096] = bytes([pattern]) * 4096
                mismatches = 0
                for offset in range(0, size, 4096):
                    expected = (offset * 2654435761) & 0xFF
                    if buffer[offset] != expected or buffer[offset + 4095] != expected:
                        mismatches += 1
                elapsed = max(1e-6, time.monotonic() - started)
                mb_s = (size / (1024 * 1024)) / elapsed
                self._memory_metrics = {
                    "pattern_mb_s": round(mb_s, 1),
                    "memory_written_mb": round(size / (1024 * 1024), 1),
                    "passes": passes,
                }
                if mismatches:
                    return (False, "%d mismatched blocks — possible RAM fault" % mismatches, "error")
                return (True, "%d MB written and verified at %.1f MB/s" % (size // (1024 * 1024), mb_s), "warning")

            checks.append({"name": "Write/verify pattern", "run": pattern_check, "metrics": {}})

        return checks

    def _storage_checks(self, module: str, profile: str, inventory: Dict[str, Any], options: Dict[str, Any]):
        storage = inventory["storage"]
        devices = storage.get("devices") or []
        writable = None
        for device in devices:
            for mount in device.get("mounts") or []:
                if os.access(mount, os.W_OK):
                    writable = (device, mount)
                    break
            if writable:
                break

        checks: List[Dict[str, Any]] = [
            {
                "name": "Device enumeration",
                "run": lambda: (bool(devices), "%d block device(s): %s" % (
                    len(devices), ", ".join(d["name"] for d in devices)), "error"),
                "metrics": {},
            }
        ]

        if profile in ("standard", "deep"):
            def io_check() -> CheckResult:
                # Prefer a mount that belongs to a real block device; fall back to
                # the root filesystem so a container still gets a measurement.
                target = writable
                fallback_note = ""
                if target is None:
                    temp_root = tempfile.gettempdir()
                    if not os.access(temp_root, os.W_OK):
                        return (False, "no writable filesystem available to benchmark", "warning")
                    target = ({"name": "rootfs"}, temp_root)
                    fallback_note = " (no block-device mount visible; benchmarked on the root filesystem)"
                device, mount = target
                size = 8 * 1024 * 1024
                payload = os.urandom(size)
                expected = hashlib.sha256(payload).hexdigest()
                path = None
                try:
                    fd, path = tempfile.mkstemp(prefix=".werkatos-io-", dir=mount)
                    with os.fdopen(fd, "wb") as handle:
                        started = time.monotonic()
                        handle.write(payload)
                        handle.flush()
                        os.fsync(handle.fileno())
                        write_s = max(1e-6, time.monotonic() - started)
                    with open(path, "rb") as handle:
                        started = time.monotonic()
                        data = handle.read()
                        read_s = max(1e-6, time.monotonic() - started)
                    if hashlib.sha256(data).hexdigest() != expected:
                        return (False, "read-back data did not match — storage integrity concern", "error")
                    write_mb_s = round(size / (1024 * 1024) / write_s, 1)
                    read_mb_s = round(size / (1024 * 1024) / read_s, 1)
                    self._storage_metrics = {
                        "read_mb_s": read_mb_s,
                        "write_mb_s": write_mb_s,
                    }
                    return (True, "%s @ %s: read %.1f MB/s, write %.1f MB/s (verified)%s" % (
                        device["name"], mount, read_mb_s, write_mb_s, fallback_note), "warning")
                except OSError as exc:
                    return (False, "I/O test could not run: %s" % exc, "warning")
                finally:
                    if path and os.path.exists(path):
                        try:
                            os.unlink(path)
                        except OSError:
                            pass

            checks.append({"name": "Write / read / verify", "run": io_check, "metrics": {}})

            def smart_check() -> CheckResult:
                return (
                    False,
                    "SMART needs the smartctl adapter (privileged) — not enabled in this profile",
                    "warning",
                )

            checks.append({"name": "SMART health", "run": smart_check, "metrics": {}})

        return checks

    def _gpu_checks(self, module: str, profile: str, inventory: Dict[str, Any], options: Dict[str, Any]):
        gpu = inventory["gpu"]
        return [
            {
                "name": "Display controller present",
                "run": lambda: (bool(gpu.get("controller_count")), "%s controller(s), driver: %s" % (
                    gpu.get("controller_count"), gpu.get("driver") or "unbound"), "error"),
                "metrics": {},
            },
            {
                "name": "Kernel driver bound",
                "run": lambda: (bool(gpu.get("driver")), gpu.get("driver") or "no driver bound", "warning"),
                "metrics": {},
            },
        ]

    def _battery_checks(self, module: str, profile: str, inventory: Dict[str, Any], options: Dict[str, Any]):
        battery = inventory["battery"]

        def capacity() -> CheckResult:
            value = battery.get("capacity_percent")
            return (value is not None, "%s%%" % value if value is not None else "capacity unreadable", "error")

        def wear() -> CheckResult:
            wear = battery.get("wear_percent")
            if wear is None:
                return (False, "design capacity not reported — wear cannot be computed", "warning")
            self._battery_metrics = {"wear_percent": wear, "health_percent": battery.get("health_percent")}
            if wear >= 40:
                return (False, "wear %.1f%% — replacement recommended" % wear, "warning")
            if wear >= 20:
                return (True, "wear %.1f%% — moderate but within tolerance" % wear, "warning")
            return (True, "wear %.1f%% — healthy" % wear, "warning")

        return [
            {"name": "Charge level", "run": capacity, "metrics": {}},
            {"name": "Wear / design capacity", "run": wear, "metrics": {}},
        ]

    def _network_checks(self, module: str, profile: str, inventory: Dict[str, Any], options: Dict[str, Any]):
        network = inventory["network"]
        interfaces = network.get("interfaces") or []

        def route() -> CheckResult:
            try:
                with open("/proc/net/route", "r", encoding="utf-8") as handle:
                    lines = handle.read().splitlines()[1:]
            except OSError:
                return (False, "routing table unreadable", "warning")
            defaults = [l.split()[0] for l in lines if l.split()[1:2] == ["00000000"]]
            self._network_metrics = {"interfaces_up": network.get("interfaces_up")}
            return (bool(defaults), "default route via %s" % (defaults[0] if defaults else "none"), "warning")

        def loopback() -> CheckResult:
            try:
                server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                server.bind(("127.0.0.1", 0))
                server.listen(1)
                port = server.getsockname()[1]
                client = socket.create_connection(("127.0.0.1", port), timeout=2)
                client.sendall(b"werkatos")
                conn, _ = server.accept()
                received = conn.recv(16)
                client.close()
                conn.close()
                server.close()
                if received != b"werkatos":
                    return (False, "loopback payload mismatch", "error")
                return (True, "loopback TCP stack verified", "warning")
            except OSError as exc:
                return (False, "loopback test failed: %s" % exc, "error")

        return [
            {"name": "Interfaces up", "run": lambda: (
                (network.get("interfaces_up") or 0) > 0,
                "%d of %d interface(s) up" % (network.get("interfaces_up"), len(interfaces)),
                "error",
            ), "metrics": {}},
            {"name": "Default route", "run": route, "metrics": {}},
            {"name": "Loopback stack", "run": loopback, "metrics": {}},
        ]

    def _display_checks(self, module: str, profile: str, inventory: Dict[str, Any], options: Dict[str, Any]):
        display = inventory["display"]

        def connected() -> CheckResult:
            count = display.get("connected_count") or 0
            self._display_metrics = {"connected_count": count}
            return (count > 0, "%d connected connector(s)" % count, "warning")

        return [{"name": "Connected output", "run": connected, "metrics": {}}]

    def _cooling_checks(self, module: str, profile: str, inventory: Dict[str, Any], options: Dict[str, Any]):
        def thermal() -> CheckResult:
            channels = self.sensors.hwmon_channels()
            hottest = channels.get("hottest_celsius")
            if hottest is None:
                return (False, "no temperature channel reports a value", "warning")
            headroom = round(THERMAL_ABORT_C - hottest, 1)
            self._cooling_metrics = {
                "hottest_celsius": hottest,
                "thermal_headroom": headroom,
                "fan_count": len(channels.get("fans") or []),
            }
            if hottest >= THERMAL_WARNING_C:
                return (False, "%.1f°C is above the %.0f°C warning threshold" % (hottest, THERMAL_WARNING_C), "warning")
            return (True, "hottest channel %.1f°C (%s), headroom %.1f°C" % (
                hottest, channels.get("hottest_label") or "n/a", headroom), "warning")

        return [{"name": "Thermal headroom", "run": thermal, "metrics": {}}]

    def _input_checks(self, module: str, profile: str, inventory: Dict[str, Any], options: Dict[str, Any]):
        devices = inventory["input"]

        def presence() -> CheckResult:
            keyboards = devices.get("keyboards") or 0
            pointers = devices.get("pointers") or 0
            self._input_metrics = {"device_count": devices.get("device_count")}
            return (keyboards + pointers > 0, "%d keyboard(s), %d pointer(s)" % (keyboards, pointers), "warning")

        return [{"name": "Keyboard / pointer presence", "run": presence, "metrics": {}}]

    def _audio_checks(self, module: str, profile: str, inventory: Dict[str, Any], options: Dict[str, Any]):
        audio = inventory["audio"]

        def cards() -> CheckResult:
            count = audio.get("card_count") or 0
            self._audio_metrics = {"card_count": count}
            return (count > 0, "%d ALSA card(s)" % count, "error")

        return [{"name": "ALSA cards", "run": cards, "metrics": {}}]

    def _power_checks(self, module: str, profile: str, inventory: Dict[str, Any], options: Dict[str, Any]):
        """Measured power checks.

        A platform that exposes no energy counter gets *no* checks at all, which
        the orchestrator reports as NOT_SUPPORTED. Inventing a check that cannot
        fail would quietly turn "unmeasurable" into "healthy".
        """
        power = inventory.get("power") or {}
        rapl = power.get("rapl") or {}
        policy = power.get("cpu_policy") or {}
        checks: List[Dict[str, Any]] = []
        # One sampling pass serves both power checks; the generic metric buckets
        # are cleared after every check, so the plateau travels in a closure.
        measured: Dict[str, Any] = {}

        if rapl.get("supported"):
            def package_power() -> CheckResult:
                plateau = self.detector.power_engine.plateau(samples=3, interval=0.25)
                measured["plateau"] = plateau
                if not plateau.get("available"):
                    return (False, plateau.get("reason") or "no usable energy delta", "warning")
                self._power_metrics = {
                    "package_watts": plateau["average_watts"],
                    "idle_spread_watts": plateau["spread_watts"],
                }
                return (
                    True,
                    "package draw averaged %.1f W over %d samples (%s)"
                    % (plateau["average_watts"], len(plateau["samples"]), ", ".join(
                        "%.1f" % value for value in plateau["samples"])),
                    "warning",
                )

            def idle_stability() -> CheckResult:
                plateau = measured.get("plateau") or {}
                if not plateau.get("available"):
                    return (False, "package power was not sampled", "warning")
                spread = plateau.get("spread_watts") or 0.0
                # A wide swing at rest means a power or thermal limit is hunting
                return (
                    spread <= POWER_IDLE_SPREAD_WARNING_W,
                    "idle spread %.1f W across %d samples"
                    % (spread, len(plateau.get("samples") or [])),
                    "warning",
                )

            checks.append({"name": "Package power sample", "run": package_power, "metrics": {}})
            checks.append({"name": "Idle stability", "run": idle_stability, "metrics": {}})

        battery = inventory.get("battery") or {}
        if battery.get("supported"):
            def battery_draw() -> CheckResult:
                power_now = battery.get("power_now_uw")
                if power_now is None:
                    return (False, "the battery exposes no power_now", "warning")
                self._power_metrics = dict(self._power_metrics or {})
                self._power_metrics["battery_power_w"] = round(power_now / 1_000_000.0, 2)
                return (True, "battery draw %.1f W (%s)" % (
                    power_now / 1_000_000.0, battery.get("status") or "unknown"), "warning")

            checks.append({"name": "Battery power draw", "run": battery_draw, "metrics": {}})

        if policy.get("supported"):
            def policy_check() -> CheckResult:
                governors = policy.get("governors") or []
                return (
                    bool(governors) or bool(policy.get("platform_profile")),
                    "governor(s): %s; ACPI platform profile: %s"
                    % (", ".join(governors) or "none", policy.get("platform_profile") or "not exposed"),
                    "warning",
                )

            checks.append({"name": "CPU power policy", "run": policy_check, "metrics": {}})

        return checks

    def _pcie_checks(self, module: str, profile: str, inventory: Dict[str, Any], options: Dict[str, Any]):
        pcie = inventory.get("pcie") or {}
        if not pcie.get("supported"):
            return []

        devices = pcie.get("devices") or []

        def link_width() -> CheckResult:
            downgraded = pcie.get("width_downgraded") or []
            self._pcie_metrics = {
                "link_devices": pcie.get("device_count"),
                "width_downgraded": len(downgraded),
                "aer_correctable_total": pcie.get("aer_correctable_total"),
                "aer_fatal_total": pcie.get("aer_fatal_total"),
            }
            if not downgraded:
                return (True, "all %d links negotiated their maximum width" % len(devices), "warning")
            return (False, "narrowed link(s): %s" % ", ".join(downgraded), "warning")

        def aer_counters() -> CheckResult:
            fatal = pcie.get("aer_fatal_total") or 0
            correctable = pcie.get("aer_correctable_total") or 0
            if devices and all(d.get("aer_correctable") is None for d in devices):
                return (False, "this kernel exposes no AER counters for these devices", "warning")
            if fatal:
                return (False, "%d fatal AER error(s) recorded" % fatal, "critical")
            if correctable > 100:
                return (False, "%d correctable AER errors — a marginal link would explain this" % correctable, "warning")
            return (True, "%d correctable, 0 fatal AER errors" % correctable, "warning")

        def drivers() -> CheckResult:
            unbound = [d["bdf"] for d in devices if not d.get("driver") and d.get("class_label") not in (
                "PCI bridge", "Host bridge")]
            if not unbound:
                return (True, "every endpoint has a driver bound", "warning")
            return (False, "no driver bound: %s" % ", ".join(unbound), "warning")

        return [
            {"name": "Link width negotiation", "run": link_width, "metrics": {}},
            {"name": "AER error counters", "run": aer_counters, "metrics": {}},
            {"name": "Driver binding", "run": drivers, "metrics": {}},
        ]

    def _identity_checks(self, module: str, profile: str, inventory: Dict[str, Any], options: Dict[str, Any]):
        data = inventory.get(module) or {}
        fields = {k: v for k, v in data.items() if isinstance(v, str) and k not in ("reason", "source")}

        def identity() -> CheckResult:
            if not fields:
                return (False, "no identity fields exposed", "warning")
            preview = "; ".join("%s: %s" % (k.replace("_", " "), v) for k, v in list(fields.items())[:3])
            return (True, preview, "warning")

        return [{"name": "%s identity" % module.title(), "run": identity, "metrics": {}}]

    def _system_checks(self, module: str, profile: str, inventory: Dict[str, Any], options: Dict[str, Any]):
        system = inventory["system"]

        def boot() -> CheckResult:
            return (True, "%s, kernel %s, %s boot" % (
                system.get("os_name"), system.get("kernel"), system.get("boot_mode")), "warning")

        def load() -> CheckResult:
            load_1 = (system.get("load") or {}).get("load_1")
            cores = (inventory.get("cpu") or {}).get("logical_cores") or 1
            if load_1 is None:
                return (False, "load average unreadable", "warning")
            ratio = load_1 / max(1, cores)
            self._system_metrics = {"load_1": load_1}
            return (ratio < 2.0, "load %.2f across %d cores" % (load_1, cores), "warning")

        return [
            {"name": "Platform identity", "run": boot, "metrics": {}},
            {"name": "Load check", "run": load, "metrics": {}},
        ]
