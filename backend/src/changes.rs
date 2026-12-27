//! Structural change detection between hardware snapshots.
//!
//! Comparing JSON strings reports uptime and CPU usage as "changes", which
//! drowns the one line that matters. This walks the two trees instead: volatile
//! keys are skipped, list entries are matched by identity, and every entry
//! keeps both sides so the UI can show "16 GB -> 8 GB" rather than a rumour.

use serde_json::{json, Map, Value};

/// Values that move on every read and must never count as a change.
const VOLATILE_KEYS: [&str; 34] = [
    "uptime_seconds",
    "load",
    "usage_percent",
    "used_bytes",
    "available_bytes",
    "free_bytes",
    "current_mhz",
    "current_link_speed",
    "current_link_width",
    "per_core_percent",
    "per_core_mhz",
    "temperature_c",
    "hottest_celsius",
    "hottest_label",
    "thermal_headroom",
    "watts",
    "energy_uj",
    "power_w",
    "package_watts",
    "samples",
    "measured_zones",
    "buffers_bytes",
    "cached_bytes",
    "used_human",
    "free_human",
    "total_human",
    "size_human",
    "used_percent",
    "swap_used_bytes",
    "capacity_percent",
    "power_now_uw",
    "eta_seconds",
    "status",
    "cycle_count",
];

/// Keys whose change means "this is not the same machine".
const HIGH_SEVERITY_KEYS: [&str; 19] = [
    "serial",
    "firmware",
    "bios",
    "bios_version",
    "version",
    "driver",
    "kernel",
    "model",
    "vendor",
    "product_name",
    "board_name",
    "hostname",
    "architecture",
    "boot_mode",
    "secure_boot",
    "supported",
    "detected",
    "energy_uj",
    "speed_mhz",
];

const MEDIUM_SEVERITY_KEYS: [&str; 10] = [
    "total_bytes",
    "size_bytes",
    "capacity_percent",
    "health_percent",
    "wear_percent",
    "logical_cores",
    "physical_cores",
    "modules",
    "devices",
    "interfaces_up",
];

const IDENTITY_KEYS: [&str; 8] = ["bdf", "name", "device", "zone", "id", "model", "mount", "port"];

fn is_volatile(key: &str) -> bool {
    VOLATILE_KEYS.contains(&key)
}

fn leaf_of(path: &str) -> &str {
    let tail = path.rsplit('.').next().unwrap_or(path);
    tail.split('[').next().unwrap_or(tail)
}

fn severity(path: &str, kind: &str) -> &'static str {
    let leaf = leaf_of(path);
    if HIGH_SEVERITY_KEYS.contains(&leaf) {
        return "high";
    }
    if kind == "added" || kind == "removed" {
        return if path.matches('.').count() <= 1 { "high" } else { "medium" };
    }
    if MEDIUM_SEVERITY_KEYS.contains(&leaf) {
        return "medium";
    }
    "info"
}

fn short(value: &Value) -> Value {
    match value {
        Value::Array(items) => {
            let names: Vec<String> = items
                .iter()
                .filter_map(|item| {
                    IDENTITY_KEYS
                        .iter()
                        .find_map(|key| item.get(*key).and_then(Value::as_str))
                        .map(|name| name.to_string())
                })
                .collect();
            if !names.is_empty() && names.len() == items.len() && names.len() <= 4 {
                json!(names.join(", "))
            } else {
                json!(format!("{} item(s)", items.len()))
            }
        }
        Value::Object(map) => {
            let mut keys: Vec<&str> = map.keys().map(|key| key.as_str()).collect();
            keys.sort();
            let shown: Vec<&str> = keys.iter().take(4).cloned().collect();
            let suffix = if keys.len() > 4 { "…" } else { "" };
            json!(format!("{{{}{}}}", shown.join(", "), suffix))
        }
        other => other.clone(),
    }
}

fn entry(path: &str, kind: &str, previous: Option<&Value>, current: Option<&Value>) -> Value {
    json!({
        "path": path,
        "kind": kind,
        "severity": severity(path, kind),
        "previous": previous.map(short).unwrap_or(Value::Null),
        "current": current.map(short).unwrap_or(Value::Null),
    })
}

fn walk(previous: &Value, current: &Value, path: &str, depth: usize, out: &mut Vec<Value>) {
    if depth > 10 {
        return;
    }

    match (previous, current) {
        (Value::Object(before), Value::Object(after)) => {
            let mut keys: Vec<&String> = before.keys().chain(after.keys()).collect();
            keys.sort();
            keys.dedup();
            for key in keys {
                if is_volatile(key) {
                    continue;
                }
                let child = if path.is_empty() { key.clone() } else { format!("{}.{}", path, key) };
                match (before.get(key), after.get(key)) {
                    (None, Some(value)) => out.push(entry(&child, "added", None, Some(value))),
                    (Some(value), None) => out.push(entry(&child, "removed", Some(value), None)),
                    (Some(left), Some(right)) => walk(left, right, &child, depth + 1, out),
                    (None, None) => {}
                }
            }
        }
        (Value::Array(before), Value::Array(after)) => {
            let scalar_list = before
                .iter()
                .chain(after.iter())
                .all(|item| !item.is_object() && !item.is_array());
            if scalar_list {
                if before != after {
                    out.push(entry(path, "changed", Some(previous), Some(current)));
                }
                return;
            }

            let mut before_index: Map<String, Value> = Map::new();
            let mut after_index: Map<String, Value> = Map::new();
            for (index, item) in before.iter().enumerate() {
                before_index.insert(identity(item).unwrap_or_else(|| format!("index={}", index)), item.clone());
            }
            for (index, item) in after.iter().enumerate() {
                after_index.insert(identity(item).unwrap_or_else(|| format!("index={}", index)), item.clone());
            }

            let mut keys: Vec<&String> = before_index.keys().chain(after_index.keys()).collect();
            keys.sort();
            keys.dedup();
            for key in keys {
                let child = format!("{}[{}]", path, key);
                match (before_index.get(key), after_index.get(key)) {
                    (None, Some(value)) => out.push(entry(&child, "added", None, Some(value))),
                    (Some(value), None) => out.push(entry(&child, "removed", Some(value), None)),
                    (Some(left), Some(right)) => walk(left, right, &child, depth + 1, out),
                    (None, None) => {}
                }
            }
        }
        _ => {
            if previous != current {
                out.push(entry(path, "changed", Some(previous), Some(current)));
            }
        }
    }
}

fn identity(item: &Value) -> Option<String> {
    IDENTITY_KEYS
        .iter()
        .find_map(|key| item.get(*key).and_then(Value::as_str).map(|value| format!("{}={}", key, value)))
}

pub fn component_of(path: &str) -> String {
    let head = path.split('.').next().unwrap_or(path);
    let head = head.split('[').next().unwrap_or(head);
    if head.is_empty() {
        "system".to_string()
    } else {
        head.to_string()
    }
}

pub fn compare(previous: &Value, current: &Value) -> Vec<Value> {
    let mut out = Vec::new();
    walk(previous, current, "", 0, &mut out);
    out
}

pub fn summarise(entries: &[Value]) -> Value {
    let high = entries
        .iter()
        .filter(|entry| entry.get("severity").and_then(Value::as_str) == Some("high"))
        .count();
    let medium = entries
        .iter()
        .filter(|entry| entry.get("severity").and_then(Value::as_str) == Some("medium"))
        .count();

    let mut components: Vec<String> = entries
        .iter()
        .filter_map(|entry| entry.get("path").and_then(Value::as_str))
        .map(component_of)
        .collect();
    components.sort();
    components.dedup();

    let headline = if entries.is_empty() {
        "No hardware changes since the previous snapshot.".to_string()
    } else if high > 0 {
        let mut topics: Vec<String> = entries
            .iter()
            .filter(|entry| entry.get("severity").and_then(Value::as_str) == Some("high"))
            .filter_map(|entry| entry.get("path").and_then(Value::as_str))
            .map(component_of)
            .collect();
        topics.sort();
        topics.dedup();
        format!(
            "{} structural change(s) since the previous snapshot — {}.",
            high,
            topics.join(", ")
        )
    } else {
        format!("{} minor change(s) since the previous snapshot.", entries.len())
    };

    json!({
        "total": entries.len(),
        "by_severity": { "high": high, "medium": medium, "info": entries.len() - high - medium },
        "components": components,
        "headline": headline,
        "entries": entries,
    })
}

/// Compare a newest-first list of stored snapshots pairwise.
pub fn since(snapshots: &[Value]) -> Value {
    if snapshots.len() < 2 {
        return json!({
            "available": false,
            "reason": "A second snapshot is needed before anything can be compared.",
            "timeline": [],
        });
    }

    let mut timeline: Vec<Value> = Vec::new();
    for index in 0..snapshots.len() - 1 {
        let newer = &snapshots[index];
        let older = &snapshots[index + 1];
        let before = older.get("payload").cloned().unwrap_or(Value::Null);
        let after = newer.get("payload").cloned().unwrap_or(Value::Null);
        let summary = summarise(&compare(&before, &after));
        let entries: Vec<Value> = summary
            .get("entries")
            .and_then(Value::as_array)
            .map(|items| items.iter().take(25).cloned().collect())
            .unwrap_or_default();

        timeline.push(json!({
            "from": {"id": older.get("id"), "created_at": older.get("created_at")},
            "to": {"id": newer.get("id"), "created_at": newer.get("created_at")},
            "total": summary.get("total"),
            "by_severity": summary.get("by_severity"),
            "headline": summary.get("headline"),
            "entries": entries,
        }));
    }

    let latest = timeline.first().cloned().unwrap_or(Value::Null);
    json!({ "available": true, "reason": Value::Null, "timeline": timeline, "latest": latest })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn identical_snapshots_produce_nothing() {
        let value = json!({"cpu": {"model": "Ryzen", "logical_cores": 16}});
        assert!(compare(&value, &value).is_empty());
    }

    #[test]
    fn volatile_values_are_ignored() {
        let before = json!({"system": {"uptime_seconds": 10, "hostname": "shop"}});
        let after = json!({"system": {"uptime_seconds": 9000, "hostname": "shop"}});
        assert!(compare(&before, &after).is_empty());
    }

    #[test]
    fn serial_change_is_high_severity() {
        let before = json!({"storage": {"devices": [{"name": "nvme0n1", "serial": "AAA"}]}});
        let after = json!({"storage": {"devices": [{"name": "nvme0n1", "serial": "BBB"}]}});
        let entries = compare(&before, &after);
        assert_eq!(entries.len(), 1);
        assert_eq!(entries[0].get("severity").and_then(Value::as_str), Some("high"));
    }

    #[test]
    fn list_order_does_not_create_changes() {
        let before = json!({"storage": {"devices": [{"name": "sda"}, {"name": "sdb"}]}});
        let after = json!({"storage": {"devices": [{"name": "sdb"}, {"name": "sda"}]}});
        assert!(compare(&before, &after).is_empty());
    }

    #[test]
    fn needs_two_snapshots() {
        let result = since(&[]);
        assert_eq!(result.get("available").and_then(Value::as_bool), Some(false));
    }
}
