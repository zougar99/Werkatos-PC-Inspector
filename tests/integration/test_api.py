"""Integration tests against a real HTTP server.

These exercise the contract the Qt frontend and the Rust backend both
implement, over the same socket path a browser would use.
"""

import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

from werkatos_reference.server import create_server


class ApiTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.server = create_server(
            host="127.0.0.1",
            port=0,
            db_path=os.path.join(cls.tmp, "api.db"),
        )
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        time.sleep(0.3)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    # -- helpers -----------------------------------------------------------
    def get(self, path, raw=False):
        url = "http://127.0.0.1:%d%s" % (self.port, path)
        with urllib.request.urlopen(url, timeout=30) as response:
            payload = response.read()
            return payload if raw else json.loads(payload)

    def post(self, path, payload=None):
        url = "http://127.0.0.1:%d%s" % (self.port, path)
        request = urllib.request.Request(
            url,
            data=json.dumps(payload or {}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read())

    def expect_error(self, path, payload, status=400):
        try:
            self.post(path, payload)
        except urllib.error.HTTPError as error:
            self.assertEqual(error.code, status)
            body = json.loads(error.read())
            self.assertIn("error", body)
            self.assertIn("code", body["error"])
            return body
        self.fail("expected HTTP %d from POST %s" % (status, path))

    # -- contract ----------------------------------------------------------
    def test_health(self):
        payload = self.get("/api/v1/health")
        self.assertEqual(payload["status"], "ok")
        self.assertTrue(payload["offline"])
        self.assertIn("schema_version", payload)

    def test_overview_contains_full_dashboard_shape(self):
        payload = self.get("/api/v1/system/overview")
        for key in ("system", "cpu", "gpu", "memory", "storage", "battery",
                    "network", "health", "coverage", "recent_tests", "sensors"):
            self.assertIn(key, payload)
        self.assertIn("state", payload["health"])
        self.assertIn("percent", payload["coverage"])

    def test_overview_cpu_metrics_have_no_invented_values(self):
        payload = self.get("/api/v1/system/overview")
        cpu = payload["cpu"]
        # Either a real number or an explicit null — never a demo placeholder.
        self.assertTrue(cpu["usage_percent"] is None or isinstance(cpu["usage_percent"], (int, float)))
        self.assertIn("source", cpu)

    def test_hardware_inventory_and_coverage(self):
        payload = self.get("/api/v1/hardware")
        self.assertIn("inventory", payload)
        self.assertIn("coverage", payload)
        coverage = payload["coverage"]
        self.assertEqual(coverage["detected"] + len(coverage["not_supported"]), coverage["total"])

    def test_verdict_shape(self):
        payload = self.get("/api/v1/health/verdict")
        self.assertIn(payload["state"], (
            "no_problems_detected", "attention_needed", "problem_found", "not_fully_tested",
        ))
        self.assertGreaterEqual(payload["coverage_percent"], 0)
        self.assertTrue(payload["components"])
        for component in payload["components"]:
            self.assertIn(component["status"], ("ok", "attention", "fail", "not_supported", "not_tested"))

    def test_modules_catalogue(self):
        payload = self.get("/api/v1/diagnostics/modules")
        modules = {m["module"]: m for m in payload["modules"]}
        self.assertIn("cpu", modules)
        self.assertIn("storage", modules)
        self.assertIn("profiles", modules["cpu"])

    def test_individual_components(self):
        for path in ("/api/v1/memory", "/api/v1/storage", "/api/v1/battery"):
            payload = self.get(path)
            self.assertIsInstance(payload, dict)

    def test_packages_carry_licenses(self):
        payload = self.get("/api/v1/packages")
        self.assertTrue(payload["packages"])
        for package in payload["packages"]:
            self.assertTrue(package["license"])
            self.assertIn("installed", package)

    def test_update_reports_phase_state_honestly(self):
        payload = self.get("/api/v1/system/update")
        self.assertFalse(payload["online_check"]["supported"])
        self.assertIn("reason", payload["online_check"])

    def test_audit_log_records_requests(self):
        self.get("/api/v1/health")
        payload = self.get("/api/v1/system/audit-log?limit=10")
        self.assertTrue(payload["entries"])
        self.assertIn("status", payload["entries"][0])

    def test_unknown_route_404(self):
        with self.assertRaises(urllib.error.HTTPError) as context:
            self.get("/api/v1/does-not-exist")
        self.assertEqual(context.exception.code, 404)

    # -- static dashboard --------------------------------------------------
    def test_dashboard_served_with_no_store(self):
        url = "http://127.0.0.1:%d/" % self.port
        with urllib.request.urlopen(url, timeout=10) as response:
            body = response.read().decode()
            self.assertIn("Werkatos", body)
            self.assertIn("no-store", response.headers.get("Cache-Control", ""))

    def test_static_traversal_blocked(self):
        try:
            self.get("/../server.py", raw=True)
        except urllib.error.HTTPError as error:
            self.assertIn(error.code, (403, 404))

    # -- test execution ----------------------------------------------------
    def test_post_test_returns_202_with_id(self):
        session = self.post("/api/v1/tests", {"module": "cpu", "profile": "quick"})
        self.assertIn("id", session)
        self.assertEqual(session["status"], "queued")
        self.assertEqual(session["module"], "cpu")

        # It becomes retrievable by id.
        found = self.get("/api/v1/tests/" + session["id"])
        self.assertEqual(found["id"], session["id"])

    def test_safety_policy_rejects_deep_without_consent(self):
        body = self.expect_error("/api/v1/tests", {"module": "cpu", "profile": "deep"})
        self.assertEqual(body["error"]["code"], "SAFETY_POLICY")

    def test_safety_policy_rejects_destructive(self):
        self.expect_error("/api/v1/tests", {"module": "storage", "profile": "quick", "destructive": True})

    def test_safety_policy_rejects_unknown_module(self):
        self.expect_error("/api/v1/tests", {"module": "quantum", "profile": "quick"})

    def test_missing_module_field_is_validation_error(self):
        self.expect_error("/api/v1/tests", {"profile": "quick"})

    def test_stop_unknown_test_conflicts(self):
        try:
            self.post("/api/v1/tests/00000000-0000-0000-0000-000000000000/stop")
        except urllib.error.HTTPError as error:
            self.assertIn(error.code, (404, 409))

    def test_full_run_then_report_and_pdf(self):
        session = self.post("/api/v1/tests", {"module": "memory", "profile": "standard"})

        deadline = time.time() + 90
        finished = None
        while time.time() < deadline:
            current = self.get("/api/v1/tests/" + session["id"])
            if current.get("status") in ("finished", "cancelled", "failed"):
                finished = current
                break
            time.sleep(0.15)
        self.assertIsNotNone(finished, "test did not finish")
        self.assertIn(finished.get("verdict"), ("PASS", "WARNING", "FAIL", "NOT_SUPPORTED"))

        reports = self.get("/api/v1/reports")
        self.assertTrue(reports["results"])

        session_id = reports["results"][0]["session_id"]
        report = self.get("/api/v1/reports/" + session_id)
        self.assertIn("fingerprint", report)
        self.assertEqual(report["report_kind"], "test_session")

        pdf = self.get("/api/v1/reports/" + session_id + ".pdf", raw=True)
        self.assertTrue(pdf.startswith(b"%PDF-1.4"))
        self.assertIn(b"%%EOF", pdf)
        self.assertGreater(len(pdf), 800)

    def test_report_for_unknown_session_404(self):
        with self.assertRaises(urllib.error.HTTPError) as context:
            self.get("/api/v1/reports/ffffffff-0000-0000-0000-000000000000")
        self.assertEqual(context.exception.code, 404)

    def test_hardware_history_reports_availability(self):
        payload = self.get("/api/v1/hardware/history")
        self.assertIn("available", payload)
        if payload["available"]:
            self.assertIn("changes", payload)


if __name__ == "__main__":
    unittest.main()
