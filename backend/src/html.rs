//! Self-contained HTML report.
//!
//! No external stylesheet, font or script: the file has to open correctly on a
//! machine with no network, and it is the artefact a user attaches to a service
//! ticket. Everything is escaped before it reaches the document.

use serde_json::Value;

fn esc(value: &str) -> String {
    value
        .replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
}

fn text(value: Option<&Value>) -> String {
    match value {
        Some(Value::String(value)) => esc(value),
        Some(Value::Number(number)) => number.to_string(),
        Some(Value::Bool(flag)) => flag.to_string(),
        Some(Value::Null) | None => "—".to_string(),
        Some(other) => esc(&other.to_string()),
    }
}

fn verdict_colour(verdict: &str) -> &'static str {
    match verdict {
        "PASS" => "#1f9d63",
        "WARNING" => "#c98b0a",
        "FAIL" => "#c0392b",
        _ => "#5a6478",
    }
}

pub fn render_session_report(report: &Value) -> String {
    let session = report.get("session").unwrap_or(&Value::Null);
    let evidence = report.get("evidence").unwrap_or(&Value::Null);
    let verdict = report
        .get("verdict")
        .and_then(Value::as_str)
        .unwrap_or("NOT_TESTED")
        .to_uppercase();

    let mut check_rows = String::new();
    if let Some(checks) = evidence.get("checks").and_then(Value::as_array) {
        for check in checks {
            let passed = check.get("passed").and_then(Value::as_bool).unwrap_or(false);
            let colour = if passed { "#1f9d63" } else { "#c0392b" };
            let label = if passed { "PASS" } else { "FAIL" };
            check_rows.push_str(&format!(
                "<tr><td><span class=\"pill\" style=\"color:{c};border-color:{c}\">{l}</span></td><td>{n}</td><td>{d}</td></tr>",
                c = colour,
                l = label,
                n = esc(check.get("name").and_then(Value::as_str).unwrap_or("check")),
                d = esc(check.get("detail").and_then(Value::as_str).unwrap_or(""))
            ));
        }
    }
    if check_rows.is_empty() {
        check_rows.push_str("<tr><td colspan=\"3\">No checks were recorded.</td></tr>");
    }

    let mut metric_rows = String::new();
    if let Some(metrics) = evidence.get("metrics").and_then(Value::as_object) {
        let mut keys: Vec<&String> = metrics.keys().collect();
        keys.sort();
        for key in keys {
            metric_rows.push_str(&format!(
                "<tr><td>{}</td><td>{}</td></tr>",
                esc(&key.replace('_', " ")),
                text(metrics.get(key))
            ));
        }
    }
    if metric_rows.is_empty() {
        metric_rows.push_str("<tr><td colspan=\"2\">No measurements were recorded.</td></tr>");
    }

    format!(
        r#"<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Werkatos report</title>
<style>
  body {{ margin: 0; padding: 40px; background: #f5f7fb; color: #131a29;
         font: 15px/1.55 "Inter", "Segoe UI", system-ui, sans-serif; }}
  .sheet {{ max-width: 860px; margin: 0 auto; background: #fff; border-radius: 16px;
            padding: 40px; box-shadow: 0 18px 50px rgba(15, 23, 42, .12); }}
  h1 {{ margin: 0 0 6px; font-size: 26px; letter-spacing: -.02em; }}
  h2 {{ margin: 32px 0 12px; font-size: 16px; text-transform: uppercase;
        letter-spacing: .08em; color: #5a6478; }}
  .sub {{ color: #5a6478; margin: 0 0 24px; }}
  .verdict {{ display: inline-block; padding: 8px 16px; border-radius: 999px;
              font-weight: 600; letter-spacing: .04em; color: #fff; }}
  dl {{ display: grid; grid-template-columns: 180px 1fr; gap: 8px 16px; margin: 0; }}
  dt {{ color: #5a6478; }}
  dd {{ margin: 0; }}
  table {{ width: 100%; border-collapse: collapse; }}
  th, td {{ text-align: left; padding: 10px 12px; border-bottom: 1px solid #e6eaf2; vertical-align: top; }}
  th {{ font-size: 12px; text-transform: uppercase; letter-spacing: .08em; color: #5a6478; }}
  .pill {{ display: inline-block; padding: 2px 10px; border: 1px solid; border-radius: 999px;
           font-size: 12px; font-weight: 600; }}
  footer {{ margin-top: 32px; color: #5a6478; font-size: 13px; }}
</style>
</head>
<body>
  <main class="sheet">
    <h1>Werkatos PC Inspector</h1>
    <p class="sub">Session report · {generated}</p>
    <p><span class="verdict" style="background:{colour}">{verdict}</span></p>
    <h2>Session</h2>
    <dl>
      <dt>Session</dt><dd>{id}</dd>
      <dt>Module</dt><dd>{module}</dd>
      <dt>Profile</dt><dd>{profile}</dd>
      <dt>Checks passed</dt><dd>{passed} / {total}</dd>
      <dt>Fingerprint</dt><dd><code>{fingerprint}</code></dd>
    </dl>
    <h2>Checks</h2>
    <table><thead><tr><th>Result</th><th>Check</th><th>Detail</th></tr></thead>
    <tbody>{checks}</tbody></table>
    <h2>Measurements</h2>
    <table><tbody>{metrics}</tbody></table>
    <footer>
      Generated locally by Werkatos PC Inspector · no network access was used.<br>
      Verdicts are evidence-based: a component is only reported OK when a real test passed.
      Detection alone is never treated as health.
    </footer>
  </main>
</body>
</html>
"#,
        generated = text(report.get("generated_at")),
        colour = verdict_colour(&verdict),
        verdict = esc(&verdict),
        id = text(session.get("id")),
        module = text(session.get("module")),
        profile = text(session.get("profile")),
        passed = text(report.get("checks_passed").or_else(|| evidence.get("checks_passed"))),
        total = text(report.get("checks_total").or_else(|| evidence.get("checks_total"))),
        fingerprint = text(report.get("fingerprint")),
        checks = check_rows,
        metrics = metric_rows,
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn renders_a_self_contained_document() {
        let report = json!({
            "generated_at": "2026-01-01T00:00:00Z",
            "verdict": "PASS",
            "fingerprint": "abc",
            "session": {"id": "s1", "module": "memory", "profile": "standard"},
            "evidence": {"checks": [{"name": "Pattern", "passed": true, "detail": "ok"}],
                         "metrics": {"pattern_mb_s": 3600.0}}
        });
        let html = render_session_report(&report);
        assert!(html.starts_with("<!DOCTYPE html>"));
        assert!(html.contains("no network access was used"));
        assert!(!html.contains("<script"));
        assert!(!html.contains("<link"));
    }

    #[test]
    fn escapes_user_controlled_text() {
        let report = json!({
            "verdict": "WARNING",
            "session": {"id": "<script>alert(1)</script>", "module": "cpu", "profile": "quick"},
            "evidence": {"checks": [{"name": "<b>x</b>", "passed": false, "detail": "a & b"}]}
        });
        let html = render_session_report(&report);
        assert!(!html.contains("<script>alert(1)</script>"));
        assert!(html.contains("&lt;script&gt;"));
        assert!(html.contains("a &amp; b"));
    }
}
