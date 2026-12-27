//! Werkatos PC Inspector — backend core.
//!
//! `werkatos-core` owns hardware detection, live sampling, the test
//! orchestrator, the SQLite store and the local API. It never executes a shell
//! command from user input; adapters (Phase 3+) will use fixed argv only.
//!
//! Bind address defaults to loopback: this process can read privileged hardware
//! state, so exposing it must be an explicit decision.

mod advice;
mod api;
mod changes;
mod db;
mod hardware;
mod health;
mod html;
mod orchestrator;
mod pcie;
mod pdf;
mod power;
mod sensors;

use std::collections::HashSet;
use std::sync::{Arc, Mutex};

use api::AppState;
use db::{utc_now, Database};
use hardware::HardwareDetector;
use pcie::PcieEngine;
use power::PowerEngine;
use sensors::SensorEngine;

const DEFAULT_PORT: u16 = 8765;
const DEFAULT_HOST: &str = "127.0.0.1";
const DEFAULT_DB: &str = "data/werkatos.db";

struct Args {
    host: String,
    port: u16,
    db: String,
}

fn parse_args() -> Result<Args, String> {
    let mut args = Args {
        host: DEFAULT_HOST.to_string(),
        port: DEFAULT_PORT,
        db: DEFAULT_DB.to_string(),
    };
    let mut iterator = std::env::args().skip(1);
    while let Some(argument) = iterator.next() {
        match argument.as_str() {
            "--host" => args.host = iterator.next().ok_or("--host needs a value")?,
            "--port" => {
                args.port = iterator
                    .next()
                    .ok_or("--port needs a value")?
                    .parse()
                    .map_err(|_| "--port must be a number")?
            }
            "--db" => args.db = iterator.next().ok_or("--db needs a path")?,
            "--help" | "-h" => {
                println!("werkatos-core [--host 127.0.0.1] [--port 8765] [--db data/werkatos.db]");
                std::process::exit(0);
            }
            other => return Err(format!("unknown argument: {}", other)),
        }
    }
    Ok(args)
}

#[tokio::main]
async fn main() {
    let args = match parse_args() {
        Ok(args) => args,
        Err(message) => {
            eprintln!("error: {}", message);
            std::process::exit(2);
        }
    };

    let database = match Database::open(&args.db) {
        Ok(database) => Arc::new(database),
        Err(message) => {
            eprintln!("error: cannot open database {}: {}", args.db, message);
            std::process::exit(1);
        }
    };

    let hardware = Arc::new(HardwareDetector::new());
    let sensors = Arc::new(SensorEngine::new());
    let power = Arc::new(PowerEngine::new());
    let pcie = Arc::new(PcieEngine::new());

    // Record the initial inventory so change detection has a baseline.
    let inventory = hardware.inventory();
    if let Err(message) = database.save_snapshot(&inventory) {
        eprintln!("warning: could not store initial snapshot: {}", message);
    }
    let _ = database.set_version("backend", "0.2.0");
    let _ = database.set_version("schema", "1");

    let state = Arc::new(AppState {
        db: Arc::clone(&database),
        hardware: Arc::clone(&hardware),
        sensors: Arc::clone(&sensors),
        power: Arc::clone(&power),
        pcie: Arc::clone(&pcie),
        started_at: utc_now(),
        running: Mutex::new(HashSet::new()),
    });

    // Background monitor: persists thermal readings and raises threshold alerts.
    {
        let database = Arc::clone(&database);
        let sensors = Arc::clone(&sensors);
        std::thread::spawn(move || loop {
            let live = sensors.hwmon();
            if let Some(readings) = live.get("temperatures").and_then(serde_json::Value::as_array) {
                database.record_sensors(readings);
            }
            std::thread::sleep(std::time::Duration::from_secs(3));
        });
    }

    let app = axum::Router::new()
        .nest("/api/v1", api::router(Arc::clone(&state)))
        .route(
            "/",
            axum::routing::get(|| async {
                axum::Json(serde_json::json!({
                    "service": "werkatos-core",
                    "message": "Local API. The native frontend connects to /api/v1/health.",
                    "docs": "/api/v1/health"
                }))
            }),
        );

    let address = format!("{}:{}", args.host, args.port);
    let listener = match tokio::net::TcpListener::bind(&address).await {
        Ok(listener) => listener,
        Err(error) => {
            eprintln!("error: cannot bind {}: {}", address, error);
            std::process::exit(1);
        }
    };

    println!("Werkatos PC Inspector — werkatos-core");
    println!("  api      : http://{}/api/v1/health", address);
    println!("  database : {}", args.db);
    println!("  binding  : {} (local only unless --host was changed)", args.host);

    if let Err(error) = axum::serve(listener, app).await {
        eprintln!("error: server stopped: {}", error);
        std::process::exit(1);
    }
}
