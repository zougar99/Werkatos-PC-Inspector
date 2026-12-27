//! Deterministic advice engine.
//!
//! Every recommendation is the output of a rule that reads a measured value and
//! compares it to a documented threshold. No model, no network, no guessing:
//! the same evidence always produces the same list. Each item names its
//! evidence and declares `automatically_applied: false`, because nothing in
//! this product acts on the user's behalf.

use serde_json::{json, Value};

pub const THERMAL_WARNING_C: f64 = 85.0;
pub const THERMAL_CRITICAL_C: f64 = 92.0;
pub const BATTERY_WEAR_WARNING: f64 = 30.0;
pub const BATTERY_WEAR_CRITICAL: f64 = 60.0;
pub const MEMORY_PRESSURE_PERCENT: f64 = 90.0;
pub const DISK_FREE_WARNING_PERCENT: f64 = 10.0;
pub const DISK_FREE_CRITICAL_PERCENT: f64 = 5.0;
pub const SLOW_SSD_READ_MB_S: f64 = 100.0;

fn advice(
    id: &str,
    severity: &str,
    title: &str,
    rationale: &str,
    actions: Vec<&str>,
    evidence: Value,
    confidence: &str,
) -> Value {
    json!({
        "id": id,
        "severity": severity,
        "title": title,
        "rationale": rationale,
        "actions": actions,
        "evidence": evidence,
        "confidence": confidence,
        "automatically_applied": false,
    })
}

fn number(value: &Value, key: &str) -> Option<f64> {
    value.get(key).and_then(Value::as_f64)
}

fn component<'a>(inventory: &'a Value, name: &str) -> &'a Value {
    inventory.get(name).unwrap_or(&Value::Null)
}

fn supported(value: &Value) -> bool {
    value.get("supported").and_then(Value::as_bool).unwrap_or(false)
}

fn result_metric(results: &[Value], module: &str, key: &str) -> Option<f64> {
    for result in results {
        let evidence = result.get("evidence").unwrap_or(&Value::Null);
        if evidence.get("module").and_then(Value::as_str) != Some(module) {
            continue;
        }
        if let Some(value) = evidence
            .get("metrics")
            .and_then(|metrics| metrics.get(key))
            .and_then(Value::as_f64)
        {
            return Some(value);
        }
    }
    None
}

pub fn items(inventory: &Value, verdict: &Value, changes: &Value, results: &[Value]) -> Vec<Value> {
    let mut found: Vec<Value> = Vec::new();

    // -- failed tests ------------------------------------------------------
    if let Some(components) = verdict.get("components").and_then(Value::as_array) {
        for entry in components {
            if entry.get("status").and_then(Value::as_str) != Some("fail") {
                continue;
            }
            let name = entry.get("component").and_then(Value::as_str).unwrap_or("component");
            let label = entry.get("label").and_then(Value::as_str).unwrap_or(name);
            found.push(advice(
                &format!("verdict.failed.{}", name),
                "critical",
                &format!("{} failed its test", label),
                "A real test produced failing evidence for this component. That is a measured result, not a detection heuristic.",
                vec![
                    "Open Tests & Reports and read the failing check.",
                    "Export the session report and attach it when asking for service.",
                ],
                json!({"component": name, "status": "fail"}),
                "measured",
            ));
        }

        let untested: Vec<&str> = components
            .iter()
            .filter(|entry| {
                entry.get("status").and_then(Value::as_str) == Some("not_tested")
                    && entry.get("supported").and_then(Value::as_bool) == Some(true)
            })
            .filter_map(|entry| entry.get("component").and_then(Value::as_str))
            .collect();

        if !untested.is_empty() {
            let title = format!("{} component(s) detected but never tested", untested.len());
            let rationale = format!(
                "Detection is not a health verdict. Until a test runs, the honest state of {} is unknown.",
                untested.join(", ")
            );
            found.push(advice(
                "verdict.untested",
                "info",
                &title,
                &rationale,
                vec!["Run Diagnostics → Standard to collect evidence for every testable component."],
                json!({"components": untested}),
                "measured",
            ));
        }
    }

    // -- thermal -----------------------------------------------------------
    let cooling = component(inventory, "cooling");
    if let Some(hottest) = number(cooling, "hottest_celsius") {
        if hottest >= THERMAL_WARNING_C {
            let severity = if hottest >= THERMAL_CRITICAL_C { "critical" } else { "warning" };
            found.push(advice(
                "cooling.hot",
                severity,
                &format!("Hottest sensor is {:.1} °C", hottest),
                &format!(
                    "The warning threshold is {:.0} °C and the critical threshold is {:.0} °C. Sustained temperatures above these shorten component life and trigger throttling.",
                    THERMAL_WARNING_C, THERMAL_CRITICAL_C
                ),
                vec![
                    "Clean the intake and exhaust vents, then re-check.",
                    "Confirm every fan reports RPM under Monitoring.",
                ],
                json!({"component": "cooling", "metric": "hottest_celsius", "value": hottest,
                       "source": cooling.get("source")}),
                "measured",
            ));
        }
    }

    // -- battery -----------------------------------------------------------
    let battery = component(inventory, "battery");
    if supported(battery) {
        if let Some(wear) = number(battery, "wear_percent") {
            if wear >= BATTERY_WEAR_WARNING {
                let severity = if wear >= BATTERY_WEAR_CRITICAL { "critical" } else { "warning" };
                found.push(advice(
                    "battery.wear",
                    severity,
                    &format!("Battery has lost {:.0}% of its design capacity", wear),
                    &format!(
                        "Wear is measured as energy_full against energy_design from /sys/class/power_supply. Above {:.0}% the runtime drop becomes noticeable; above {:.0}% the pack usually needs replacing.",
                        BATTERY_WEAR_WARNING, BATTERY_WEAR_CRITICAL
                    ),
                    vec!["Check runtime on battery against your normal workload."],
                    json!({"component": "battery", "metric": "wear_percent", "value": wear,
                           "source": battery.get("source")}),
                    "measured",
                ));
            }
        }
    }

    // -- memory ------------------------------------------------------------
    let memory = component(inventory, "memory");
    if let Some(usage) = number(memory, "usage_percent") {
        if usage >= MEMORY_PRESSURE_PERCENT {
            found.push(advice(
                "memory.pressure",
                "warning",
                &format!("Memory usage is at {:.0}%", usage),
                &format!(
                    "Sustained pressure above {:.0}% forces the kernel to reclaim pages and makes the machine feel slow even when the CPU is idle.",
                    MEMORY_PRESSURE_PERCENT
                ),
                vec!["Close the largest consumers shown under Monitoring → Processes."],
                json!({"component": "memory", "metric": "usage_percent", "value": usage}),
                "measured",
            ));
        }
    }

    // -- storage -----------------------------------------------------------
    let storage = component(inventory, "storage");
    if supported(storage) {
        if let Some(filesystems) = storage.get("filesystems").and_then(Value::as_array) {
            for filesystem in filesystems {
                let used = match number(filesystem, "used_percent") {
                    Some(value) => value,
                    None => continue,
                };
                let free = 100.0 - used;
                if free >= DISK_FREE_WARNING_PERCENT {
                    continue;
                }
                let mount = filesystem.get("mount").and_then(Value::as_str).unwrap_or("/");
                let severity = if free <= DISK_FREE_CRITICAL_PERCENT { "critical" } else { "warning" };
                found.push(advice(
                    &format!("storage.free_space.{}", mount),
                    severity,
                    &format!("{} has {:.0}% free", mount, free),
                    &format!(
                        "Free space below {:.0}% makes writes slow and can break updates; below {:.0}% the system may fail to log or boot cleanly.",
                        DISK_FREE_WARNING_PERCENT, DISK_FREE_CRITICAL_PERCENT
                    ),
                    vec!["Clear caches and old kernels, or move large files elsewhere."],
                    json!({"component": "storage", "metric": "used_percent", "value": used,
                           "source": "/proc/self/mounts + statvfs"}),
                    "measured",
                ));
            }
        }

        if let Some(read_speed) = result_metric(results, "storage", "read_mb_s") {
            let solid_state = storage
                .get("devices")
                .and_then(Value::as_array)
                .map(|devices| {
                    devices.iter().any(|device| {
                        device.get("rotational").and_then(Value::as_bool) == Some(false)
                    })
                })
                .unwrap_or(false);
            if solid_state && read_speed < SLOW_SSD_READ_MB_S {
                found.push(advice(
                    "storage.slow_reads",
                    "warning",
                    &format!("Sequential read measured at {:.0} MB/s", read_speed),
                    &format!(
                        "A healthy SATA SSD usually sustains several hundred MB/s; below {:.0} MB/s suggests a worn cell, a bad cable or a link running at the wrong speed.",
                        SLOW_SSD_READ_MB_S
                    ),
                    vec!["Re-run the storage test to rule out a one-off measurement."],
                    json!({"component": "storage", "metric": "read_mb_s", "value": read_speed}),
                    "measured",
                ));
            }
        }
    }

    // -- pcie --------------------------------------------------------------
    let pcie = component(inventory, "pcie");
    if supported(pcie) {
        if let Some(devices) = pcie.get("devices").and_then(Value::as_array) {
            for device in devices {
                if device.get("width_downgraded").and_then(Value::as_bool) != Some(true) {
                    continue;
                }
                let bdf = device.get("bdf").and_then(Value::as_str).unwrap_or("device");
                let current = device.get("current_link_width").and_then(Value::as_i64).unwrap_or(0);
                let maximum = device.get("max_link_width").and_then(Value::as_i64).unwrap_or(0);
                found.push(advice(
                    &format!("pcie.width.{}", bdf),
                    "warning",
                    &format!("{} links at x{} but supports x{}", bdf, current, maximum),
                    "Link width only shrinks when the slot, the riser or the card cannot provide more lanes, so this is a real limitation rather than an idle power state.",
                    vec!["Reseat the card and check the slot's lane allocation in the manual."],
                    json!({"component": "pcie", "metric": "current_link_width", "value": current,
                           "source": format!("/sys/bus/pci/devices/{}/current_link_width", bdf)}),
                    "measured",
                ));
            }
        }

        let fatal = pcie.get("aer_fatal_total").and_then(Value::as_i64).unwrap_or(0);
        let correctable = pcie.get("aer_correctable_total").and_then(Value::as_i64).unwrap_or(0);
        if fatal > 0 {
            found.push(advice(
                "pcie.aer_fatal",
                "critical",
                &format!("{} fatal PCIe error(s) recorded", fatal),
                "Fatal AER errors mean a transaction could not be completed. Linux usually resets the link; repeated occurrences point at a hardware or firmware fault.",
                vec!["Update the platform firmware, then re-run Diagnostics → PCIe."],
                json!({"component": "pcie", "metric": "aer_fatal_total", "value": fatal}),
                "measured",
            ));
        } else if correctable > 100 {
            found.push(advice(
                "pcie.aer_correctable",
                "warning",
                &format!("{} correctable PCIe errors recorded", correctable),
                "Correctable errors are recovered automatically, but a climbing count usually means a marginal cable, riser or slot.",
                vec!["Reseat the card, then watch whether the counter keeps climbing."],
                json!({"component": "pcie", "metric": "aer_correctable_total", "value": correctable}),
                "measured",
            ));
        }
    }

    // -- power -------------------------------------------------------------
    let power = component(inventory, "power");
    if power.is_object() && !supported(power) {
        let reason = power
            .get("reason")
            .and_then(Value::as_str)
            .unwrap_or("Neither RAPL nor a battery power node is exposed by this machine.");
        found.push(advice(
            "power.no_telemetry",
            "info",
            "Package power cannot be measured here",
            reason,
            vec!["This is a platform limitation, not a fault. Battery and thermal data still work."],
            json!({"component": "power", "metric": "supported", "value": false}),
            "inferred",
        ));
    }

    // -- firmware ----------------------------------------------------------
    let firmware = component(inventory, "firmware");
    if firmware.get("secure_boot").and_then(Value::as_bool) == Some(false) {
        found.push(advice(
            "firmware.secure_boot_off",
            "info",
            "Secure Boot is disabled",
            "Read from /sys/firmware/efi/efivars. This is a choice, not a defect — but it changes what an attacker can do with early boot code.",
            vec!["Enable Secure Boot in firmware settings if your distribution supports it."],
            json!({"component": "firmware", "metric": "secure_boot", "value": false}),
            "measured",
        ));
    }

    // -- changes -----------------------------------------------------------
    let high = changes
        .get("by_severity")
        .and_then(|counts| counts.get("high"))
        .and_then(Value::as_i64)
        .unwrap_or(0);
    if high > 0 {
        found.push(advice(
            "changes.structural",
            "info",
            &format!("{} structural change(s) since the previous snapshot", high),
            "Serial numbers, firmware versions, drivers or whole components changed. These are the changes that break comparisons between sessions.",
            vec!["Open the What Changed panel to see both sides of every change."],
            json!({"component": "system", "metric": "changes_high", "value": high}),
            "measured",
        ));
    }

    let rank = |severity: &str| match severity {
        "critical" => 0,
        "warning" => 1,
        _ => 2,
    };
    found.sort_by(|left, right| {
        let left_severity = left.get("severity").and_then(Value::as_str).unwrap_or("info");
        let right_severity = right.get("severity").and_then(Value::as_str).unwrap_or("info");
        rank(left_severity).cmp(&rank(right_severity)).then_with(|| {
            let left_id = left.get("id").and_then(Value::as_str).unwrap_or("");
            let right_id = right.get("id").and_then(Value::as_str).unwrap_or("");
            left_id.cmp(right_id)
        })
    });
    found
}

pub fn report(inventory: &Value, verdict: &Value, changes: &Value, results: &[Value]) -> Value {
    let items = items(inventory, verdict, changes, results);
    let mut critical = 0;
    let mut warning = 0;
    let mut info = 0;
    for item in &items {
        match item.get("severity").and_then(Value::as_str) {
            Some("critical") => critical += 1,
            Some("warning") => warning += 1,
            _ => info += 1,
        }
    }

    let total = items.len();
    let headline = if critical > 0 {
        format!("{} critical finding(s) need attention now.", critical)
    } else if warning > 0 {
        format!("{} recommendation(s) worth acting on.", warning)
    } else if total > 0 {
        format!("Nothing urgent — {} informational note(s).", info)
    } else {
        "No recommendation: nothing measured crossed a threshold.".to_string()
    };

    json!({
        "headline": headline,
        "counts": {"critical": critical, "warning": warning, "info": info},
        "items": items,
        "total": total,
        "policy": {
            "mode": "deterministic-rules",
            "network_required": false,
            "thresholds": {
                "thermal_warning_c": THERMAL_WARNING_C,
                "thermal_critical_c": THERMAL_CRITICAL_C,
                "battery_wear_warning_percent": BATTERY_WEAR_WARNING,
                "battery_wear_critical_percent": BATTERY_WEAR_CRITICAL,
                "memory_pressure_percent": MEMORY_PRESSURE_PERCENT,
                "disk_free_warning_percent": DISK_FREE_WARNING_PERCENT,
            },
        },
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_clean_inventory_produces_nothing() {
        let inventory = json!({
            "cooling": {"supported": true, "hottest_celsius": 50.0},
            "memory": {"supported": true, "usage_percent": 30.0},
            "storage": {"supported": true, "devices": [], "filesystems": []},
            "pcie": {"supported": true, "devices": [], "width_downgraded": []},
            "power": {"supported": true},
            "firmware": {"supported": true, "secure_boot": true},
        });
        let verdict = json!({"components": []});
        let report = report(&inventory, &verdict, &json!({}), &[]);
        assert_eq!(report.get("total").and_then(Value::as_u64), Some(0));
    }

    #[test]
    fn hot_sensor_is_flagged() {
        let inventory = json!({"cooling": {"supported": true, "hottest_celsius": 95.0}});
        let report = report(&inventory, &json!({"components": []}), &json!({}), &[]);
        let items = report.get("items").and_then(Value::as_array).unwrap();
        assert_eq!(items[0].get("id").and_then(Value::as_str), Some("cooling.hot"));
        assert_eq!(items[0].get("severity").and_then(Value::as_str), Some("critical"));
        assert_eq!(items[0].get("automatically_applied").and_then(Value::as_bool), Some(false));
    }

    #[test]
    fn advice_is_sorted_by_severity() {
        let inventory = json!({
            "cooling": {"supported": true, "hottest_celsius": 88.0},
            "power": {"supported": false, "reason": "no RAPL"},
        });
        let report = report(&inventory, &json!({"components": []}), &json!({}), &[]);
        let items = report.get("items").and_then(Value::as_array).unwrap();
        assert_eq!(items[0].get("severity").and_then(Value::as_str), Some("warning"));
        assert_eq!(items[1].get("severity").and_then(Value::as_str), Some("info"));
    }
}
