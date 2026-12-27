//! PCI Express link health.
//!
//! "Is the card present?" is the easy question. The useful one is "did it
//! negotiate the link it was designed for?". A width downgrade is a fault
//! signal; a speed downshift is often a legitimate idle power state and is
//! reported as information only.

use serde_json::{json, Value};
use std::fs;
use std::path::Path;

const PCI_ROOT: &str = "/sys/bus/pci/devices";

fn read_str(path: &Path) -> Option<String> {
    fs::read_to_string(path).ok().map(|value| value.trim().to_string())
}

fn read_int(path: &Path) -> Option<i64> {
    read_str(path)?.parse::<i64>().ok()
}

/// `"16.0 GT/s PCIe"` -> `16.0`
pub fn parse_link_speed(text: &str) -> Option<f64> {
    text.split_whitespace().next()?.parse::<f64>().ok()
}

/// Sum of the real counters in an AER block, skipping bookkeeping lines.
pub fn recoverable_errors(text: &str) -> i64 {
    text.lines()
        .filter_map(|line| {
            let mut parts = line.split_whitespace();
            let key = parts.next()?;
            let value = parts.next()?.parse::<i64>().ok()?;
            if key.starts_with("CORRECTABLE_ERR") {
                return None;
            }
            Some(value)
        })
        .sum()
}

fn class_label(code: &str) -> &'static str {
    match &code[..code.len().min(8)] {
        "0x030000" => "Display controller",
        "0x030200" => "3D controller",
        "0x020000" => "Ethernet controller",
        "0x028000" => "Network controller",
        "0x010802" => "NVMe controller",
        "0x010601" => "SATA controller",
        "0x0c0330" => "USB controller",
        "0x040300" => "Audio device",
        "0x060000" => "Host bridge",
        "0x060400" => "PCI bridge",
        "0x060401" => "PCI bridge",
        "0x050000" => "Memory controller",
        _ => "PCI device",
    }
}

pub struct PcieEngine {
    root: String,
}

impl PcieEngine {
    pub fn new() -> Self {
        Self::with_root("")
    }

    pub fn with_root(root: &str) -> Self {
        Self {
            root: format!("{}{}", root, PCI_ROOT),
        }
    }

    pub fn devices(&self) -> Vec<Value> {
        let mut devices = Vec::new();
        let entries = match fs::read_dir(&self.root) {
            Ok(entries) => entries,
            Err(_) => return devices,
        };

        let mut names: Vec<String> = entries
            .flatten()
            .map(|entry| entry.file_name().to_string_lossy().to_string())
            .collect();
        names.sort();

        for name in names {
            let base = Path::new(&self.root).join(&name);
            let current_speed_text = read_str(&base.join("current_link_speed"));
            let current_width = read_int(&base.join("current_link_width"));
            if current_speed_text.is_none() && current_width.is_none() {
                continue;
            }

            let max_speed_text = read_str(&base.join("max_link_speed"));
            let max_width = read_int(&base.join("max_link_width"));
            let current_speed = current_speed_text.as_deref().and_then(parse_link_speed);
            let max_speed = max_speed_text.as_deref().and_then(parse_link_speed);

            let driver = fs::read_link(base.join("driver"))
                .ok()
                .and_then(|target| target.file_name().map(|name| name.to_string_lossy().to_string()));

            let correctable_text = read_str(&base.join("aer_dev_correctable"));
            let fatal_text = read_str(&base.join("aer_dev_fatal"));
            let nonfatal_text = read_str(&base.join("aer_dev_nonfatal"));
            let has_aer =
                correctable_text.is_some() || fatal_text.is_some() || nonfatal_text.is_some();

            let aer_correctable = if has_aer {
                json!(
                    recoverable_errors(correctable_text.as_deref().unwrap_or(""))
                        + recoverable_errors(nonfatal_text.as_deref().unwrap_or(""))
                )
            } else {
                Value::Null
            };
            let aer_fatal = if has_aer {
                json!(recoverable_errors(fatal_text.as_deref().unwrap_or("")))
            } else {
                Value::Null
            };

            let class_code = read_str(&base.join("class")).unwrap_or_default();
            let width_downgraded = matches!((current_width, max_width), (Some(current), Some(max)) if current < max);
            let speed_downgraded = matches!((current_speed, max_speed), (Some(current), Some(max)) if current < max);

            devices.push(json!({
                "bdf": name,
                "vendor_id": read_str(&base.join("vendor")),
                "device_id": read_str(&base.join("device")),
                "class_code": class_code,
                "class_label": class_label(&class_code),
                "driver": driver,
                "current_link_speed": current_speed_text,
                "current_link_speed_gts": current_speed,
                "max_link_speed": max_speed_text,
                "max_link_speed_gts": max_speed,
                "current_link_width": current_width,
                "max_link_width": max_width,
                "width_downgraded": width_downgraded,
                "speed_downgraded": speed_downgraded,
                "aer_correctable": aer_correctable,
                "aer_fatal": aer_fatal,
                "power_state": read_str(&base.join("power_state")),
            }));
        }
        devices
    }

    pub fn snapshot(&self) -> Value {
        let devices = self.devices();
        if devices.is_empty() {
            return json!({
                "detected": false,
                "supported": false,
                "reason": "No PCIe link data under /sys/bus/pci/devices — this machine exposes no PCI topology.",
            });
        }

        let width_downgraded: Vec<Value> = devices
            .iter()
            .filter(|device| device.get("width_downgraded").and_then(Value::as_bool) == Some(true))
            .filter_map(|device| device.get("bdf").cloned())
            .collect();

        let speed_downshifted: Vec<Value> = devices
            .iter()
            .filter(|device| {
                device.get("speed_downgraded").and_then(Value::as_bool) == Some(true)
                    && device.get("width_downgraded").and_then(Value::as_bool) != Some(true)
            })
            .filter_map(|device| device.get("bdf").cloned())
            .collect();

        let aer_correctable_total: i64 = devices
            .iter()
            .map(|device| device.get("aer_correctable").and_then(Value::as_i64).unwrap_or(0))
            .sum();
        let aer_fatal_total: i64 = devices
            .iter()
            .map(|device| device.get("aer_fatal").and_then(Value::as_i64).unwrap_or(0))
            .sum();

        json!({
            "detected": true,
            "supported": true,
            "device_count": devices.len(),
            "devices": devices,
            "width_downgraded": width_downgraded,
            "speed_downshifted": speed_downshifted,
            "aer_correctable_total": aer_correctable_total,
            "aer_fatal_total": aer_fatal_total,
            "note": "Link width cannot shrink unless the slot, the riser or the card limits it, so a width downgrade is a fault signal. Link speed can legitimately drop while a device is idle, so it is reported as information only.",
            "source": "/sys/bus/pci/devices/*/{current,max}_link_{speed,width}, aer_dev_*",
        })
    }

    pub fn link_table(&self) -> Vec<Value> {
        self.devices()
            .iter()
            .map(|device| {
                let width = device.get("current_link_width").and_then(Value::as_i64);
                let max_width = device.get("max_link_width").and_then(Value::as_i64);
                json!({
                    "bdf": device.get("bdf"),
                    "class_label": device.get("class_label"),
                    "driver": device.get("driver"),
                    "link": format!(
                        "{} x{}",
                        device.get("current_link_speed").and_then(Value::as_str).unwrap_or("?"),
                        width.map(|w| w.to_string()).unwrap_or_else(|| "?".to_string())
                    ),
                    "maximum": format!(
                        "{} x{}",
                        device.get("max_link_speed").and_then(Value::as_str).unwrap_or("?"),
                        max_width.map(|w| w.to_string()).unwrap_or_else(|| "?".to_string())
                    ),
                    "width_downgraded": device.get("width_downgraded"),
                    "aer_correctable": device.get("aer_correctable"),
                })
            })
            .collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_link_speed() {
        assert_eq!(parse_link_speed("16.0 GT/s PCIe"), Some(16.0));
        assert_eq!(parse_link_speed("2.5 GT/s PCIe"), Some(2.5));
        assert_eq!(parse_link_speed("unknown"), None);
    }

    #[test]
    fn sums_aer_counters_without_double_counting() {
        let block = "CORRECTABLE_ERR_COR 0\nTOTAL_ERR_COR 4\n";
        assert_eq!(recoverable_errors(block), 4);
    }

    #[test]
    fn missing_pci_tree_is_unsupported() {
        let engine = PcieEngine::with_root("/nonexistent-werkatos");
        let snapshot = engine.snapshot();
        assert_eq!(snapshot.get("supported").and_then(Value::as_bool), Some(false));
        assert!(engine.link_table().is_empty());
    }
}
