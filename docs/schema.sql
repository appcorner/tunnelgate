-- TunnelGate v0.2 SQLite Schema Reference (WAL mode + Foreign Keys)
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS servers (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT,
    token_hash TEXT NOT NULL UNIQUE,
    is_enabled INTEGER NOT NULL DEFAULT 1,
    created_utc TEXT NOT NULL,
    last_seen_utc TEXT
);

CREATE TABLE IF NOT EXISTS tunnels (
    id TEXT PRIMARY KEY,
    server_id TEXT NOT NULL REFERENCES servers(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    protocol TEXT NOT NULL CHECK (protocol IN ('http', 'tcp')),
    public_host TEXT UNIQUE,
    public_port INTEGER UNIQUE,
    local_host TEXT NOT NULL DEFAULT '127.0.0.1',
    local_port INTEGER NOT NULL,
    is_enabled INTEGER NOT NULL DEFAULT 1,
    created_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_tunnels_server_id ON tunnels(server_id);

CREATE TABLE IF NOT EXISTS agent_status (
    server_id TEXT PRIMARY KEY REFERENCES servers(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'offline',
    agent_version TEXT,
    frpc_running INTEGER NOT NULL DEFAULT 0,
    active_proxies INTEGER NOT NULL DEFAULT 0,
    config_hash TEXT,
    last_error TEXT,
    last_heartbeat_utc TEXT
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor TEXT NOT NULL DEFAULT 'admin',
    action TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id TEXT,
    detail TEXT,
    created_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_audit_logs_created_utc ON audit_logs(created_utc);
