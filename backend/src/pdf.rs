//! Minimal PDF writer for session reports.
//!
//! Deliberately tiny: Helvetica text on A4, no external crates. The live image
//! must be able to produce a report without installing anything.

use serde_json::Value;

const PAGE_WIDTH: i32 = 595;
const PAGE_HEIGHT: i32 = 842;
const MARGIN: i32 = 48;

fn escape(text: &str) -> String {
    text.replace('\\', r"\\").replace('(', r"\(").replace(')', r"\)")
}

fn wrap(text: &str, width: usize) -> Vec<String> {
    let mut lines = Vec::new();
    let mut current = String::new();
    for word in text.split_whitespace() {
        if current.len() + word.len() + 1 > width {
            if !current.is_empty() {
                lines.push(current.clone());
            }
            current = word.to_string();
        } else {
            if !current.is_empty() {
                current.push(' ');
            }
            current.push_str(word);
        }
    }
    if !current.is_empty() {
        lines.push(current);
    }
    if lines.is_empty() {
        lines.push(String::new());
    }
    lines
}

/// One block of report content. `kind` is `h` (heading), `p` (paragraph) or
/// `r` (horizontal rule).
type Block = (String, String);

fn heading(blocks: &mut Vec<Block>, text: &str) {
    blocks.push(("h".to_string(), text.to_string()));
}

fn paragraph(blocks: &mut Vec<Block>, text: String) {
    blocks.push(("p".to_string(), text));
}

fn rule(blocks: &mut Vec<Block>) {
    blocks.push(("r".to_string(), String::new()));
}

pub fn render_session_report(report: &Value) -> Vec<u8> {
    let session = report.get("session").cloned().unwrap_or(Value::Null);
    let evidence = report.get("evidence").cloned().unwrap_or(Value::Null);

    let text = |value: &Value, key: &str| -> String {
        value
            .get(key)
            .and_then(Value::as_str)
            .unwrap_or("n/a")
            .to_string()
    };

    let mut blocks: Vec<Block> = Vec::new();

    heading(&mut blocks, "Werkatos PC Inspector");
    paragraph(
        &mut blocks,
        "Hardware Intelligence and Diagnostics Report".to_string(),
    );
    rule(&mut blocks);

    paragraph(&mut blocks, format!("Session: {}", text(&session, "id")));
    paragraph(
        &mut blocks,
        format!(
            "Module: {} · Profile: {}",
            text(&session, "module"),
            text(&session, "profile")
        ),
    );
    paragraph(
        &mut blocks,
        format!("Verdict: {}", text(report, "verdict")),
    );
    paragraph(
        &mut blocks,
        format!("Generated: {}", text(report, "generated_at")),
    );
    paragraph(
        &mut blocks,
        format!("Fingerprint: {}", text(report, "fingerprint")),
    );
    rule(&mut blocks);

    if let Some(checks) = evidence.get("checks").and_then(Value::as_array) {
        heading(&mut blocks, "Checks");
        for check in checks {
            let passed = check.get("passed").and_then(Value::as_bool) == Some(true);
            let mark = if passed { "PASS" } else { "FAIL" };
            paragraph(
                &mut blocks,
                format!(
                    "[{}] {} — {}",
                    mark,
                    text(check, "name"),
                    text(check, "detail")
                ),
            );
        }
        rule(&mut blocks);
    }

    if let Some(metrics) = evidence.get("metrics").and_then(Value::as_object) {
        if !metrics.is_empty() {
            heading(&mut blocks, "Measurements");
            for (key, value) in metrics {
                paragraph(
                    &mut blocks,
                    format!("{}: {}", key.replace('_', " "), value),
                );
            }
            rule(&mut blocks);
        }
    }

    paragraph(
        &mut blocks,
        "Verdicts are evidence-based: a component reported OK has passed a real \
         test. Detection alone is never treated as a health result."
            .to_string(),
    );

    build_pdf(&blocks)
}

fn build_pdf(blocks: &[(String, String)]) -> Vec<u8> {
    let mut pages: Vec<String> = Vec::new();
    let mut content: Vec<String> = Vec::new();
    let mut cursor = PAGE_HEIGHT - MARGIN;

    let flush = |pages: &mut Vec<String>, content: &mut Vec<String>, cursor: &mut i32| {
        if !content.is_empty() {
            pages.push(content.join("\n"));
            content.clear();
        }
        *cursor = PAGE_HEIGHT - MARGIN;
    };

    for (kind, text) in blocks {
        match kind.as_str() {
            "r" => {
                if cursor < MARGIN + 40 {
                    flush(&mut pages, &mut content, &mut cursor);
                }
                content.push(format!(
                    "0.85 0.87 0.90 RG 0.7 w {} {:.2} m {} {:.2} l S",
                    MARGIN,
                    cursor as f64,
                    PAGE_WIDTH - MARGIN,
                    cursor as f64
                ));
                cursor -= 14;
            }
            "h" => {
                if cursor < MARGIN + 60 {
                    flush(&mut pages, &mut content, &mut cursor);
                }
                content.push(format!(
                    "0.06 0.09 0.16 rg BT /F1 17 Tf {} {:.2} Td ({}) Tj ET",
                    MARGIN,
                    cursor as f64,
                    escape(text)
                ));
                cursor -= 24;
            }
            _ => {
                for line in wrap(text, 92) {
                    if cursor < MARGIN + 20 {
                        flush(&mut pages, &mut content, &mut cursor);
                    }
                    content.push(format!(
                        "0.20 0.24 0.33 rg BT /F1 10 Tf {} {:.2} Td ({}) Tj ET",
                        MARGIN,
                        cursor as f64,
                        escape(&line)
                    ));
                    cursor -= 15;
                }
            }
        }
    }
    flush(&mut pages, &mut content, &mut cursor);
    if pages.is_empty() {
        pages.push(String::new());
    }

    let mut objects: Vec<String> = vec![String::new(), String::new(), String::new()];
    let mut page_ids: Vec<usize> = Vec::new();

    for page in &pages {
        let page_id = objects.len() + 1;
        let content_id = page_id + 1;
        objects.push(format!(
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {} {}] /Resources << /Font << /F1 3 0 R >> >> /Contents {} 0 R >>",
            PAGE_WIDTH, PAGE_HEIGHT, content_id
        ));
        objects.push(format!("<< /Length {} >>\nstream\n{}\nendstream", page.len(), page));
        page_ids.push(page_id);
    }

    let kids: Vec<String> = page_ids.iter().map(|id| format!("{} 0 R", id)).collect();
    objects[0] = "<< /Type /Catalog /Pages 2 0 R >>".to_string();
    objects[1] = format!("<< /Type /Pages /Kids [{}] /Count {} >>", kids.join(" "), page_ids.len());
    objects[2] =
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>".to_string();

    let mut out = String::from("%PDF-1.4\n");
    let mut offsets: Vec<usize> = Vec::new();
    for (index, body) in objects.iter().enumerate() {
        offsets.push(out.len());
        out.push_str(&format!("{} 0 obj\n{}\nendobj\n", index + 1, body));
    }

    let xref_start = out.len();
    out.push_str(&format!("xref\n0 {}\n", objects.len() + 1));
    out.push_str("0000000000 65535 f \n");
    for offset in &offsets {
        out.push_str(&format!("{:010} 00000 n \n", offset));
    }
    out.push_str(&format!(
        "trailer\n<< /Size {} /Root 1 0 R /Info << /Producer (Werkatos PC Inspector) >> >>\nstartxref\n{}\n%%EOF\n",
        objects.len() + 1,
        xref_start
    ));

    out.into_bytes()
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn produces_a_valid_pdf_envelope() {
        let report = json!({
            "session": {"id": "s1", "module": "memory", "profile": "standard"},
            "verdict": "PASS",
            "generated_at": "2026-01-01T00:00:00Z",
            "fingerprint": "abc",
            "evidence": {"checks": [{"name": "Pattern", "passed": true, "detail": "ok"}],
                         "metrics": {"pattern_mb_s": 3600.0}}
        });
        let bytes = render_session_report(&report);
        assert!(bytes.starts_with(b"%PDF-1.4"));
        assert!(bytes.ends_with(b"%%EOF\n"));
        assert!(bytes.len() > 600);
    }

    #[test]
    fn escapes_parentheses_in_text() {
        assert_eq!(escape("a (b) c"), r"a \(b\) c");
        assert_eq!(escape(r"back\slash"), r"back\\slash");
    }
}
