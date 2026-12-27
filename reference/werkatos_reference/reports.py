"""Report generation.

Two output formats, both derived from the same evidence payload:

* JSON — the machine-readable record, fingerprinted with SHA-256 so a re-export
  can be proven identical.
* PDF  — a minimal, dependency-free PDF writer (no PyPI packages, because the
  live system must work offline from a bare Arch install).

The PDF writer deliberately supports only what we need: Helvetica text, grays
and rules. That keeps it auditable and always available.
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from .database import Database, fingerprint, utc_now


def build_session_report(db: Database, session_id: str) -> Optional[Dict[str, Any]]:
    """Assemble a complete report payload for one test session."""
    session = db.get_session(session_id)
    if not session:
        return None

    evidence = None
    for result in db.recent_results(200):
        if result["session_id"] == session_id:
            evidence = result
            break

    report = {
        "report_kind": "test_session",
        "generated_at": utc_now(),
        "session": session,
        "evidence": evidence["evidence"] if evidence else None,
        "verdict": evidence["verdict"] if evidence else session.get("verdict"),
        "fingerprint_source": {
            "session_id": session_id,
            "module": session.get("module"),
            "profile": session.get("profile"),
            "verdict": evidence["verdict"] if evidence else None,
        },
    }
    report["fingerprint"] = fingerprint(report["fingerprint_source"])
    return report


def build_health_report(verdict: Dict[str, Any], inventory: Dict[str, Any]) -> Dict[str, Any]:
    """Snapshot of the current health verdict, tied to its inputs."""
    payload = {
        "report_kind": "health_snapshot",
        "generated_at": utc_now(),
        "verdict": verdict,
        "inventory_digest": fingerprint(inventory),
        "hostname": (inventory.get("system") or {}).get("hostname"),
        "os_name": (inventory.get("system") or {}).get("os_name"),
    }
    payload["fingerprint"] = fingerprint(
        {
            "state": verdict.get("state"),
            "coverage": verdict.get("coverage_percent"),
            "inventory_digest": payload["inventory_digest"],
        }
    )
    return payload


# ---------------------------------------------------------------------------
# Minimal PDF writer
# ---------------------------------------------------------------------------

PAGE_WIDTH = 595  # A4 at 72 dpi
PAGE_HEIGHT = 842
MARGIN = 48


def _escape(text: str) -> str:
    return text.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")


def _wrap(text: str, width_chars: int = 92) -> List[str]:
    words = text.split()
    lines: List[str] = []
    current = ""
    for word in words:
        if len(current) + len(word) + 1 > width_chars:
            if current:
                lines.append(current)
            current = word
        else:
            current = (current + " " + word).strip()
    if current:
        lines.append(current)
    return lines or [""]


def render_pdf(report: Dict[str, Any]) -> bytes:
    """Render a report payload as a valid PDF 1.4 byte string."""
    session = report.get("session") or {}
    evidence = report.get("evidence") or {}

    lines: List[str] = []

    def heading(text: str) -> None:
        lines.append("H1:" + text)

    def rule() -> None:
        lines.append("RULE")

    def body(text: str, indent: int = 0) -> None:
        for chunk in _wrap(text, 92 - indent):
            lines.append("P%d:%s" % (indent, chunk))

    heading("Werkatos PC Inspector")
    body("Hardware Intelligence and Diagnostics Report")
    rule()

    body("Host: %s" % session.get("hostname", "n/a"))
    body("Generated: %s" % report.get("generated_at", utc_now()))
    body("Report fingerprint: %s" % report.get("fingerprint", "n/a"))
    rule()

    heading("Test session")
    body("Session ID: %s" % session.get("id", "n/a"))
    body("Module: %s" % session.get("module", "n/a"))
    body("Profile: %s" % session.get("profile", "n/a"))
    body("Status: %s" % session.get("status", "n/a"))
    body("Verdict: %s" % (report.get("verdict") or "NOT_TESTED"))
    body("Checks passed: %s / %s" % (evidence.get("checks_passed", 0), evidence.get("checks_total", 0)))
    body("Summary: %s" % (session.get("summary") or evidence.get("summary") or "n/a"))
    rule()

    checks = evidence.get("checks") or []
    if checks:
        heading("Checks")
        for check in checks:
            mark = "PASS" if check.get("passed") else "FAIL"
            body("[%s] %s — %s" % (mark, check.get("name"), check.get("detail")))
        rule()

    metrics = evidence.get("metrics") or {}
    if metrics:
        heading("Measurements")
        for key, value in metrics.items():
            if value is None:
                continue
            label = key.replace("_", " ")
            body("%s: %s" % (label, value))
        rule()

    errors = evidence.get("errors") or []
    if errors:
        heading("Findings")
        for error in errors:
            body("%s: %s" % (error.get("severity", "warning").upper(), error.get("message", "")))
        rule()

    body("Verdicts are evidence-based. A component reported OK has passed a real test; "
         "detection alone is never treated as a health result.")

    return _build_pdf_bytes(lines)


def _build_pdf_bytes(lines: List[str]) -> bytes:
    """Lay the pseudo-markup out onto A4 pages and serialise the PDF."""
    pages: List[str] = []
    content: List[str] = []
    cursor = PAGE_HEIGHT - MARGIN

    def flush() -> None:
        nonlocal content, cursor
        if content:
            pages.append("\n".join(content))
            content = []
            cursor = PAGE_HEIGHT - MARGIN

    for raw in lines:
        kind, _, text = raw.partition(":")
        if kind == "RULE":
            if cursor < MARGIN + 40:
                flush()
            content.append("0.85 0.87 0.90 RG 0.7 w %d %.2f m %d %.2f l S" % (
                MARGIN, cursor, PAGE_WIDTH - MARGIN, cursor))
            cursor -= 14
            continue

        if kind == "H1":
            if cursor < MARGIN + 60:
                flush()
            content.append("0.06 0.09 0.16 rg BT /F1 17 Tf %d %.2f Td (%s) Tj ET" % (
                MARGIN, cursor, _escape(text)))
            cursor -= 24
            continue

        if kind.startswith("P"):
            indent = int(kind[1:]) if len(kind) > 1 else 0
            if cursor < MARGIN + 20:
                flush()
            content.append("0.20 0.24 0.33 rg BT /F1 10 Tf %d %.2f Td (%s) Tj ET" % (
                MARGIN + indent * 12, cursor, _escape(text)))
            cursor -= 15
            continue

    flush()
    if not pages:
        pages = [""]

    objects: List[bytes] = []

    def add_object(payload: str) -> int:
        objects.append(payload.encode("latin-1", "replace"))
        return len(objects)

    catalog_id = 1
    pages_id = 2
    font_id = 3
    # Reserve ids for catalog/pages/font.
    objects.extend([b"", b"", b""])

    page_ids: List[int] = []
    for page_content in pages:
        stream = page_content
        page_id = len(objects) + 2  # +1 for content stream object
        content_id = page_id + 1
        page_obj = (
            "<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %d %d] "
            "/Resources << /Font << /F1 %d 0 R >> >> /Contents %d 0 R >>"
            % (pages_id, PAGE_WIDTH, PAGE_HEIGHT, font_id, content_id)
        )
        stream_obj = "<< /Length %d >>\nstream\n%s\nendstream" % (len(stream.encode("latin-1", "replace")), stream)
        add_object(page_obj)
        add_object(stream_obj)
        page_ids.append(page_id)

    kids = " ".join("%d 0 R" % pid for pid in page_ids)
    objects[catalog_id - 1] = b"<< /Type /Catalog /Pages %d 0 R >>" % pages_id
    objects[pages_id - 1] = ("<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, len(page_ids))).encode("latin-1")
    objects[font_id - 1] = (
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    )

    out = bytearray(b"%PDF-1.4\n")
    offsets: List[int] = []
    for index, body_bytes in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % index + body_bytes + b"\nendobj\n"

    xref_start = len(out)
    out += b"xref\n0 %d\n" % (len(objects) + 1)
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += (
        b"trailer\n<< /Size %d /Root %d 0 R /Info << /Producer (Werkatos PC Inspector) "
        b"/CreationDate (D:%s) >> >>\nstartxref\n%d\n%%%%EOF\n"
        % (
            len(objects) + 1,
            catalog_id,
            time.strftime("%Y%m%d%H%M%S").encode(),
            xref_start,
        )
    )
    return bytes(out)


def render_html(report: Dict[str, Any], advice_report: Optional[Dict[str, Any]] = None) -> str:
    """A self-contained HTML report.

    No external stylesheet, font or script: the file must open correctly on a
    machine with no network, which is the whole point of an offline tool. It is
    also the artefact a user attaches to a service ticket.
    """
    session = report.get("session") or {}
    evidence = report.get("evidence") or {}
    checks = evidence.get("checks") or []
    metrics = evidence.get("metrics") or {}
    verdict = (report.get("verdict") or "NOT_TESTED").upper()

    verdict_colour = {
        "PASS": "#1f9d63",
        "WARNING": "#c98b0a",
        "FAIL": "#c0392b",
        "NOT_SUPPORTED": "#5a6478",
        "NOT_TESTED": "#5a6478",
    }.get(verdict, "#5a6478")

    def esc(value: Any) -> str:
        return (
            str("" if value is None else value)
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;")
        )

    rows = []
    for check in checks:
        state = "PASS" if check.get("passed") else "FAIL"
        colour = "#1f9d63" if check.get("passed") else "#c0392b"
        rows.append(
            "<tr><td><span class='pill' style='color:%s;border-color:%s'>%s</span></td>"
            "<td>%s</td><td>%s</td></tr>"
            % (colour, colour, state, esc(check.get("name")), esc(check.get("detail")))
        )

    metric_rows = "".join(
        "<tr><td>%s</td><td>%s</td></tr>" % (esc(key.replace("_", " ").title()), esc(value))
        for key, value in sorted(metrics.items())
    )

    advice_html = ""
    if advice_report and advice_report.get("items"):
        entries = "".join(
            "<li class='advice %s'><strong>%s</strong><p>%s</p>"
            "<p class='muted'>Evidence: %s · confidence: %s</p></li>"
            % (
                esc(item.get("severity")),
                esc(item.get("title")),
                esc(item.get("rationale")),
                esc(", ".join("%s=%s" % (k, v) for k, v in (item.get("evidence") or {}).items()
                              if k in ("component", "metric", "value", "source"))),
                esc(item.get("confidence")),
            )
            for item in advice_report["items"]
            if item.get("severity") in ("critical", "warning")
        )
        if entries:
            advice_html = "<section><h2>Recommendations</h2><ul class='advice-list'>%s</ul></section>" % entries

    return """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Werkatos report %s</title>
<style>
  :root { color-scheme: light; }
  * { box-sizing: border-box; }
  body { margin: 0; padding: 40px; background: #f5f7fb; color: #131a29;
         font: 15px/1.55 "Inter", "Segoe UI", system-ui, sans-serif; }
  .sheet { max-width: 860px; margin: 0 auto; background: #fff; border-radius: 16px;
           padding: 40px; box-shadow: 0 18px 50px rgba(15, 23, 42, .12); }
  h1 { margin: 0 0 6px; font-size: 26px; letter-spacing: -.02em; }
  h2 { margin: 32px 0 12px; font-size: 16px; text-transform: uppercase;
       letter-spacing: .08em; color: #5a6478; }
  .sub { color: #5a6478; margin: 0 0 24px; }
  .verdict { display: inline-block; padding: 8px 16px; border-radius: 999px;
             font-weight: 600; letter-spacing: .04em; color: #fff; }
  dl { display: grid; grid-template-columns: 180px 1fr; gap: 8px 16px; margin: 0; }
  dt { color: #5a6478; }
  dd { margin: 0; font-variant-numeric: tabular-nums; }
  table { width: 100%%; border-collapse: collapse; }
  th, td { text-align: left; padding: 10px 12px; border-bottom: 1px solid #e6eaf2; vertical-align: top; }
  th { font-size: 12px; text-transform: uppercase; letter-spacing: .08em; color: #5a6478; }
  .pill { display: inline-block; padding: 2px 10px; border: 1px solid; border-radius: 999px;
          font-size: 12px; font-weight: 600; }
  .advice-list { list-style: none; margin: 0; padding: 0; }
  .advice { border-left: 3px solid #c98b0a; background: #fbfcfe; padding: 12px 16px; margin-bottom: 10px;
            border-radius: 0 10px 10px 0; }
  .advice.critical { border-left-color: #c0392b; }
  .advice p { margin: 6px 0 0; }
  .muted { color: #5a6478; font-size: 13px; }
  footer { margin-top: 32px; color: #5a6478; font-size: 13px; }
</style>
</head>
<body>
  <main class="sheet">
    <h1>Werkatos PC Inspector</h1>
    <p class="sub">Session report · %s</p>
    <p><span class="verdict" style="background:%s">%s</span></p>
    <h2>Session</h2>
    <dl>
      <dt>Session</dt><dd>%s</dd>
      <dt>Module</dt><dd>%s</dd>
      <dt>Profile</dt><dd>%s</dd>
      <dt>Checks passed</dt><dd>%s / %s</dd>
      <dt>Generated</dt><dd>%s</dd>
      <dt>Fingerprint</dt><dd><code>%s</code></dd>
    </dl>
    %s
    <h2>Checks</h2>
    <table><thead><tr><th>Result</th><th>Check</th><th>Detail</th></tr></thead>
    <tbody>%s</tbody></table>
    <h2>Measurements</h2>
    <table><tbody>%s</tbody></table>
    <footer>
      Generated locally by Werkatos PC Inspector · no network access was used.<br>
      Verdicts are evidence-based: a component is only reported OK when a real test passed.
      Detection alone is never treated as health.
    </footer>
  </main>
</body>
</html>
""" % (
        esc(session.get("id", "")[:8]),
        esc(report.get("generated_at") or ""),
        verdict_colour,
        esc(verdict),
        esc(session.get("id")),
        esc(session.get("module")),
        esc(session.get("profile")),
        esc(report.get("checks_passed")),
        esc(report.get("checks_total")),
        esc(report.get("generated_at")),
        esc(report.get("fingerprint")),
        advice_html,
        "".join(rows) or "<tr><td colspan='3'>No checks were recorded.</td></tr>",
        metric_rows or "<tr><td colspan='2'>No measurements were recorded.</td></tr>",
    )
