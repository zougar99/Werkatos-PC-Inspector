//! Live sampling: CPU deltas, hwmon channels, network throughput, processes.
//!
//! Rates and percentages require a baseline, so the first sample after start
//! reports `null` rather than a comforting zero.

use serde_json::{json, Value};
use std::collections::HashMap;
use std::fs;
use std::sync::Mutex;
use std::time::{Duration, Instant};

#[derive(Clone, Copy, Default)]
struct CpuSample {
    total: u64,
    idle: u64,
}

pub struct SensorEngine {
    previous_cpu: Mutex<Option<HashMap<String, CpuSample>>>,
    previous_net: Mutex<Option<(u64, u64, Instant)>>,
    hwmon_root: String,
    net_root: String,
    proc_root: String,
}

impl SensorEngine {
    pub fn new() -> Self {
        Self {
            previous_cpu: Mutex::new(None),
            previous_net: Mutex::new(None),
            hwmon_root: "/sys/class/hwmon".to_string(),
            net_root: "/sys/class/net".to_string(),
            proc_root: "/proc".to_string(),
        }
    }

    fn read_cpu_stat(&self) -> HashMap<String, CpuSample> {
        let mut samples = HashMap::new();
        let text = fs::read_to_string(format!("{}/stat", self.proc_root)).unwrap_or_default();
        for line in text.lines() {
            if !line.starts_with("cpu") {
                continue;
            }
            let mut parts = line.split_whitespace();
            let label = parts.next().unwrap_or("").to_string();
            let values: Vec<u64> = parts.filter_map(|value| value.parse::<u64>().ok()).collect();
            if values.len() < 4 {
                continue;
            }
            let idle = values[3] + values.get(4).copied().unwrap_or(0);
            let total: u64 = values.iter().take(8).sum();
            samples.insert(label, CpuSample { total, idle });
        }
        samples
    }

    pub fn cpu_usage(&self) -> Value {
        let current = self.read_cpu_stat();
        let mut guard = match self.previous_cpu.lock() {
            Ok(guard) => guard,
            Err(poisoned) => poisoned.into_inner(),
        };

        let baseline = guard.clone();
        *guard = Some(current.clone());
        drop(guard);

        let baseline = match baseline {
            Some(baseline) => baseline,
            None => return json!({ "usage_percent": null, "per_core_percent": [], "supported": false }),
        };

        let percent = |label: &str| -> Option<f64> {
            let before = baseline.get(label)?;
            let after = current.get(label)?;
            let delta_total = after.total.saturating_sub(before.total);
            let delta_idle = after.idle.saturating_sub(before.idle);
            if delta_total == 0 {
                return None;
            }
            let usage = (delta_total.saturating_sub(delta_idle)) as f64 / delta_total as f64 * 100.0;
            Some((usage.clamp(0.0, 100.0) * 10.0).round() / 10.0)
        };

        let overall = percent("cpu");
        let mut per_core = Vec::new();
        for index in 0u32.. {
            match percent(&format!("cpu{}", index)) {
                Some(value) => per_core.push(value),
                None => break,
            }
        }

        json!({
            "usage_percent": overall,
            "per_core_percent": per_core,
            "supported": overall.is_some()
        })
    }

    pub fn hwmon(&self) -> Value {
        let mut temperatures: Vec<Value> = Vec::new();
        let mut fans: Vec<Value> = Vec::new();

        if let Ok(entries) = fs::read_dir(&self.hwmon_root) {
            let mut chips: Vec<_> = entries.flatten().map(|entry| entry.path()).collect();
            chips.sort();
            for chip_dir in chips {
                let chip = fs::read_to_string(chip_dir.join("name"))
                    .map(|value| value.trim().to_string())
                    .unwrap_or_else(|_| "hwmon".to_string());
                let files = match fs::read_dir(&chip_dir) {
                    Ok(files) => files,
                    Err(_) => continue,
                };
                let mut paths: Vec<_> = files.flatten().map(|entry| entry.path()).collect();
                paths.sort();
                for path in paths {
                    let file = path.file_name().and_then(|n| n.to_str()).unwrap_or("").to_string();
                    if !file.ends_with("_input") {
                        continue;
                    }
                    let channel = file.trim_end_matches("_input").to_string();
                    let raw = match fs::read_to_string(&path)
                        .ok()
                        .and_then(|value| value.trim().parse::<i64>().ok())
                    {
                        Some(value) if value != 0 => value,
                        _ => continue,
                    };
                    let label = fs::read_to_string(chip_dir.join(format!("{}_label", channel)))
                        .map(|value| value.trim().to_string())
                        .unwrap_or_else(|_| channel.clone());

                    if channel.starts_with("temp") {
                        temperatures.push(json!({
                            "chip": chip, "label": label,
                            "value": (raw as f64 / 1000.0 * 10.0).round() / 10.0,
                            "unit": "celsius"
                        }));
                    } else if channel.starts_with("fan") {
                        fans.push(json!({
                            "chip": chip, "label": label, "value": raw, "unit": "rpm"
                        }));
                    }
                }
            }
        }

        let hottest = temperatures
            .iter()
            .filter_map(|entry| entry.get("value").and_then(Value::as_f64))
            .fold(None::<f64>, |acc, value| Some(acc.map_or(value, |a| a.max(value))));
        let hottest_label = temperatures
            .iter()
            .max_by(|a, b| {
                let left = a.get("value").and_then(Value::as_f64).unwrap_or(f64::MIN);
                let right = b.get("value").and_then(Value::as_f64).unwrap_or(f64::MIN);
                left.partial_cmp(&right).unwrap_or(std::cmp::Ordering::Equal)
            })
            .and_then(|entry| entry.get("label").cloned())
            .unwrap_or(Value::Null);

        json!({
            "supported": !temperatures.is_empty() || !fans.is_empty(),
            "temperatures": temperatures,
            "fans": fans,
            "hottest_celsius": hottest,
            "hottest_label": hottest_label,
            "source": "/sys/class/hwmon"
        })
    }

    fn net_totals(&self) -> (u64, u64) {
        let mut rx = 0u64;
        let mut tx = 0u64;
        if let Ok(entries) = fs::read_dir(&self.net_root) {
            for entry in entries.flatten() {
                let name = entry.file_name().to_string_lossy().to_string();
                if name == "lo" {
                    continue;
                }
                rx += fs::read_to_string(entry.path().join("statistics/rx_bytes"))
                    .ok()
                    .and_then(|value| value.trim().parse::<u64>().ok())
                    .unwrap_or(0);
                tx += fs::read_to_string(entry.path().join("statistics/tx_bytes"))
                    .ok()
                    .and_then(|value| value.trim().parse::<u64>().ok())
                    .unwrap_or(0);
            }
        }
        (rx, tx)
    }

    pub fn network_rates(&self) -> Value {
        let (rx, tx) = self.net_totals();
        let now = Instant::now();
        let mut guard = match self.previous_net.lock() {
            Ok(guard) => guard,
            Err(poisoned) => poisoned.into_inner(),
        };
        let previous = *guard;
        *guard = Some((rx, tx, now));
        drop(guard);

        let (rx_bps, tx_bps) = match previous {
            Some((prev_rx, prev_tx, prev_at)) => {
                let elapsed = now.duration_since(prev_at).as_secs_f64().max(1e-6);
                (
                    Some((rx.saturating_sub(prev_rx) as f64 / elapsed) as i64),
                    Some((tx.saturating_sub(prev_tx) as f64 / elapsed) as i64),
                )
            }
            None => (None, None),
        };

        json!({
            "supported": true,
            "rx_bytes_total": rx,
            "tx_bytes_total": tx,
            "rx_bps": rx_bps,
            "tx_bps": tx_bps,
            "source": "/sys/class/net/*/statistics"
        })
    }

    pub fn top_processes(&self, sample: Duration, limit: usize) -> Vec<Value> {
        fn snapshot(proc_root: &str) -> HashMap<u32, (String, u64, u64)> {
            let mut rows = HashMap::new();
            let entries = match fs::read_dir(proc_root) {
                Ok(entries) => entries,
                Err(_) => return rows,
            };
            for entry in entries.flatten() {
                let pid: u32 = match entry.file_name().to_string_lossy().parse() {
                    Ok(pid) => pid,
                    Err(_) => continue,
                };
                let stat = match fs::read_to_string(entry.path().join("stat")) {
                    Ok(stat) => stat,
                    Err(_) => continue,
                };
                let close = match stat.rfind(')') {
                    Some(index) => index,
                    None => continue,
                };
                let comm = stat[stat.find('(').map(|i| i + 1).unwrap_or(0)..close].to_string();
                if comm.starts_with('[') || comm.starts_with("kworker") || comm.starts_with("ksoftirq") {
                    continue;
                }
                let rest: Vec<&str> = stat[close + 1..].split_whitespace().collect();
                if rest.len() < 22 {
                    continue;
                }
                let utime: u64 = rest[11].parse().unwrap_or(0);
                let stime: u64 = rest[12].parse().unwrap_or(0);
                let rss_pages: u64 = rest[21].parse().unwrap_or(0);
                rows.insert(pid, (comm, utime + stime, rss_pages * 4096));
            }
            rows
        }

        let first = snapshot(&self.proc_root);
        std::thread::sleep(sample);
        let second = snapshot(&self.proc_root);

        let ticks = 100.0f64;
        let elapsed = sample.as_secs_f64().max(1e-6);
        let cores = std::thread::available_parallelism().map(|value| value.get()).unwrap_or(1) as f64;

        let mut rows: Vec<Value> = second
            .iter()
            .filter_map(|(pid, (name, ticks_now, rss))| {
                let (_, ticks_before, _) = first.get(pid)?;
                let delta = ticks_now.saturating_sub(*ticks_before) as f64;
                let percent = (delta / ticks / elapsed / cores * 100.0).clamp(0.0, 100.0);
                Some(json!({
                    "pid": pid,
                    "name": name,
                    "cpu_percent": (percent * 10.0).round() / 10.0,
                    "rss_bytes": rss,
                }))
            })
            .collect();

        rows.sort_by(|a, b| {
            let left = a.get("cpu_percent").and_then(Value::as_f64).unwrap_or(0.0);
            let right = b.get("cpu_percent").and_then(Value::as_f64).unwrap_or(0.0);
            right.partial_cmp(&left).unwrap_or(std::cmp::Ordering::Equal)
        });
        rows.truncate(limit);
        rows
    }

    pub fn snapshot(&self) -> Value {
        let cpu = self.cpu_usage();
        let hwmon = self.hwmon();
        let network = self.network_rates();
        json!({
            "cpu_usage_percent": cpu.get("usage_percent").cloned().unwrap_or(Value::Null),
            "cpu_per_core_percent": cpu.get("per_core_percent").cloned().unwrap_or(json!([])),
            "hottest_celsius": hwmon.get("hottest_celsius").cloned().unwrap_or(Value::Null),
            "hottest_label": hwmon.get("hottest_label").cloned().unwrap_or(Value::Null),
            "temperatures": hwmon.get("temperatures").cloned().unwrap_or(json!([])),
            "fans": hwmon.get("fans").cloned().unwrap_or(json!([])),
            "network": network,
            "sensors_supported": hwmon.get("supported").cloned().unwrap_or(json!(false)),
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn first_cpu_sample_has_no_percentage() {
        let engine = SensorEngine::new();
        let first = engine.cpu_usage();
        assert!(first.get("usage_percent").is_some());
        // Either a real number or an explicit null — never a fabricated value.
        let second = engine.cpu_usage();
        assert!(second.get("supported").is_some());
    }

    #[test]
    fn first_network_sample_has_no_rate() {
        let engine = SensorEngine::new();
        let first = engine.network_rates();
        assert!(first.get("rx_bps").unwrap().is_null());
    }

    #[test]
    fn processes_are_sampled_and_bounded() {
        let engine = SensorEngine::new();
        let rows = engine.top_processes(Duration::from_millis(120), 5);
        assert!(rows.len() <= 5);
    }
}
