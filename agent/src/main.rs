use std::env;
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::time::Duration;

use reqwest::Client;
use serde::Serialize;
use sha2::{Digest, Sha256};
use tokio::fs;
use tokio::process::{Child, Command};
use tokio::time::{interval, MissedTickBehavior};
use tracing::{error, info, warn};

const AGENT_VERSION: &str = env!("CARGO_PKG_VERSION");

#[derive(Debug, Clone)]
struct AgentConfig {
    control_url: String,
    token: String,
    frpc_bin: String,
    config_path: PathBuf,
    poll_secs: u64,
    heartbeat_secs: u64,
}

impl AgentConfig {
    fn from_env() -> Result<Self, String> {
        let control_url = env::var("TUNNELGATE_URL")
            .map_err(|_| "TUNNELGATE_URL is required".to_string())?
            .trim_end_matches('/')
            .to_string();
        let token = env::var("TUNNELGATE_TOKEN")
            .map_err(|_| "TUNNELGATE_TOKEN is required".to_string())?;
        if control_url.is_empty() || token.is_empty() {
            return Err("TUNNELGATE_URL and TUNNELGATE_TOKEN must be non-empty".to_string());
        }

        let frpc_bin = env::var("FRPC_BIN").unwrap_or_else(|_| "frpc".to_string());
        let config_path = PathBuf::from(
            env::var("FRPC_CONFIG_PATH").unwrap_or_else(|_| "/run/frp/frpc.toml".to_string()),
        );
        let poll_secs = env::var("CONFIG_POLL_SECONDS")
            .ok()
            .and_then(|v| v.parse::<u64>().ok())
            .unwrap_or(20)
            .max(5);
        let heartbeat_secs = env::var("HEARTBEAT_SECONDS")
            .ok()
            .and_then(|v| v.parse::<u64>().ok())
            .unwrap_or(30)
            .max(10);

        Ok(Self {
            control_url,
            token,
            frpc_bin,
            config_path,
            poll_secs,
            heartbeat_secs,
        })
    }
}

#[derive(Debug, Serialize)]
struct HeartbeatPayload {
    agent_version: String,
    frpc_running: bool,
    active_proxies: usize,
    config_hash: Option<String>,
    last_error: Option<String>,
}

struct FrpcSupervisor {
    child: Option<Child>,
    current_hash: Option<String>,
    active_proxies: usize,
    last_error: Option<String>,
}

impl FrpcSupervisor {
    fn new() -> Self {
        Self {
            child: None,
            current_hash: None,
            active_proxies: 0,
            last_error: None,
        }
    }

    fn is_running(&mut self) -> bool {
        if let Some(child) = self.child.as_mut() {
            match child.try_wait() {
                Ok(None) => true,
                Ok(Some(status)) => {
                    warn!("frpc exited unexpectedly with status: {status}");
                    self.last_error = Some(format!("frpc exited with status {status}"));
                    self.child = None;
                    false
                }
                Err(err) => {
                    error!("failed checking frpc status: {err}");
                    self.last_error = Some(format!("failed checking frpc status: {err}"));
                    self.child = None;
                    false
                }
            }
        } else {
            false
        }
    }

    async fn stop(&mut self) {
        if let Some(mut child) = self.child.take() {
            let _ = child.kill().await;
            let _ = child.wait().await;
            info!("stopped frpc process");
        }
    }

    async fn start(&mut self, frpc_bin: &str, config_path: &Path) -> Result<(), String> {
        self.stop().await;
        let child = Command::new(frpc_bin)
            .arg("-c")
            .arg(config_path)
            .stdin(Stdio::null())
            .stdout(Stdio::inherit())
            .stderr(Stdio::inherit())
            .spawn()
            .map_err(|e| format!("failed to spawn frpc: {e}"))?;

        let pid = child.id().unwrap_or(0);
        info!("started frpc pid={pid}");
        self.child = Some(child);
        self.last_error = None;
        Ok(())
    }
}

fn sha256_hex(content: &str) -> String {
    let mut hasher = Sha256::new();
    hasher.update(content.as_bytes());
    hex::encode(hasher.finalize())
}

fn count_proxies(toml_content: &str) -> usize {
    toml_content
        .lines()
        .filter(|line| line.trim() == "[[proxies]]")
        .count()
}

async fn verify_frpc_config(frpc_bin: &str, path: &Path) -> Result<(), String> {
    let output = Command::new(frpc_bin)
        .arg("verify")
        .arg("-c")
        .arg(path)
        .output()
        .await
        .map_err(|e| format!("failed to run frpc verify: {e}"))?;

    if output.status.success() {
        Ok(())
    } else {
        let stderr = String::from_utf8_lossy(&output.stderr);
        let stdout = String::from_utf8_lossy(&output.stdout);
        Err(format!("frpc verify failed: {stderr} {stdout}").trim().to_string())
    }
}

async fn sync_config(client: &Client, cfg: &AgentConfig, sup: &mut FrpcSupervisor) {
    let url = format!("{}/agent/config", cfg.control_url);
    let resp = match client
        .get(&url)
        .bearer_auth(&cfg.token)
        .timeout(Duration::from_secs(10))
        .send()
        .await
    {
        Ok(r) => r,
        Err(err) => {
            warn!("config sync request failed: {err}");
            sup.last_error = Some(format!("config sync error: {err}"));
            return;
        }
    };

    if !resp.status().is_success() {
        let status = resp.status();
        warn!("config sync returned HTTP {status}");
        sup.last_error = Some(format!("config sync HTTP {status}"));
        return;
    }

    let body = match resp.text().await {
        Ok(t) => t,
        Err(err) => {
            warn!("failed reading config body: {err}");
            sup.last_error = Some(format!("failed reading config body: {err}"));
            return;
        }
    };

    let new_hash = sha256_hex(&body);
    let needs_reload = sup.current_hash.as_deref() != Some(new_hash.as_str()) || !sup.is_running();
    if !needs_reload {
        return;
    }

    if let Some(parent) = cfg.config_path.parent() {
        if let Err(err) = fs::create_dir_all(parent).await {
            error!("failed creating config dir: {err}");
            sup.last_error = Some(format!("failed creating config dir: {err}"));
            return;
        }
    }

    let tmp_path = cfg.config_path.with_extension("toml.tmp");
    if let Err(err) = fs::write(&tmp_path, body.as_bytes()).await {
        error!("failed writing temp config: {err}");
        sup.last_error = Some(format!("failed writing temp config: {err}"));
        return;
    }

    if let Err(err) = verify_frpc_config(&cfg.frpc_bin, &tmp_path).await {
        error!("{err}");
        sup.last_error = Some(err);
        let _ = fs::remove_file(&tmp_path).await;
        return;
    }

    if let Err(err) = fs::rename(&tmp_path, &cfg.config_path).await {
        error!("failed promoting config file: {err}");
        sup.last_error = Some(format!("failed promoting config file: {err}"));
        return;
    }

    sup.active_proxies = count_proxies(&body);
    match sup.start(&cfg.frpc_bin, &cfg.config_path).await {
        Ok(()) => {
            sup.current_hash = Some(new_hash);
            info!(
                "applied config hash={} proxies={}",
                sup.current_hash.as_deref().unwrap_or(""),
                sup.active_proxies
            );
        }
        Err(err) => {
            error!("{err}");
            sup.last_error = Some(err);
        }
    }
}

async fn send_heartbeat(client: &Client, cfg: &AgentConfig, sup: &mut FrpcSupervisor) {
    let url = format!("{}/agent/heartbeat", cfg.control_url);
    let payload = HeartbeatPayload {
        agent_version: AGENT_VERSION.to_string(),
        frpc_running: sup.is_running(),
        active_proxies: sup.active_proxies,
        config_hash: sup.current_hash.clone(),
        last_error: sup.last_error.clone(),
    };

    match client
        .post(&url)
        .bearer_auth(&cfg.token)
        .timeout(Duration::from_secs(10))
        .json(&payload)
        .send()
        .await
    {
        Ok(resp) if resp.status().is_success() => {}
        Ok(resp) => warn!("heartbeat returned HTTP {}", resp.status()),
        Err(err) => warn!("heartbeat failed: {err}"),
    }
}

async fn shutdown_signal() {
    let ctrl_c = async {
        let _ = tokio::signal::ctrl_c().await;
    };

    #[cfg(unix)]
    let terminate = async {
        if let Ok(mut sig) = tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate()) {
            sig.recv().await;
        }
    };

    #[cfg(not(unix))]
    let terminate = std::future::pending::<()>();

    tokio::select! {
        _ = ctrl_c => {},
        _ = terminate => {},
    }
}

#[tokio::main]
async fn main() {
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env()
                .unwrap_or_else(|_| "tunnelgate_agent=info".into()),
        )
        .init();

    let cfg = match AgentConfig::from_env() {
        Ok(c) => c,
        Err(err) => {
            error!("configuration error: {err}");
            std::process::exit(1);
        }
    };

    info!(
        "starting tunnelgate-agent v{} (poll={}s, heartbeat={}s)",
        AGENT_VERSION, cfg.poll_secs, cfg.heartbeat_secs
    );

    let client = Client::builder()
        .user_agent(format!("tunnelgate-agent/{AGENT_VERSION}"))
        .build()
        .expect("failed to build HTTP client");

    let mut supervisor = FrpcSupervisor::new();

    // Initial sync + heartbeat immediately on startup
    sync_config(&client, &cfg, &mut supervisor).await;
    send_heartbeat(&client, &cfg, &mut supervisor).await;

    let mut sync_tick = interval(Duration::from_secs(cfg.poll_secs));
    sync_tick.set_missed_tick_behavior(MissedTickBehavior::Skip);

    let mut hb_tick = interval(Duration::from_secs(cfg.heartbeat_secs));
    hb_tick.set_missed_tick_behavior(MissedTickBehavior::Skip);

    let mut watch_tick = interval(Duration::from_secs(5));
    watch_tick.set_missed_tick_behavior(MissedTickBehavior::Skip);

    let shutdown = shutdown_signal();
    tokio::pin!(shutdown);

    loop {
        tokio::select! {
            _ = &mut shutdown => {
                info!("received shutdown signal, stopping frpc...");
                supervisor.stop().await;
                break;
            }
            _ = sync_tick.tick() => {
                sync_config(&client, &cfg, &mut supervisor).await;
            }
            _ = hb_tick.tick() => {
                send_heartbeat(&client, &cfg, &mut supervisor).await;
            }
            _ = watch_tick.tick() => {
                if supervisor.current_hash.is_some() && !supervisor.is_running() {
                    warn!("frpc not running, attempting restart...");
                    if let Err(err) = supervisor.start(&cfg.frpc_bin, &cfg.config_path).await {
                        error!("frpc restart failed: {err}");
                        supervisor.last_error = Some(err);
                    }
                }
            }
        }
    }
}
