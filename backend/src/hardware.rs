//! Hardware detection from /proc and /sys.
//!
//! Same rules as the reference implementation: no external tools are required,
//! every component records where its data came from, and anything this machine
//! does not expose is reported as `supported: false` with a reason. Never invent
//! a value to make the dashboard look complete.

use serde_json::{json, Value};
use std::fs;
use std::path::{Path, PathBuf};

pub struct HardwareDetector {
    proc_root: PathBuf,
    sys_root: PathBuf,
}

fn read(path: &Path) -> Option<String> {
    fs::read_to_string(path).ok()
}

fn read_trim(path: &Path) -> Option<String> {
    read(path).map(|value| value.trim().to_string()).filter(|value| !value.is_empty())
}

fn read_int(path: &Path) -> Option<i64> {
    read_trim(path)?.parse::<i64>().ok()
}

fn unsupported(reason: &str) -> Value {
    json!({ "detected": false, "supported": false, "reason": reason })
}

fn human_bytes(bytes: Option<i64>) -> Option<String> {
    let mut value = bytes? as f64;
    let units = ["B", "KiB", "MiB", "GiB", "TiB", "PiB"];
    let mut index = 0;
    while value >= 1024.0 && index < units.len() - 1 {
        value /= 1024.0;
        index += 1;
    }
    if index == 0 {
        Some(format!("{} B", value as i64))
    } else {
        Some(format!("{:.1} {}", value, units[index]))
    }
}

impl HardwareDetector {
    pub fn new() -> Self {
        Self { proc_root: PathBuf::from("/proc"), sys_root: PathBuf::from("/sys") }
    }

    #[cfg(test)]
    pub fn with_roots(proc_root: &str, sys_root: &str) -> Self {
        Self { proc_root: PathBuf::from(proc_root), sys_root: PathBuf::from(sys_root) }
    }

    fn proc(&self, rel: &str) -> PathBuf {
        self.proc_root.join(rel)
    }

    fn sys(&self, rel: &str) -> PathBuf {
        self.sys_root.join(rel)
    }

    fn glob_dirs(&self, rel: &str, prefix: &str) -> Vec<PathBuf> {
        let mut entries: Vec<PathBuf> = fs::read_dir(self.sys(rel))
            .map(|dir| dir.flatten().map(|entry| entry.path()).collect())
            .unwrap_or_else(|_| Vec::new());
        entries.retain(|path| {
            path.file_name()
                .and_then(|name| name.to_str())
                .map(|name| name.starts_with(prefix))
                .unwrap_or(false)
        });
        entries.sort();
        entries
    }

    // ---------------------------------------------------------------- system
    pub fn system(&self) -> Value {
        let uptime = read_trim(&self.proc("uptime"))
            .and_then(|text| text.split_whitespace().next().and_then(|v| v.parse::<f64>().ok()))
            .map(|seconds| seconds as i64);
        let loadavg = read(&self.proc("loadavg")).unwrap_or_default();
        let loads: Vec<Option<f64>> = loadavg
            .split_whitespace()
            .take(3)
            .map(|value| value.parse::<f64>().ok())
            .collect();
        let hostname = read_trim(&self.sys("kernel/hostname"))
            .or_else(|| read_trim(Path::new("/etc/hostname")))
            .unwrap_or_else(|| "unknown".to_string());
        let os_name = read(Path::new("/etc/os-release"))
            .and_then(|text| {
                text.lines()
                    .find(|line| line.starts_with("PRETTY_NAME="))
                    .map(|line| line.trim_start_matches("PRETTY_NAME=").trim_matches('"').to_string())
            })
            .unwrap_or_else(|| "Linux".to_string());
        let kernel = read_trim(&self.proc("sys/kernel/osrelease")).unwrap_or_else(|| "unknown".to_string());
        let boot_mode = if self.sys("firmware/efi").exists() { "UEFI" } else { "BIOS/CSM" };

        json!({
            "hostname": hostname,
            "os_name": os_name,
            "kernel": kernel,
            "architecture": std::env::consts::ARCH,
            "uptime_seconds": uptime,
            "load": {
                "load_1": loads.first().cloned().flatten(),
                "load_5": loads.get(1).cloned().flatten(),
                "load_15": loads.get(2).cloned().flatten(),
            },
            "boot_mode": boot_mode,
            "source": "/proc/uptime, /proc/loadavg, /proc/sys/kernel/osrelease, /sys/firmware/efi"
        })
    }

    // ------------------------------------------------------------------- cpu
    pub fn cpu(&self) -> Value {
        let text = match read(&self.proc("cpuinfo")) {
            Some(text) => text,
            None => return unsupported("/proc/cpuinfo not readable"),
        };

        let mut model: Option<String> = None;
        let mut vendor: Option<String> = None;
        let mut logical: i64 = 0;
        let mut physical_keys: Vec<(String, String)> = Vec::new();
        let mut current: (Option<String>, Option<String>) = (None, None);

        for line in text.lines() {
            if line.trim().is_empty() {
                if let (Some(phys), Some(core)) = (current.0.clone(), current.1.clone()) {
                    let key = (phys, core);
                    if !physical_keys.contains(&key) {
                        physical_keys.push(key);
                    }
                }
                current = (None, None);
                continue;
            }
            let mut parts = line.splitn(2, ':');
            let key = parts.next().unwrap_or("").trim().to_lowercase();
            let value = parts.next().unwrap_or("").trim().to_string();
            match key.as_str() {
                "processor" => logical += 1,
                "model name" | "cpu model" | "hardware" => {
                    if model.is_none() && !value.is_empty() {
                        model = Some(value);
                    }
                }
                "vendor_id" | "cpu implementer" => {
                    if vendor.is_none() {
                        vendor = Some(value);
                    }
                }
                "physical id" => current.0 = Some(value),
                "core id" => current.1 = Some(value),
                _ => {}
            }
        }
        if let (Some(phys), Some(core)) = (current.0, current.1) {
            let key = (phys, core);
            if !physical_keys.contains(&key) {
                physical_keys.push(key);
            }
        }

        if model.is_none() && logical == 0 {
            return unsupported("/proc/cpuinfo contained no CPU records");
        }

        let mut per_core_mhz: Vec<i64> = Vec::new();
        for dir in self.glob_dirs("devices/system/cpu", "cpu") {
            if let Some(khz) = read_int(&dir.join("cpufreq/scaling_cur_freq")) {
                per_core_mhz.push(khz / 1000);
            }
        }
        let average = if per_core_mhz.is_empty() {
            None
        } else {
            Some(per_core_mhz.iter().sum::<i64>() / per_core_mhz.len() as i64)
        };

        json!({
            "detected": true,
            "supported": true,
            "model": model,
            "vendor": vendor,
            "logical_cores": logical,
            "physical_cores": if physical_keys.is_empty() { Value::Null } else { json!(physical_keys.len()) },
            "current_mhz": average,
            "per_core_mhz": per_core_mhz,
            "source": "/proc/cpuinfo, /sys/devices/system/cpu"
        })
    }

    // ---------------------------------------------------------------- memory
    pub fn memory(&self) -> Value {
        let text = match read(&self.proc("meminfo")) {
            Some(text) => text,
            None => return unsupported("/proc/meminfo not readable"),
        };
        let mut fields: std::collections::HashMap<String, i64> = std::collections::HashMap::new();
        for line in text.lines() {
            let mut parts = line.splitn(2, ':');
            let key = parts.next().unwrap_or("").trim().to_string();
            let value = parts
                .next()
                .unwrap_or("")
                .split_whitespace()
                .next()
                .and_then(|raw| raw.parse::<i64>().ok());
            if let Some(value) = value {
                fields.insert(key, value * 1024);
            }
        }
        let total = fields.get("MemTotal").copied();
        if total.is_none() {
            return unsupported("/proc/meminfo had no MemTotal");
        }
        let available = fields.get("MemAvailable").copied();
        let used = match (total, available) {
            (Some(total), Some(available)) => Some((total - available).max(0)),
            _ => None,
        };
        let usage = match (total, used) {
            (Some(total), Some(used)) if total > 0 => {
                Some(((used as f64 / total as f64) * 1000.0).round() / 10.0)
            }
            _ => None,
        };
        let swap_total = fields.get("SwapTotal").copied();
        let swap_free = fields.get("SwapFree").copied();

        json!({
            "detected": true,
            "supported": true,
            "total_bytes": total,
            "used_bytes": used,
            "available_bytes": available,
            "usage_percent": usage,
            "swap_total_bytes": swap_total,
            "swap_used_bytes": swap_total.zip(swap_free).map(|(t, f)| (t - f).max(0)),
            "total_human": human_bytes(total),
            "source": "/proc/meminfo"
        })
    }

    // --------------------------------------------------------------- storage
    pub fn storage(&self) -> Value {
        let mounts = parse_mounts(&read(&self.proc("mounts")).unwrap_or_default());
        let mut devices: Vec<Value> = Vec::new();

        for dir in self.glob_dirs("block", "") {
            let name = match dir.file_name().and_then(|n| n.to_str()) {
                Some(name) => name.to_string(),
                None => continue,
            };
            if name.starts_with("loop") || name.starts_with("ram") || name.starts_with("zram") {
                continue;
            }
            let sectors = read_int(&dir.join("size"));
            let rotational = read_int(&dir.join("queue/rotational"));
            let removable = read_int(&dir.join("removable"));
            let kind = classify_block(&name, rotational, removable);
            let size_bytes = sectors.map(|value| value * 512);

            let mut partitions: Vec<Value> = Vec::new();
            if let Ok(entries) = fs::read_dir(&dir) {
                for entry in entries.flatten() {
                    let part_name = entry.file_name().to_string_lossy().to_string();
                    if part_name == name || !part_name.starts_with(&name) {
                        continue;
                    }
                    let part_sectors = read_int(&entry.path().join("size"));
                    partitions.push(json!({
                        "name": part_name,
                        "size_bytes": part_sectors.map(|v| v * 512),
                        "size_human": human_bytes(part_sectors.map(|v| v * 512)),
                    }));
                }
            }

            devices.push(json!({
                "name": name,
                "path": format!("/dev/{}", name),
                "type": kind,
                "size_bytes": size_bytes,
                "size_human": human_bytes(size_bytes),
                "model": read_trim(&dir.join("device/model")),
                "removable": removable.map(|value| value == 1),
                "mounts": mounts.get(&name).cloned().unwrap_or_default(),
                "partitions": partitions,
                "smart_supported": matches!(kind, "SSD" | "HDD" | "NVMe"),
            }));
        }

        if devices.is_empty() {
            return unsupported("/sys/block exposed no block devices");
        }
        let total: i64 = devices
            .iter()
            .filter_map(|device| device.get("size_bytes").and_then(Value::as_i64))
            .sum();

        json!({
            "detected": true,
            "supported": true,
            "device_count": devices.len(),
            "total_bytes": total,
            "total_human": human_bytes(Some(total)),
            "devices": devices,
            "source": "/sys/block, /proc/mounts"
        })
    }

    // --------------------------------------------------------------- battery
    pub fn battery(&self) -> Value {
        let mut batteries: Vec<Value> = Vec::new();
        for dir in self.glob_dirs("class/power_supply", "") {
            let kind = read_trim(&dir.join("type")).unwrap_or_default().to_lowercase();
            if kind != "battery" {
                continue;
            }
            let full = read_int(&dir.join("energy_full")).or_else(|| read_int(&dir.join("charge_full")));
            let design =
                read_int(&dir.join("energy_full_design")).or_else(|| read_int(&dir.join("charge_full_design")));
            let (health, wear) = match (full, design) {
                (Some(full), Some(design)) if design > 0 => {
                    let health = ((full as f64 / design as f64) * 1000.0).round() / 10.0;
                    (Some(health), Some(((1000.0 - health * 10.0) / 10.0 * 10.0).round() / 10.0))
                }
                _ => (None, None),
            };
            batteries.push(json!({
                "name": dir.file_name().and_then(|n| n.to_str()).unwrap_or("BAT"),
                "status": read_trim(&dir.join("status")),
                "capacity_percent": read_int(&dir.join("capacity")),
                "health_percent": health,
                "wear_percent": wear,
                "cycle_count": read_int(&dir.join("cycle_count")),
            }));
        }

        if batteries.is_empty() {
            return unsupported("No battery found in /sys/class/power_supply (normal on desktops)");
        }
        let primary = &batteries[0];
        json!({
            "detected": true,
            "supported": true,
            "available": true,
            "battery_count": batteries.len(),
            "batteries": batteries,
            "capacity_percent": primary.get("capacity_percent").cloned().unwrap_or(Value::Null),
            "status": primary.get("status").cloned().unwrap_or(Value::Null),
            "wear_percent": primary.get("wear_percent").cloned().unwrap_or(Value::Null),
            "cycle_count": primary.get("cycle_count").cloned().unwrap_or(Value::Null),
            "source": "/sys/class/power_supply"
        })
    }

    // ---------------------------------------------------- motherboard / firmware
    pub fn motherboard(&self) -> Value {
        let fields = [
            ("sys_vendor", "system_vendor"),
            ("product_name", "product_name"),
            ("board_vendor", "board_vendor"),
            ("board_name", "board_name"),
            ("bios_vendor", "bios_vendor"),
            ("bios_version", "bios_version"),
            ("bios_date", "bios_date"),
        ];
        let placeholders = [
            "to be filled by o.e.m.",
            "system manufacturer",
            "system product name",
            "default string",
            "not specified",
            "unknown",
            "none",
        ];
        let mut out = serde_json::Map::new();
        for (source, target) in fields {
            if let Some(value) = read_trim(&self.sys(&format!("class/dmi/id/{}", source))) {
                if !placeholders.contains(&value.to_lowercase().as_str()) {
                    out.insert(target.to_string(), json!(value));
                }
            }
        }
        if out.is_empty() {
            return unsupported(
                "DMI/SMBIOS strings unreadable (needs root or firmware hides them) — dmidecode adapter is Phase 4",
            );
        }
        out.insert("detected".into(), json!(true));
        out.insert("supported".into(), json!(true));
        out.insert("source".into(), json!("/sys/class/dmi/id"));
        Value::Object(out)
    }

    pub fn firmware(&self) -> Value {
        let boot_mode = if self.sys("firmware/efi").exists() { "UEFI" } else { "BIOS/CSM" };
        json!({
            "detected": true,
            "supported": true,
            "boot_mode": boot_mode,
            "efi_vars_present": self.sys("firmware/efi/efivars").exists(),
            "source": "/sys/firmware/efi, /sys/class/dmi/id"
        })
    }

    // --------------------------------------------------------------- cooling
    pub fn cooling(&self) -> Value {
        let mut temperatures: Vec<Value> = Vec::new();
        let mut fans: Vec<Value> = Vec::new();

        for chip_dir in self.glob_dirs("class/hwmon", "hwmon") {
            let chip = read_trim(&chip_dir.join("name")).unwrap_or_else(|| "hwmon".to_string());
            if let Ok(entries) = fs::read_dir(&chip_dir) {
                for entry in entries.flatten() {
                    let path = entry.path();
                    let file = entry.file_name().to_string_lossy().to_string();
                    if !file.ends_with("_input") {
                        continue;
                    }
                    let channel = file.trim_end_matches("_input").to_string();
                    let value = match read_int(&path) {
                        Some(value) if value != 0 => value,
                        _ => continue,
                    };
                    let label = read_trim(&chip_dir.join(format!("{}_label", channel)))
                        .unwrap_or_else(|| channel.clone());

                    if channel.starts_with("temp") {
                        temperatures.push(json!({
                            "chip": chip, "label": label,
                            "celsius": (value as f64 / 1000.0 * 10.0).round() / 10.0
                        }));
                    } else if channel.starts_with("fan") {
                        fans.push(json!({ "chip": chip, "label": label, "rpm": value }));
                    }
                }
            }
        }

        if temperatures.is_empty() && fans.is_empty() {
            return unsupported(
                "No hwmon sensors exposed (common in virtual machines, or the platform driver is not loaded)",
            );
        }

        let hottest = temperatures
            .iter()
            .filter_map(|entry| entry.get("celsius").and_then(Value::as_f64))
            .fold(None::<f64>, |acc, value| Some(acc.map_or(value, |a| a.max(value))));
        let hottest_label = temperatures
            .iter()
            .max_by(|a, b| {
                let left = a.get("celsius").and_then(Value::as_f64).unwrap_or(f64::MIN);
                let right = b.get("celsius").and_then(Value::as_f64).unwrap_or(f64::MIN);
                left.partial_cmp(&right).unwrap_or(std::cmp::Ordering::Equal)
            })
            .and_then(|entry| entry.get("label").cloned())
            .unwrap_or(Value::Null);

        json!({
            "detected": true,
            "supported": true,
            "temperature_count": temperatures.len(),
            "fan_count": fans.len(),
            "hottest_celsius": hottest,
            "hottest_label": hottest_label,
            "temperatures": temperatures,
            "fans": fans,
            "source": "/sys/class/hwmon"
        })
    }

    // ------------------------------------------------------------- pci and gpu
    pub fn pci(&self) -> Value {
        let mut devices: Vec<Value> = Vec::new();
        for dir in self.glob_dirs("bus/pci/devices", "") {
            let class = read_trim(&dir.join("class"));
            let driver = fs::read_link(dir.join("driver"))
                .ok()
                .and_then(|path| path.file_name().map(|name| name.to_string_lossy().to_string()));
            devices.push(json!({
                "slot": dir.file_name().and_then(|n| n.to_str()),
                "vendor_id": read_trim(&dir.join("vendor")),
                "device_id": read_trim(&dir.join("device")),
                "class": class,
                "class_name": classify_pci_class(class.as_deref()),
                "driver": driver,
            }));
        }
        if devices.is_empty() {
            return unsupported("/sys/bus/pci exposed no devices (container or virtual machine)");
        }
        json!({
            "detected": true,
            "supported": true,
            "device_count": devices.len(),
            "devices": devices,
            "source": "/sys/bus/pci/devices"
        })
    }

    pub fn gpu(&self) -> Value {
        let pci = self.pci();
        if pci.get("supported").and_then(Value::as_bool) != Some(true) {
            return unsupported("PCI bus not enumerated, cannot identify a GPU");
        }
        let controllers: Vec<&Value> = pci
            .get("devices")
            .and_then(Value::as_array)
            .map(|devices| {
                devices
                    .iter()
                    .filter(|device| {
                        device
                            .get("class")
                            .and_then(Value::as_str)
                            .map(|class| class.starts_with("0x03"))
                            .unwrap_or(false)
                    })
                    .collect()
            })
            .unwrap_or_default();

        let mut connectors: Vec<Value> = Vec::new();
        for dir in self.glob_dirs("class/drm", "card") {
            let name = dir.file_name().and_then(|n| n.to_str()).unwrap_or("").to_string();
            if !name.contains('-') {
                continue; // card0 itself, not a connector
            }
            let status = read_trim(&dir.join("status")).unwrap_or_else(|| "unknown".to_string());
            connectors.push(json!({
                "name": name,
                "status": status,
                "connected": status == "connected",
            }));
        }

        if controllers.is_empty() && connectors.is_empty() {
            return unsupported("No PCI display controller and no DRM connector exposed");
        }
        let primary = controllers.first();
        json!({
            "detected": !controllers.is_empty(),
            "supported": !controllers.is_empty(),
            "controller_count": controllers.len(),
            "vendor_id": primary.and_then(|d| d.get("vendor_id")).cloned().unwrap_or(Value::Null),
            "driver": primary.and_then(|d| d.get("driver")).cloned().unwrap_or(Value::Null),
            "pci_slot": primary.and_then(|d| d.get("slot")).cloned().unwrap_or(Value::Null),
            "connectors": connectors,
            "display_connected": connectors.iter().any(|c| c.get("connected").and_then(Value::as_bool) == Some(true)),
            "source": "/sys/bus/pci/devices, /sys/class/drm"
        })
    }

    pub fn display(&self) -> Value {
        let mut connectors: Vec<Value> = Vec::new();
        for dir in self.glob_dirs("class/drm", "card") {
            let name = dir.file_name().and_then(|n| n.to_str()).unwrap_or("").to_string();
            if !name.contains('-') {
                continue;
            }
            let status = read_trim(&dir.join("status")).unwrap_or_else(|| "unknown".to_string());
            let modes: Vec<String> = read(&dir.join("modes"))
                .unwrap_or_default()
                .lines()
                .map(|line| line.trim().to_string())
                .filter(|line| !line.is_empty())
                .collect();
            connectors.push(json!({
                "name": name,
                "status": status,
                "connected": status == "connected",
                "modes": modes,
            }));
        }
        if connectors.is_empty() {
            return unsupported("No DRM connectors in /sys/class/drm");
        }
        let connected = connectors
            .iter()
            .filter(|c| c.get("connected").and_then(Value::as_bool) == Some(true))
            .count();
        json!({
            "detected": true,
            "supported": true,
            "connector_count": connectors.len(),
            "connected_count": connected,
            "connectors": connectors,
            "source": "/sys/class/drm"
        })
    }

    // ---------------------------------------------------------- input / audio
    pub fn input(&self) -> Value {
        let text = match read(&self.proc("bus/input/devices")) {
            Some(text) => text,
            None => return unsupported("/proc/bus/input/devices not readable"),
        };
        let mut devices: Vec<Value> = Vec::new();
        let mut name: Option<String> = None;
        let mut handlers: Vec<String> = Vec::new();

        let mut flush = |name: &Option<String>, handlers: &Vec<String>, devices: &mut Vec<Value>| {
            if let Some(label) = name.clone() {
                let lowered = label.to_lowercase();
                let kind = if handlers.iter().any(|h| h == "kbd") || lowered.contains("keyboard") {
                    "keyboard"
                } else if handlers.iter().any(|h| h.starts_with("mouse"))
                    || lowered.contains("mouse")
                    || lowered.contains("touchpad")
                {
                    "pointer"
                } else {
                    "unknown"
                };
                devices.push(json!({ "name": label, "handlers": handlers, "kind": kind }));
            }
        };

        for line in text.lines() {
            if line.trim().is_empty() {
                flush(&name, &handlers, &mut devices);
                name = None;
                handlers.clear();
                continue;
            }
            if let Some(rest) = line.strip_prefix("N: Name=") {
                name = Some(rest.trim().trim_matches('"').to_string());
            } else if let Some(rest) = line.strip_prefix("H: Handlers=") {
                handlers = rest.split_whitespace().map(|value| value.to_string()).collect();
            }
        }
        flush(&name, &handlers, &mut devices);

        if devices.is_empty() {
            return unsupported("/proc/bus/input/devices listed no devices");
        }
        let keyboards = devices.iter().filter(|d| d.get("kind").and_then(Value::as_str) == Some("keyboard")).count();
        let pointers = devices.iter().filter(|d| d.get("kind").and_then(Value::as_str) == Some("pointer")).count();
        json!({
            "detected": true,
            "supported": true,
            "device_count": devices.len(),
            "keyboards": keyboards,
            "pointers": pointers,
            "devices": devices,
            "source": "/proc/bus/input/devices"
        })
    }

    pub fn audio(&self) -> Value {
        let text = match read(&self.proc("asound/cards")) {
            Some(text) => text,
            None => return unsupported("No /proc/asound/cards (no ALSA sound card loaded)"),
        };
        let cards: Vec<Value> = text
            .lines()
            .filter(|line| line.contains('[') && line.contains(']'))
            .map(|line| json!({ "description": line.trim() }))
            .collect();
        if cards.is_empty() {
            return unsupported("/proc/asound/cards listed no cards");
        }
        json!({
            "detected": true,
            "supported": true,
            "card_count": cards.len(),
            "cards": cards,
            "source": "/proc/asound/cards"
        })
    }

    // -------------------------------------------------------------- network
    pub fn network(&self) -> Value {
        let mut interfaces: Vec<Value> = Vec::new();
        for dir in self.glob_dirs("class/net", "") {
            let name = match dir.file_name().and_then(|n| n.to_str()) {
                Some(name) => name.to_string(),
                None => continue,
            };
            if name == "lo" {
                continue;
            }
            let state = read_trim(&dir.join("operstate")).unwrap_or_else(|| "unknown".to_string());
            interfaces.push(json!({
                "name": name,
                "operstate": state,
                "up": state == "up",
                "mac": read_trim(&dir.join("address")),
                "speed_mbps": read_int(&dir.join("speed")),
                "wireless": dir.join("wireless").exists() || dir.join("phy80211").exists(),
            }));
        }
        if interfaces.is_empty() {
            return unsupported("/sys/class/net exposed no interfaces");
        }
        let up = interfaces.iter().filter(|i| i.get("up").and_then(Value::as_bool) == Some(true)).count();
        json!({
            "detected": true,
            "supported": true,
            "interface_count": interfaces.len(),
            "interfaces_up": up,
            "interfaces": interfaces,
            "source": "/sys/class/net"
        })
    }

    // -------------------------------------------------------------- aggregate
    pub fn inventory(&self) -> Value {
        json!({
            "system": self.system(),
            "cpu": self.cpu(),
            "gpu": self.gpu(),
            "memory": self.memory(),
            "storage": self.storage(),
            "battery": self.battery(),
            "motherboard": self.motherboard(),
            "firmware": self.firmware(),
            "cooling": self.cooling(),
            "network": self.network(),
            "display": self.display(),
            "input": self.input(),
            "audio": self.audio(),
            "pci": self.pci(),
        })
    }

    pub fn coverage(&self, inventory: &Value) -> Value {
        let keys = [
            "cpu", "gpu", "memory", "storage", "battery", "motherboard", "firmware",
            "network", "display", "input", "audio", "cooling", "pci",
        ];
        let mut supported: Vec<&str> = Vec::new();
        let mut missing: Vec<&str> = Vec::new();
        for key in keys {
            let is_supported = inventory
                .get(key)
                .and_then(|value| value.get("supported"))
                .and_then(Value::as_bool)
                .unwrap_or(false);
            if is_supported {
                supported.push(key);
            } else {
                missing.push(key);
            }
        }
        let percent = ((supported.len() as f64 / keys.len() as f64) * 1000.0).round() / 10.0;
        json!({
            "detected": supported.len(),
            "total": keys.len(),
            "percent": percent,
            "supported": supported,
            "not_supported": missing,
        })
    }
}

pub fn classify_block(name: &str, rotational: Option<i64>, removable: Option<i64>) -> &'static str {
    if name.starts_with("nvme") {
        "NVMe"
    } else if name.starts_with("mmcblk") {
        "eMMC"
    } else if name.starts_with("sr") {
        "Optical"
    } else if name.starts_with("loop") || name.starts_with("ram") || name.starts_with("zram")
        || name.starts_with("dm-") || name.starts_with("md")
    {
        "Virtual"
    } else if removable == Some(1) {
        "USB / Removable"
    } else if rotational == Some(1) {
        "HDD"
    } else if rotational == Some(0) {
        "SSD"
    } else {
        "Unknown"
    }
}

pub fn classify_pci_class(class: Option<&str>) -> &'static str {
    match class.unwrap_or("").to_lowercase().as_str() {
        "0x030000" => "Display Controller (VGA)",
        "0x030200" => "Display Controller (3D)",
        "0x040300" => "Audio Device",
        "0x020000" => "Ethernet Controller",
        "0x028000" => "Network Controller (Wi-Fi)",
        "0x010802" => "NVMe Storage Controller",
        "0x010601" => "SATA Controller",
        "0x0c0330" => "USB 3.0 Controller",
        "0x060000" => "Host Bridge",
        "0x060400" => "PCI Bridge",
        other if other.starts_with("0x03") => "Display Controller",
        other if other.starts_with("0x02") => "Network Controller",
        other if other.starts_with("0x01") => "Storage Controller",
        other if other.starts_with("0x0c") => "Serial Bus Controller",
        other if other.starts_with("0x06") => "Bridge",
        "" => "Unknown",
        _ => "Other",
    }
}

fn parse_mounts(text: &str) -> std::collections::HashMap<String, Vec<String>> {
    let mut mounts: std::collections::HashMap<String, Vec<String>> = std::collections::HashMap::new();
    for line in text.lines() {
        let mut parts = line.split_whitespace();
        let source = parts.next().unwrap_or("");
        let target = parts.next().unwrap_or("");
        if !source.starts_with("/dev/") || target.is_empty() {
            continue;
        }
        let dev = source.trim_start_matches("/dev/");
        // nvme0n1p2 -> nvme0n1 ; sda1 -> sda
        let mut base = dev.to_string();
        if let Some(index) = base.find('p') {
            let suffix = &base[index + 1..];
            if !suffix.is_empty() && suffix.chars().all(|c| c.is_ascii_digit()) && base.starts_with("nvme") {
                base.truncate(index);
            }
        }
        if !base.starts_with("nvme") {
            let trimmed = base.trim_end_matches(|c: char| c.is_ascii_digit()).to_string();
            base = trimmed;
        }
        mounts.entry(base).or_default().push(target.to_string());
    }
    mounts
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn block_classification() {
        assert_eq!(classify_block("nvme0n1", None, Some(0)), "NVMe");
        assert_eq!(classify_block("sda", Some(0), Some(0)), "SSD");
        assert_eq!(classify_block("sdb", Some(1), Some(0)), "HDD");
        assert_eq!(classify_block("sdc", None, Some(1)), "USB / Removable");
        assert_eq!(classify_block("loop0", None, Some(0)), "Virtual");
    }

    #[test]
    fn pci_classification() {
        assert_eq!(classify_pci_class(Some("0x030000")), "Display Controller (VGA)");
        assert_eq!(classify_pci_class(Some("0x020000")), "Ethernet Controller");
        assert_eq!(classify_pci_class(None), "Unknown");
    }

    #[test]
    fn human_bytes_units() {
        assert_eq!(human_bytes(Some(512)).unwrap(), "512 B");
        assert_eq!(human_bytes(Some(1024)).unwrap(), "1.0 KiB");
        assert_eq!(human_bytes(Some(17179869184)).unwrap(), "16.0 GiB");
        assert!(human_bytes(None).is_none());
    }

    #[test]
    fn mounts_strip_partitions() {
        let mounts = parse_mounts("/dev/nvme0n1p2 / ext4 rw 0 0\n/dev/sda1 /mnt ext4 rw 0 0\n");
        assert_eq!(mounts.get("nvme0n1").unwrap(), &vec!["/".to_string()]);
        assert_eq!(mounts.get("sda").unwrap(), &vec!["/mnt".to_string()]);
    }

    #[test]
    fn live_detection_runs_without_panicking() {
        let detector = HardwareDetector::new();
        let inventory = detector.inventory();
        assert!(inventory.get("cpu").is_some());
        let coverage = detector.coverage(&inventory);
        assert!(coverage.get("total").and_then(Value::as_i64).unwrap() > 0);
    }
}
