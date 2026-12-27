//! Power telemetry.
//!
//! Watts are a rate: an energy counter only becomes a watt figure once two
//! samples are separated in time, so the first read returns `null` rather than
//! a comforting zero. A platform without RAPL is reported as unsupported with
//! its reason — never estimated from CPU load.

use serde_json::{json, Value};
use std::collections::HashMap;
use std::fs;
use std::path::Path;
use std::sync::Mutex;
use std::time::{Duration, Instant};

const POWERCAP: &str = "/sys/class/powercap";
const POWER_SUPPLY: &str = "/sys/class/power_supply";
const CPU_ROOT: &str = "/sys/devices/system/cpu";
const PLATFORM_PROFILE: &str = "/sys/firmware/acpi/platform_profile";
const MICRO: f64 = 1_000_000.0;

fn read_str(path: &Path) -> Option<String> {
    fs::read_to_string(path).ok().map(|value| value.trim().to_string())
}

fn read_int(path: &Path) -> Option<i64> {
    read_str(path)?.parse::<i64>().ok()
}

fn read_energy(path: &Path) -> Option<u64> {
    read_str(path)?.parse::<u64>().ok()
}

struct Zone {
    path: String,
    zone: String,
    energy: u64,
    max_range: Option<u64>,
}

pub struct PowerEngine {
    powercap: String,
    power_supply: String,
    cpu_root: String,
    platform_profile: String,
    last: Mutex<HashMap<String, (u64, Instant)>>,
}

impl PowerEngine {
    pub fn new() -> Self {
        Self::with_root("")
    }

    pub fn with_root(root: &str) -> Self {
        Self {
            powercap: format!("{}{}", root, POWERCAP),
            power_supply: format!("{}{}", root, POWER_SUPPLY),
            cpu_root: format!("{}{}", root, CPU_ROOT),
            platform_profile: format!("{}{}", root, PLATFORM_PROFILE),
            last: Mutex::new(HashMap::new()),
        }
    }

    fn zones(&self) -> Vec<Zone> {
        let mut zones = Vec::new();
        let entries = match fs::read_dir(&self.powercap) {
            Ok(entries) => entries,
            Err(_) => return zones,
        };

        let mut names: Vec<String> = entries
            .flatten()
            .filter(|entry| entry.path().is_dir())
            .map(|entry| entry.file_name().to_string_lossy().to_string())
            .collect();
        names.sort();

        for name in names {
            let base = Path::new(&self.powercap).join(&name);
            let energy = match read_energy(&base.join("energy_uj")) {
                Some(value) => value,
                None => continue,
            };
            zones.push(Zone {
                zone: read_str(&base.join("name")).unwrap_or_else(|| name.clone()),
                path: name,
                energy,
                max_range: read_energy(&base.join("max_energy_range_uj")),
            });
        }
        zones
    }

    /// Watts from the delta against the previous sample.
    pub fn sample(&self) -> Value {
        let zones = self.zones();
        if zones.is_empty() {
            return json!({
                "detected": false,
                "supported": false,
                "zones": [],
                "total_watts": Value::Null,
                "measured_zones": 0,
                "reason": "No RAPL energy counters under /sys/class/powercap — the kernel or the platform does not expose package power on this machine.",
                "source": "/sys/class/powercap/*/energy_uj",
            });
        }

        let now = Instant::now();
        let mut guard = match self.last.lock() {
            Ok(guard) => guard,
            Err(poisoned) => poisoned.into_inner(),
        };

        let mut readings: Vec<Value> = Vec::new();
        let mut total = 0.0_f64;
        let mut measured = 0_u32;

        for zone in &zones {
            let mut watts: Option<f64> = None;
            if let Some((previous_energy, previous_time)) = guard.get(&zone.path) {
                let elapsed = now.duration_since(*previous_time).as_secs_f64();
                let mut delta = zone.energy as i128 - *previous_energy as i128;
                // 32-bit microjoule counters wrap on busy machines; the kernel
                // publishes the range so the wrap can be corrected exactly.
                if delta < 0 {
                    if let Some(max_range) = zone.max_range {
                        delta += max_range as i128;
                    }
                }
                if delta < 0 {
                    delta = 0;
                }
                if elapsed > 0.05 {
                    let value = ((delta as f64 / MICRO / elapsed) * 100.0).round() / 100.0;
                    total += value;
                    measured += 1;
                    watts = Some(value);
                }
            }
            guard.insert(zone.path.clone(), (zone.energy, now));
            readings.push(json!({
                "zone": zone.zone,
                "path": zone.path,
                "watts": watts,
                "energy_uj": zone.energy,
            }));
        }
        drop(guard);

        let total_value = if measured > 0 {
            json!((total * 100.0).round() / 100.0)
        } else {
            Value::Null
        };

        json!({
            "detected": true,
            "supported": true,
            "zones": readings,
            "total_watts": total_value,
            "measured_zones": measured,
            "reason": if measured > 0 { Value::Null } else { json!("First sample taken — watts need two samples in time.") },
            "source": "/sys/class/powercap/*/energy_uj",
        })
    }

    /// Baseline, wait, then report real watts.
    pub fn plateau(&self, samples: usize, interval_ms: u64) -> Value {
        let count = samples.clamp(2, 6);
        let mut readings: Vec<f64> = Vec::new();
        for index in 0..count {
            if index > 0 {
                std::thread::sleep(Duration::from_millis(interval_ms.clamp(100, 1000)));
            }
            if let Some(watts) = self.sample().get("total_watts").and_then(Value::as_f64) {
                readings.push(watts);
            }
        }

        if readings.is_empty() {
            return json!({
                "available": false,
                "reason": "No RAPL zone produced two samples — package power is not measurable here.",
                "samples": [],
            });
        }

        let low = readings.iter().cloned().fold(f64::INFINITY, f64::min);
        let high = readings.iter().cloned().fold(f64::NEG_INFINITY, f64::max);
        let average = readings.iter().sum::<f64>() / readings.len() as f64;

        json!({
            "available": true,
            "reason": Value::Null,
            "samples": readings,
            "min_watts": (low * 100.0).round() / 100.0,
            "max_watts": (high * 100.0).round() / 100.0,
            "average_watts": (average * 100.0).round() / 100.0,
            "spread_watts": ((high - low) * 100.0).round() / 100.0,
            "spread_percent": if low > 0.0 { json!((((high - low) / low) * 1000.0).round() / 10.0) } else { Value::Null },
        })
    }

    pub fn battery_power(&self) -> Value {
        let entries = match fs::read_dir(&self.power_supply) {
            Ok(entries) => entries,
            Err(_) => {
                return json!({"detected": false, "supported": false,
                              "reason": "No /sys/class/power_supply on this machine."})
            }
        };

        let mut names: Vec<String> = entries
            .flatten()
            .map(|entry| entry.file_name().to_string_lossy().to_string())
            .filter(|name| name.to_uppercase().starts_with("BAT"))
            .collect();
        names.sort();

        let name = match names.first() {
            Some(name) => name.clone(),
            None => {
                return json!({"detected": false, "supported": false,
                              "reason": "No battery node under /sys/class/power_supply."})
            }
        };

        let base = Path::new(&self.power_supply).join(&name);
        let power_now = read_int(&base.join("power_now"));
        let watts = match power_now {
            Some(value) => Some((value as f64 / MICRO * 100.0).round() / 100.0),
            None => {
                let current = read_int(&base.join("current_now"));
                let voltage = read_int(&base.join("voltage_now"));
                match (current, voltage) {
                    (Some(current), Some(voltage)) if voltage > 0 => {
                        Some(((current as f64 * voltage as f64) / 1e12 * 100.0).round() / 100.0)
                    }
                    _ => None,
                }
            }
        };

        json!({
            "detected": true,
            "supported": true,
            "battery": name,
            "power_w": watts,
            "status": read_str(&base.join("status")),
            "capacity_percent": read_int(&base.join("capacity")),
            "reason": if watts.is_some() { Value::Null } else { json!("This battery does not expose power_now or current_now.") },
            "source": format!("/sys/class/power_supply/{}", names.first().cloned().unwrap_or_default()),
        })
    }

    pub fn cpu_policy(&self) -> Value {
        let mut governors: Vec<String> = Vec::new();
        let mut epp: Vec<String> = Vec::new();
        let mut drivers: Vec<String> = Vec::new();

        let cpu_dir = Path::new(&self.cpu_root);
        if let Ok(entries) = fs::read_dir(cpu_dir) {
            for entry in entries.flatten() {
                let name = entry.file_name().to_string_lossy().to_string();
                if !name.starts_with("cpu") || name[3..].parse::<u32>().is_err() {
                    continue;
                }
                let policy = cpu_dir.join(&name).join("cpufreq");
                if let Some(governor) = read_str(&policy.join("scaling_governor")) {
                    if !governors.contains(&governor) {
                        governors.push(governor);
                    }
                }
                if let Some(preference) = read_str(&policy.join("energy_performance_preference")) {
                    if !epp.contains(&preference) {
                        epp.push(preference);
                    }
                }
            }
        }

        let driver_link = cpu_dir.join("cpu0").join("cpufreq").join("policy0").join("driver");
        if let Ok(target) = fs::read_link(&driver_link) {
            if let Some(name) = target.file_name() {
                drivers.push(name.to_string_lossy().to_string());
            }
        }

        let profile = read_str(Path::new(&self.platform_profile));
        if governors.is_empty() && profile.is_none() {
            return json!({
                "detected": false,
                "supported": false,
                "reason": "No cpufreq governor and no ACPI platform profile are exposed.",
            });
        }

        governors.sort();
        epp.sort();
        json!({
            "detected": true,
            "supported": true,
            "drivers": drivers,
            "governors": governors,
            "governor": governors.first().cloned(),
            "epp": epp.first().cloned(),
            "platform_profile": profile,
            "source": "/sys/devices/system/cpu/cpu*/cpufreq, /sys/firmware/acpi/platform_profile",
        })
    }

    pub fn snapshot(&self) -> Value {
        let rapl = self.sample();
        let battery = self.battery_power();
        let policy = self.cpu_policy();

        let rapl_supported = rapl.get("supported").and_then(Value::as_bool).unwrap_or(false);
        let battery_supported = battery.get("supported").and_then(Value::as_bool).unwrap_or(false);
        let policy_supported = policy.get("supported").and_then(Value::as_bool).unwrap_or(false);
        let supported = rapl_supported || battery_supported || policy_supported;

        let package_watts = rapl.get("total_watts").cloned().unwrap_or(Value::Null);
        let reason = if supported {
            Value::Null
        } else {
            json!("No power telemetry available: no RAPL counters, no battery node and no cpufreq policy.")
        };

        json!({
            "detected": supported,
            "supported": supported,
            "rapl": rapl,
            "battery": battery,
            "cpu_policy": policy,
            "package_watts": package_watts,
            "reason": reason,
            "source": "/sys/class/powercap, /sys/class/power_supply, /sys/devices/system/cpu/cpu*/cpufreq",
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;

    fn write(path: &Path, value: &str) {
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        let mut file = fs::File::create(path).unwrap();
        file.write_all(value.as_bytes()).unwrap();
    }

    #[test]
    fn missing_powercap_is_unsupported() {
        let engine = PowerEngine::with_root("/nonexistent-werkatos");
        let snapshot = engine.snapshot();
        assert_eq!(snapshot.get("supported").and_then(Value::as_bool), Some(false));
        assert!(snapshot.get("reason").and_then(Value::as_str).unwrap().len() > 10);
    }

    #[test]
    fn first_sample_has_no_watts() {
        let root = std::env::temp_dir().join(format!("werkatos-power-{}", std::process::id()));
        let zone = root.join("sys/class/powercap/intel-rapl:0");
        write(&zone.join("name"), "package-0");
        write(&zone.join("energy_uj"), "1000");

        let engine = PowerEngine::with_root(root.to_str().unwrap());
        let first = engine.sample();
        assert!(first.get("total_watts").map(Value::is_null).unwrap_or(false));
        assert!(first.get("reason").and_then(Value::as_str).unwrap().contains("two samples"));

        let _ = fs::remove_dir_all(&root);
    }
}
