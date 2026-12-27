"""HTTP tests for the Phase 2 surface: power, PCIe, changes, advice, HTML.

These run against a real server over a real socket, so they also prove the new
routes are reachable through the same contract the Qt shell and the Rust core
implement.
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


class Phase2ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.server = create_server(host="127.0.0.1", port=0, db_path=os.path.join(cls.tmp, "phase2.db"))
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        time.sleep(0.3)

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def get(self, path, raw=False):
        with urllib.request.urlopen("http://127.0.0.1:%d%s" % (self.port, path), timeout=30) as response:
            payload = response.read()
            return payload if raw else json.loads(payload)

    def post(self, path, body=None):
        request = urllib.request.Request(
            "http://127.0.0.1:%d%s" % (self.port, path),
            data=json.dumps(body or {}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read())

    # -- power -------------------------------------------------------------
    def test_power_endpoint_is_honest_about_platform_support(self):
        payload = self.get("/api/v1/system/power")
        self.assertIn("supported", payload)
        self.assertIn("measured_at", payload)
        if not payload["supported"]:
            self.assertTrue(payload["reason"])
            self.assertIsNone(payload.get("package_watts"))

    def test_power_measure_returns_the_plateau_shape(self):
        payload = self.post("/api/v1/system/power/measure")
        self.assertIn("available", payload)
        self.assertIn("source", payload)
        if payload["available"]:
            self.assertGreaterEqual(len(payload["samples"]), 2)
            self.assertIsNotNone(payload["average_watts"])

    # -- pcie --------------------------------------------------------------
    def test_pcie_endpoint_returns_a_link_table(self):
        payload = self.get("/api/v1/system/pcie")
        self.assertIn("supported", payload)
        self.assertIsInstance(payload.get("link_table"), list)
        if not payload["supported"]:
            self.assertIn("/sys/bus/pci/devices", payload["reason"])

    # -- changes -----------------------------------------------------------
    def test_changes_endpoint_reports_availability(self):
        payload = self.get("/api/v1/system/changes")
        self.assertIn("available", payload)
        if not payload["available"]:
            self.assertTrue(payload.get("reason"))

    # -- advice ------------------------------------------------------------
    def test_advice_is_deterministic_and_advisory(self):
        first = self.get("/api/v1/advice")
        second = self.get("/api/v1/advice")

        self.assertEqual([item["id"] for item in first["items"]], [item["id"] for item in second["items"]])
        self.assertEqual(first["policy"]["mode"], "deterministic-rules")
        self.assertFalse(first["policy"]["network_required"])
        for item in first["items"]:
            self.assertFalse(item["automatically_applied"])
            self.assertIn(item["severity"], ("critical", "warning", "info"))
            self.assertIn("evidence", item)
            self.assertTrue(item["actions"])

    def test_advice_is_ordered_by_severity(self):
        items = self.get("/api/v1/advice")["items"]
        order = {"critical": 0, "warning": 1, "info": 2}
        ranks = [order[item["severity"]] for item in items]
        self.assertEqual(ranks, sorted(ranks))

    # -- contract ----------------------------------------------------------
    def test_module_catalogue_lists_the_new_modules(self):
        modules = {entry["module"]: entry for entry in self.get("/api/v1/diagnostics/modules")["modules"]}
        self.assertIn("power", modules)
        self.assertIn("pcie", modules)
        self.assertTrue(modules["power"]["deep_requires_stress_consent"])

    def test_overview_carries_power_pcie_and_changes(self):
        overview = self.get("/api/v1/system/overview")
        for key in ("power", "pcie", "changes"):
            self.assertIn(key, overview)

    def test_unsupported_module_returns_not_supported_not_pass(self):
        catalogue = {entry["module"]: entry for entry in self.get("/api/v1/diagnostics/modules")["modules"]}
        target = next(
            (name for name in ("power", "pcie") if not catalogue[name]["supported"]),
            None,
        )
        if target is None:
            self.skipTest("this machine can measure both new modules")

        session = self.post("/api/v1/tests", {"module": target, "profile": "quick", "options": {"allow_stress": False}})
        deadline = time.time() + 60
        while time.time() < deadline:
            tests = self.get("/api/v1/tests?limit=10")["tests"]
            finished = [t for t in tests if t["id"] == session["id"] and t["status"] == "finished"]
            if finished:
                self.assertEqual(finished[0]["verdict"], "NOT_SUPPORTED")
                return
            time.sleep(0.3)
        self.fail("test did not finish")

    # -- full diagnostic suite --------------------------------------------
    def test_suite_endpoint_queues_everything_testable(self):
        suite = self.post("/api/v1/tests/suite", {"profile": "quick"})

        self.assertIn("queued_count", suite)
        self.assertIn("skipped", suite)
        self.assertEqual(len(suite["queued"]), suite["queued_count"])
        for entry in suite["skipped"]:
            self.assertTrue(entry["reason"])
        self.assertIn("queued", suite["message"])

    def test_suite_rejects_deep_without_consent(self):
        with self.assertRaises(urllib.error.HTTPError) as context:
            self.post("/api/v1/tests/suite", {"profile": "deep"})
        self.assertEqual(context.exception.code, 400)
        body = json.loads(context.exception.read())
        self.assertEqual(body["error"]["code"], "SAFETY_POLICY")

    def test_full_diagnostic_settles_the_verdict(self):
        """The reported bug: the verdict stayed "Not Fully Tested" forever.

        One request must be enough to take the machine from "no evidence" to a
        definitive state, without the client knowing which modules exist.
        """
        suite = self.post("/api/v1/tests/suite", {"profile": "quick"})
        if not suite["queued_count"]:
            self.skipTest("no testable module on this machine")

        ids = {entry["session_id"] for entry in suite["queued"]}
        deadline = time.time() + 180
        while time.time() < deadline:
            tests = self.get("/api/v1/tests?limit=40")["tests"]
            done = {
                test["id"] for test in tests
                if test["id"] in ids and test["status"] in ("finished", "cancelled", "failed")
            }
            if done == ids:
                break
            time.sleep(0.4)
        else:
            self.fail("the suite did not finish in time")

        verdict = self.get("/api/v1/health/verdict")
        self.assertEqual(verdict["counts"]["not_tested"], 0)
        self.assertNotEqual(verdict["state"], "not_fully_tested")
        self.assertEqual(verdict["coverage_percent"], 100.0)
        self.assertEqual(verdict["untested_components"], [])
        self.assertIn("next_action", verdict)

    def test_verdict_explains_what_to_do_next(self):
        verdict = self.get("/api/v1/health/verdict")
        self.assertIn("next_action", verdict)
        self.assertTrue(verdict["next_action"])

    # -- html report -------------------------------------------------------
    def test_html_report_is_self_contained(self):
        session = self.post("/api/v1/tests", {"module": "system", "profile": "quick"})
        deadline = time.time() + 60
        while time.time() < deadline:
            tests = self.get("/api/v1/tests?limit=10")["tests"]
            if [t for t in tests if t["id"] == session["id"] and t["status"] == "finished"]:
                break
            time.sleep(0.3)

        html = self.get("/api/v1/reports/%s.html" % session["id"], raw=True).decode("utf-8")
        self.assertTrue(html.startswith("<!DOCTYPE html>"))
        self.assertIn("Werkatos PC Inspector", html)
        self.assertIn("no network access was used", html)
        # Self-contained: no external stylesheet, font or script.
        self.assertNotIn("<link", html)
        self.assertNotIn("<script", html)

    def test_html_report_for_unknown_session_is_404(self):
        with self.assertRaises(urllib.error.HTTPError) as context:
            self.get("/api/v1/reports/00000000-0000-0000-0000-000000000000.html", raw=True)
        self.assertEqual(context.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
