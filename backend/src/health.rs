//! Evidence-based health verdict.
//!
//! A component is `ok` only when a real test passed. Detection is never health.
//! Pure function: it takes the inventory and the stored results and returns the
//! verdict, which is what makes this rule testable in isolation.

use serde_json::{json, Value};
use std::collections::HashMap;

const COMPONENTS: [(&str, &str); 14] = [
    ("cpu", "CPU"),
    ("gpu", "GPU"),
    ("memory", "Memory"),
    ("storage", "Storage"),
    ("battery", "Battery"),
    ("motherboard", "Motherboard"),
    ("firmware", "Firmware"),
    ("network", "Network"),
    ("display", "Display"),
    ("cooling", "Cooling"),
    ("input", "Input Devices"),
    ("audio", "Audio"),
    ("pcie", "PCIe Links"),
    ("power", "Power"),
];

const METRIC_LABELS: [(&str, &str, &str); 10] = [
    ("pattern_mb_s", "Pattern", "MB/s"),
    ("read_mb_s", "Read", "MB/s"),
    ("write_mb_s", "Write", "MB/s"),
    ("memory_written_mb", "Pattern size", "MB"),
    ("wear_percent", "Wear", "%"),
    ("health_percent", "Battery health", "%"),
    ("cpu_usage_percent", "CPU usage", "%"),
    ("per_core_spread", "Core spread", "%"),
    ("interfaces_up", "Interfaces up", ""),
    ("hottest_celsius", "Hottest sensor", "°C"),
];

fn humanise(key: &str, value: &Value) -> Option<Value> {
    let number = value.as_f64()?;
    if number == 0.0 && (key == "cpu_usage_percent" || key == "per_core_spread") {
        return None;
    }
    let (label, unit) = METRIC_LABELS
        .iter()
        .find(|(name, _, _)| *name == key)
        .map(|(_, label, unit)| (*label, *unit))
        .unwrap_or((key, ""));
    let text = if number.fract() == 0.0 {
        format!("{}", number as i64)
    } else {
        format!("{:.1}", number)
    };
    Some(json!({ "key": key, "label": label, "value": text, "unit": unit }))
}

pub fn verdict(inventory: &Value, results: &HashMap<String, Value>) -> Value {
    let mut components: Vec<Value> = Vec::new();

    for (component, label) in COMPONENTS {
        let data = inventory.get(component).cloned().unwrap_or(Value::Null);
        let supported = data.get("supported").and_then(Value::as_bool).unwrap_or(false);

        if !supported {
            let reason = data
                .get("reason")
                .and_then(Value::as_str)
                .unwrap_or("Not exposed by this machine — no evidence source.");
            components.push(json!({
                "component": component,
                "label": label,
                "supported": false,
                "testable": false,
                "status": "not_supported",
                "status_label": "Not Supported",
                "summary": reason,
                "last_test": Value::Null,
            }));
            continue;
        }

        let result = results.get(component);
        let (result, evidence) = match result {
            Some(result) => (
                result,
                result.get("evidence").cloned().unwrap_or(Value::Null),
            ),
            None => {
                components.push(json!({
                    "component": component,
                    "label": label,
                    "supported": true,
                    "testable": true,
                    "status": "not_tested",
                    "status_label": "Not Tested",
                    "summary": "Hardware detected but never tested — detection alone is not a health verdict.",
                    "last_test": Value::Null,
                }));
                continue;
            }
        };

        let raw_verdict = result.get("verdict").and_then(Value::as_str).unwrap_or("NOT_TESTED");
        let passed = result.get("checks_passed").and_then(Value::as_i64).unwrap_or(0);
        let total = result.get("checks_total").and_then(Value::as_i64).unwrap_or(0);

        let (status, status_label, summary) = match raw_verdict {
            "PASS" => ("ok", "OK", format!("Verified by a passing test ({}/{} checks).", passed, total)),
            "WARNING" => (
                "attention",
                "Attention",
                format!("{} of {} checks did not pass.", (total - passed).max(1), total.max(1)),
            ),
            "FAIL" => (
                "fail",
                "Fail",
                "Test failed — see the failing checks in Tests & Reports.".to_string(),
            ),
            _ => (
                "not_tested",
                "Not Tested",
                evidence
                    .get("summary")
                    .and_then(Value::as_str)
                    .unwrap_or("The test produced no usable evidence for this component.")
                    .to_string(),
            ),
        };

        let chips: Vec<Value> = evidence
            .get("metrics")
            .and_then(Value::as_object)
            .map(|metrics| {
                metrics
                    .iter()
                    .filter_map(|(key, value)| humanise(key, value))
                    .take(4)
                    .collect()
            })
            .unwrap_or_default();

        components.push(json!({
            "component": component,
            "label": label,
            "supported": true,
            "testable": true,
            "status": status,
            "status_label": status_label,
            "summary": summary,
            "last_test": {
                "session_id": result.get("session_id"),
                "verdict": raw_verdict,
                "profile": evidence.get("profile"),
                "created_at": result.get("created_at"),
                "checks_passed": passed,
                "checks_total": total,
                "chips": chips,
            },
        }));
    }

    let testable: Vec<&Value> = components
        .iter()
        .filter(|component| component.get("supported").and_then(Value::as_bool) == Some(true))
        .collect();
    let verified: Vec<&Value> = testable
        .iter()
        .filter(|component| {
            matches!(
                component.get("status").and_then(Value::as_str),
                Some("ok") | Some("attention") | Some("fail")
            )
        })
        .copied()
        .collect();

    let count = |status: &str| {
        components
            .iter()
            .filter(|component| component.get("status").and_then(Value::as_str) == Some(status))
            .count()
    };

    let fails = count("fail");
    let attentions = count("attention");
    let untested = count("not_tested");
    let not_supported = count("not_supported");

    let untested_names: Vec<String> = components
        .iter()
        .filter(|component| component.get("status").and_then(Value::as_str) == Some("not_tested"))
        .filter_map(|component| {
            component.get("label").and_then(Value::as_str).map(|label| label.to_string())
        })
        .collect();
    let attention_names: Vec<String> = components
        .iter()
        .filter(|component| component.get("status").and_then(Value::as_str) == Some("attention"))
        .filter_map(|component| {
            component.get("label").and_then(Value::as_str).map(|label| label.to_string())
        })
        .collect();

    let (state, headline, detail) = if fails > 0 {
        (
            "problem_found",
            "Problem Found",
            format!("{} component(s) failed a test.", fails),
        )
    } else if attentions > 0 {
        (
            "attention_needed",
            "Attention Needed",
            format!("{} component(s) need review.", attentions),
        )
    } else if untested > 0 {
        (
            "not_fully_tested",
            "Not Fully Tested",
            format!(
                "{} component(s) have no test evidence yet: {}.",
                untested,
                untested_names.join(", ")
            ),
        )
    } else {
        (
            "no_problems_detected",
            "No Problems Detected",
            "Every testable component passed a real test.".to_string(),
        )
    };

    let coverage = if testable.is_empty() {
        0.0
    } else {
        ((verified.len() as f64 / testable.len() as f64) * 1000.0).round() / 10.0
    };

    // The next action is computed here so every frontend shows the same
    // instruction instead of inventing its own.
    let next_action = if fails > 0 {
        "Open Tests & Reports and read the failing checks.".to_string()
    } else if !untested_names.is_empty() {
        format!(
            "Run the full diagnostic to collect evidence for {} component(s): {}.",
            untested_names.len(),
            untested_names.join(", ")
        )
    } else if !attention_names.is_empty() {
        format!("Review the attention items: {}.", attention_names.join(", "))
    } else {
        "Nothing to do: every testable component passed a real test.".to_string()
    };

    json!({
        "state": state,
        "headline": headline,
        "detail": detail,
        "next_action": next_action,
        "untested_components": components
            .iter()
            .filter(|component| component.get("status").and_then(Value::as_str) == Some("not_tested"))
            .filter_map(|component| component.get("component").cloned())
            .collect::<Vec<_>>(),
        "coverage_percent": coverage,
        "verified_count": verified.len(),
        "testable_count": testable.len(),
        "not_supported_count": not_supported,
        "counts": {
            "ok": count("ok"),
            "attention": attentions,
            "fail": fails,
            "not_tested": untested,
            "not_supported": not_supported,
        },
        "components": components,
        "generated_from": "inventory + stored test evidence",
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn inventory() -> Value {
        json!({
            "cpu": {"supported": true, "model": "Test CPU"},
            "memory": {"supported": true, "total_bytes": 8589934592u64},
            "storage": {"supported": true, "devices": []},
            "firmware": {"supported": true, "boot_mode": "UEFI"},
            "network": {"supported": true, "interfaces_up": 1},
            "gpu": {"supported": false, "reason": "no PCI"},
            "battery": {"supported": false, "reason": "desktop"},
            "motherboard": {"supported": false, "reason": "no DMI"},
            "display": {"supported": false, "reason": "no DRM"},
            "cooling": {"supported": false, "reason": "no hwmon"},
            "input": {"supported": false, "reason": "none"},
            "audio": {"supported": false, "reason": "none"},
            "pcie": {"supported": true, "devices": [], "width_downgraded": []},
            "power": {"supported": true, "rapl": {"supported": true}},
        })
    }

    fn pass(module: &str) -> (String, Value) {
        (
            module.to_string(),
            json!({
                "session_id": "s", "module": module, "verdict": "PASS",
                "checks_passed": 3, "checks_total": 3, "created_at": "2026-01-01T00:00:00Z",
                "evidence": {"profile": "standard", "metrics": {"pattern_mb_s": 3648.55}}
            }),
        )
    }

    #[test]
    fn detection_alone_is_never_ok() {
        let verdict = verdict(&inventory(), &HashMap::new());
        assert_eq!(verdict.get("state").and_then(Value::as_str), Some("not_fully_tested"));
        let cpu = verdict
            .get("components")
            .and_then(Value::as_array)
            .unwrap()
            .iter()
            .find(|component| component.get("component").and_then(Value::as_str) == Some("cpu"))
            .unwrap();
        assert_eq!(cpu.get("status").and_then(Value::as_str), Some("not_tested"));
    }

    #[test]
    fn everything_passing_is_clean() {
        let mut results = HashMap::new();
        for module in ["cpu", "memory", "storage", "firmware", "network", "pcie", "power"] {
            let (key, value) = pass(module);
            results.insert(key, value);
        }
        let verdict = verdict(&inventory(), &results);
        assert_eq!(
            verdict.get("state").and_then(Value::as_str),
            Some("no_problems_detected")
        );
        assert_eq!(verdict.get("coverage_percent").and_then(Value::as_f64), Some(100.0));
    }

    #[test]
    fn failure_dominates() {
        let mut results = HashMap::new();
        results.insert(
            "cpu".to_string(),
            json!({"session_id": "s", "module": "cpu", "verdict": "FAIL",
                   "checks_passed": 1, "checks_total": 3, "evidence": {}}),
        );
        let verdict = verdict(&inventory(), &results);
        assert_eq!(verdict.get("state").and_then(Value::as_str), Some("problem_found"));
    }

    #[test]
    fn unsupported_components_are_excluded_from_coverage() {
        let mut results = HashMap::new();
        for module in ["cpu", "memory", "storage", "firmware", "network", "pcie", "power"] {
            let (key, value) = pass(module);
            results.insert(key, value);
        }
        let verdict = verdict(&inventory(), &results);
        assert_eq!(verdict.get("counts").unwrap().get("not_supported").and_then(Value::as_i64), Some(7));
    }

    #[test]
    fn metric_humanisation_names_units() {
        let chip = humanise("pattern_mb_s", &json!(3648.55)).unwrap();
        assert_eq!(chip.get("label").and_then(Value::as_str), Some("Pattern"));
        assert_eq!(chip.get("unit").and_then(Value::as_str), Some("MB/s"));
        assert!(humanise("cpu_usage_percent", &json!(0)).is_none());
    }
}
