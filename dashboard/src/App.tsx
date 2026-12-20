import { FormEvent, useCallback, useEffect, useState } from "react";
import { api, connectRealtime } from "./api";
import type {
  AuditLogItem,
  CreateServerResponse,
  Overview,
  ServerItem,
  TunnelItem,
} from "./types";

type Tab = "servers" | "tunnels" | "audit";

function formatUtc(value: string | null): string {
  if (!value) return "Never";
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? value : d.toLocaleString();
}

export default function App() {
  const [adminKeyInput, setAdminKeyInput] = useState("");
  const [adminKey, setAdminKey] = useState("");
  const [tab, setTab] = useState<Tab>("servers");
  const [wsConnected, setWsConnected] = useState(false);

  const [overview, setOverview] = useState<Overview | null>(null);
  const [servers, setServers] = useState<ServerItem[]>([]);
  const [tunnels, setTunnels] = useState<TunnelItem[]>([]);
  const [auditLogs, setAuditLogs] = useState<AuditLogItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [issuedToken, setIssuedToken] = useState<CreateServerResponse | null>(null);
  const [issuedTunnelToken, setIssuedTunnelToken] = useState<{ name: string; token: string } | null>(null);

  // Create Server form
  const [serverName, setServerName] = useState("");
  const [serverDesc, setServerDesc] = useState("");

  // Create Tunnel form
  const [tunnelServerId, setTunnelServerId] = useState("");
  const [tunnelName, setTunnelName] = useState("");
  const [tunnelProtocol, setTunnelProtocol] = useState<"http" | "tcp">("http");
  const [publicHost, setPublicHost] = useState("");
  const [publicPort, setPublicPort] = useState("");
  const [localHost, setLocalHost] = useState("127.0.0.1");
  const [localPort, setLocalPort] = useState("8080");
  const [authMode, setAuthMode] = useState<"none" | "bearer">("none");
  const [allowedCidrs, setAllowedCidrs] = useState("");

  const refreshAll = useCallback(async (key: string) => {
    if (!key) return;
    setLoading(true);
    setError(null);
    try {
      const [ov, srvs, tuns, logs] = await Promise.all([
        api.getOverview(key),
        api.listServers(key),
        api.listTunnels(key),
        api.listAuditLogs(key, 50),
      ]);
      setOverview(ov);
      setServers(srvs);
      setTunnels(tuns);
      setAuditLogs(logs);
      if (srvs.length > 0) {
        setTunnelServerId((prev) => prev || srvs[0].id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load data");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!adminKey) return;
    refreshAll(adminKey);
    const disconnect = connectRealtime(
      adminKey,
      () => {
        refreshAll(adminKey);
      },
      setWsConnected
    );
    return disconnect;
  }, [adminKey, refreshAll]);

  const handleUnlock = (e: FormEvent) => {
    e.preventDefault();
    const trimmed = adminKeyInput.trim();
    if (!trimmed) return;
    setAdminKey(trimmed);
  };

  const handleLock = () => {
    setAdminKey("");
    setAdminKeyInput("");
    setOverview(null);
    setServers([]);
    setTunnels([]);
    setAuditLogs([]);
    setIssuedToken(null);
    setIssuedTunnelToken(null);
    setWsConnected(false);
    setError(null);
  };

  const handleCreateServer = async (e: FormEvent) => {
    e.preventDefault();
    if (!adminKey || !serverName.trim()) return;
    setError(null);
    try {
      const created = await api.createServer(adminKey, {
        name: serverName.trim(),
        description: serverDesc.trim() || undefined,
      });
      setIssuedToken(created);
      setServerName("");
      setServerDesc("");
      await refreshAll(adminKey);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create server");
    }
  };

  const handleToggleServer = async (srv: ServerItem) => {
    try {
      await api.updateServer(adminKey, srv.id, { is_enabled: !srv.is_enabled });
      await refreshAll(adminKey);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update server");
    }
  };

  const handleRotateToken = async (srv: ServerItem) => {
    if (!window.confirm(`Rotate registration token for "${srv.name}"? Existing agent must be updated.`)) {
      return;
    }
    try {
      const rotated = await api.rotateToken(adminKey, srv.id);
      setIssuedToken(rotated);
      await refreshAll(adminKey);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to rotate token");
    }
  };

  const handleDeleteServer = async (srv: ServerItem) => {
    if (!window.confirm(`Delete server "${srv.name}" and all its tunnels?`)) return;
    try {
      await api.deleteServer(adminKey, srv.id);
      await refreshAll(adminKey);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete server");
    }
  };

  const handleCreateTunnel = async (e: FormEvent) => {
    e.preventDefault();
    if (!adminKey || !tunnelServerId) return;
    setError(null);
    try {
      const created = await api.createTunnel(adminKey, {
        server_id: tunnelServerId,
        name: tunnelName.trim(),
        protocol: tunnelProtocol,
        public_host: tunnelProtocol === "http" ? publicHost.trim() : undefined,
        public_port:
          tunnelProtocol === "tcp" && publicPort.trim()
            ? Number(publicPort.trim())
            : undefined,
        local_host: localHost.trim(),
        local_port: Number(localPort),
        auth_mode: tunnelProtocol === "http" ? authMode : "none",
        allowed_cidrs:
          tunnelProtocol === "http" && allowedCidrs.trim()
            ? allowedCidrs.trim()
            : undefined,
      });
      if (created.access_token) {
        setIssuedTunnelToken({ name: created.name, token: created.access_token });
      }
      setTunnelName("");
      setPublicHost("");
      setPublicPort("");
      setAuthMode("none");
      setAllowedCidrs("");
      await refreshAll(adminKey);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create tunnel");
    }
  };

  const handleRotateTunnelToken = async (t: TunnelItem) => {
    if (!window.confirm(`Rotate bearer access token for tunnel "${t.name}"?`)) return;
    try {
      const updated = await api.rotateTunnelToken(adminKey, t.id);
      if (updated.access_token) {
        setIssuedTunnelToken({ name: updated.name, token: updated.access_token });
      }
      await refreshAll(adminKey);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to rotate tunnel token");
    }
  };

  const handleToggleTunnel = async (t: TunnelItem) => {
    try {
      await api.updateTunnel(adminKey, t.id, { is_enabled: !t.is_enabled });
      await refreshAll(adminKey);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update tunnel");
    }
  };

  const handleDeleteTunnel = async (t: TunnelItem) => {
    if (!window.confirm(`Delete tunnel "${t.name}"?`)) return;
    try {
      await api.deleteTunnel(adminKey, t.id);
      await refreshAll(adminKey);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete tunnel");
    }
  };

  const copyToken = async (value: string) => {
    try {
      await navigator.clipboard.writeText(value);
    } catch {
      // clipboard unavailable
    }
  };

  return (
    <div className="layout">
      <header className="topbar">
        <div>
          <h1>TunnelGate <span className="version">v0.2</span></h1>
          <p className="subtitle">FastAPI + SQLite + FRP + Rust Agent Control Plane</p>
        </div>
        <div className="topbar-actions">
          {adminKey && (
            <>
              <span className={`pill ${wsConnected ? "pill-ok" : "pill-muted"}`}>
                {wsConnected ? "Live WS" : "Polling"}
              </span>
              <button className="btn btn-secondary" onClick={() => refreshAll(adminKey)} disabled={loading}>
                Refresh
              </button>
              <button className="btn btn-danger" onClick={handleLock}>
                Lock
              </button>
            </>
          )}
        </div>
      </header>

      {!adminKey ? (
        <section className="card auth-card">
          <h2>Operator Authentication</h2>
          <p className="muted">
            Paste <code>TG_ADMIN_KEY</code> from your VPS <code>.env</code>. The key stays in
            browser memory for this tab only.
          </p>
          <form className="form-row" onSubmit={handleUnlock}>
            <input
              type="password"
              placeholder="Enter TG_ADMIN_KEY"
              value={adminKeyInput}
              onChange={(e) => setAdminKeyInput(e.target.value)}
              required
            />
            <button type="submit" className="btn btn-primary">
              Unlock Dashboard
            </button>
          </form>
        </section>
      ) : (
        <>
          {error && <div className="alert alert-error">{error}</div>}

          {issuedToken && (
            <div className="alert alert-token">
              <div>
                <strong>One-time Registration Token for {issuedToken.name}</strong>
                <p className="muted">Copy this now. It will not be shown again.</p>
                <code className="token-box">{issuedToken.registration_token}</code>
              </div>
              <div className="token-actions">
                <button
                  className="btn btn-primary"
                  onClick={() => copyToken(issuedToken.registration_token)}
                >
                  Copy Token
                </button>
                <button className="btn btn-secondary" onClick={() => setIssuedToken(null)}>
                  Dismiss
                </button>
              </div>
            </div>
          )}

          {issuedTunnelToken && (
            <div className="alert alert-token">
              <div>
                <strong>One-time Bearer Token for Tunnel: {issuedTunnelToken.name}</strong>
                <p className="muted">
                  Send as <code>Authorization: Bearer &lt;token&gt;</code>. It will not be shown again.
                </p>
                <code className="token-box">{issuedTunnelToken.token}</code>
              </div>
              <div className="token-actions">
                <button
                  className="btn btn-primary"
                  onClick={() => copyToken(issuedTunnelToken.token)}
                >
                  Copy Token
                </button>
                <button className="btn btn-secondary" onClick={() => setIssuedTunnelToken(null)}>
                  Dismiss
                </button>
              </div>
            </div>
          )}

          {overview && (
            <section className="stats-grid">
              <div className="stat-card">
                <span className="stat-label">Private Servers</span>
                <strong className="stat-value">{overview.servers}</strong>
              </div>
              <div className="stat-card">
                <span className="stat-label">Online Agents</span>
                <strong className="stat-value ok">{overview.online}</strong>
              </div>
              <div className="stat-card">
                <span className="stat-label">Active Tunnels</span>
                <strong className="stat-value">
                  {overview.active_tunnels} / {overview.tunnels}
                </strong>
              </div>
              <div className="stat-card">
                <span className="stat-label">HTTP / TCP</span>
                <strong className="stat-value">
                  {overview.http_tunnels} / {overview.tcp_tunnels}
                </strong>
              </div>
            </section>
          )}

          <nav className="tabs">
            <button
              className={`tab ${tab === "servers" ? "active" : ""}`}
              onClick={() => setTab("servers")}
            >
              Servers ({servers.length})
            </button>
            <button
              className={`tab ${tab === "tunnels" ? "active" : ""}`}
              onClick={() => setTab("tunnels")}
            >
              Tunnels ({tunnels.length})
            </button>
            <button
              className={`tab ${tab === "audit" ? "active" : ""}`}
              onClick={() => setTab("audit")}
            >
              Audit Logs ({auditLogs.length})
            </button>
          </nav>

          {tab === "servers" && (
            <div className="stack">
              <section className="card">
                <h3>Register Private Server</h3>
                <form className="form-grid" onSubmit={handleCreateServer}>
                  <input
                    type="text"
                    placeholder="Server name (e.g. office-docker-01)"
                    value={serverName}
                    onChange={(e) => setServerName(e.target.value)}
                    maxLength={80}
                    required
                  />
                  <input
                    type="text"
                    placeholder="Description (optional)"
                    value={serverDesc}
                    onChange={(e) => setServerDesc(e.target.value)}
                    maxLength={255}
                  />
                  <button type="submit" className="btn btn-primary">
                    Create Server
                  </button>
                </form>
              </section>

              <section className="card">
                <h3>Managed Private Servers</h3>
                {servers.length === 0 ? (
                  <p className="muted">No private servers registered yet.</p>
                ) : (
                  <div className="table-wrap">
                    <table>
                      <thead>
                        <tr>
                          <th>Name</th>
                          <th>Agent Status</th>
                          <th>FRPC / Proxies</th>
                          <th>Last Seen</th>
                          <th>Actions</th>
                        </tr>
                      </thead>
                      <tbody>
                        {servers.map((srv) => (
                          <tr key={srv.id}>
                            <td>
                              <strong>{srv.name}</strong>
                              {srv.description && <div className="muted small">{srv.description}</div>}
                            </td>
                            <td>
                              <span
                                className={`pill ${
                                  !srv.is_enabled
                                    ? "pill-muted"
                                    : srv.is_online
                                    ? srv.agent_status?.status === "degraded"
                                      ? "pill-warn"
                                      : "pill-ok"
                                    : "pill-muted"
                                }`}
                              >
                                {!srv.is_enabled
                                  ? "disabled"
                                  : srv.agent_status?.status || (srv.is_online ? "online" : "offline")}
                              </span>
                              {srv.agent_status?.agent_version && (
                                <div className="muted small">v{srv.agent_status.agent_version}</div>
                              )}
                            </td>
                            <td>
                              {srv.agent_status ? (
                                <>
                                  <span>{srv.agent_status.frpc_running ? "Running" : "Stopped"}</span>
                                  <div className="muted small">
                                    {srv.agent_status.active_proxies} active / {srv.tunnel_count} configured
                                  </div>
                                  {srv.agent_status.last_error && (
                                    <div className="error-text small">{srv.agent_status.last_error}</div>
                                  )}
                                </>
                              ) : (
                                <span className="muted">{srv.tunnel_count} configured</span>
                              )}
                            </td>
                            <td className="small">{formatUtc(srv.last_seen_utc)}</td>
                            <td className="actions-cell">
                              <button
                                className="btn btn-secondary btn-sm"
                                onClick={() => handleToggleServer(srv)}
                              >
                                {srv.is_enabled ? "Disable" : "Enable"}
                              </button>
                              <button
                                className="btn btn-secondary btn-sm"
                                onClick={() => handleRotateToken(srv)}
                              >
                                Rotate Token
                              </button>
                              <button
                                className="btn btn-danger btn-sm"
                                onClick={() => handleDeleteServer(srv)}
                              >
                                Delete
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            </div>
          )}

          {tab === "tunnels" && (
            <div className="stack">
              <section className="card">
                <h3>Create Tunnel</h3>
                <form className="form-grid" onSubmit={handleCreateTunnel}>
                  <select
                    value={tunnelServerId}
                    onChange={(e) => setTunnelServerId(e.target.value)}
                    required
                  >
                    <option value="" disabled>
                      Select Private Server
                    </option>
                    {servers
                      .filter((s) => s.is_enabled)
                      .map((s) => (
                        <option key={s.id} value={s.id}>
                          {s.name}
                        </option>
                      ))}
                  </select>
                  <input
                    type="text"
                    placeholder="Tunnel name (e.g. grafana)"
                    value={tunnelName}
                    onChange={(e) => setTunnelName(e.target.value)}
                    required
                  />
                  <select
                    value={tunnelProtocol}
                    onChange={(e) => setTunnelProtocol(e.target.value as "http" | "tcp")}
                  >
                    <option value="http">HTTP / HTTPS Domain</option>
                    <option value="tcp">Raw TCP Port</option>
                  </select>

                  {tunnelProtocol === "http" ? (
                    <input
                      type="text"
                      placeholder="Public domain (e.g. app.example.com)"
                      value={publicHost}
                      onChange={(e) => setPublicHost(e.target.value)}
                      required
                    />
                  ) : (
                    <input
                      type="number"
                      placeholder="Public port (blank = auto 10000-10100)"
                      value={publicPort}
                      onChange={(e) => setPublicPort(e.target.value)}
                      min={10000}
                      max={10100}
                    />
                  )}

                  <input
                    type="text"
                    placeholder="Local host (e.g. 127.0.0.1)"
                    value={localHost}
                    onChange={(e) => setLocalHost(e.target.value)}
                    required
                  />
                  <input
                    type="number"
                    placeholder="Local port"
                    value={localPort}
                    onChange={(e) => setLocalPort(e.target.value)}
                    min={1}
                    max={65535}
                    required
                  />
                  {tunnelProtocol === "http" && (
                    <>
                      <select
                        value={authMode}
                        onChange={(e) => setAuthMode(e.target.value as "none" | "bearer")}
                      >
                        <option value="none">Gateway Auth: None (Public)</option>
                        <option value="bearer">Gateway Auth: Bearer Token</option>
                      </select>
                      <input
                        type="text"
                        placeholder="Allowed CIDRs (optional, e.g. 203.0.113.10/32)"
                        value={allowedCidrs}
                        onChange={(e) => setAllowedCidrs(e.target.value)}
                      />
                    </>
                  )}
                  <button type="submit" className="btn btn-primary">
                    Add Tunnel
                  </button>
                </form>
              </section>

              <section className="card">
                <h3>Configured Tunnels</h3>
                {tunnels.length === 0 ? (
                  <p className="muted">No tunnels configured yet.</p>
                ) : (
                  <div className="table-wrap">
                    <table>
                      <thead>
                        <tr>
                          <th>Name</th>
                          <th>Server</th>
                          <th>Protocol</th>
                          <th>Public Endpoint</th>
                          <th>Private Target</th>
                          <th>Access Control</th>
                          <th>Status</th>
                          <th>Actions</th>
                        </tr>
                      </thead>
                      <tbody>
                        {tunnels.map((t) => (
                          <tr key={t.id}>
                            <td><strong>{t.name}</strong></td>
                            <td>{t.server_name}</td>
                            <td><span className="pill pill-info">{t.protocol.toUpperCase()}</span></td>
                            <td>
                              <code>
                                {t.protocol === "http" ? `https://${t.public_host}` : `VPS:${t.public_port}`}
                              </code>
                            </td>
                            <td><code>{t.local_host}:{t.local_port}</code></td>
                            <td>
                              {t.protocol === "http" ? (
                                <div>
                                  <span
                                    className={`pill ${t.auth_mode === "bearer" ? "pill-ok" : "pill-muted"}`}
                                  >
                                    {t.auth_mode === "bearer" ? "bearer" : "public"}
                                  </span>
                                  {t.allowed_cidrs && (
                                    <div className="muted small">{t.allowed_cidrs}</div>
                                  )}
                                </div>
                              ) : (
                                <span className="muted small">TCP (no gateway auth)</span>
                              )}
                            </td>
                            <td>
                              <span className={`pill ${t.is_enabled ? "pill-ok" : "pill-muted"}`}>
                                {t.is_enabled ? "enabled" : "disabled"}
                              </span>
                            </td>
                            <td className="actions-cell">
                              {t.protocol === "http" && t.auth_mode === "bearer" && (
                                <button
                                  className="btn btn-secondary btn-sm"
                                  onClick={() => handleRotateTunnelToken(t)}
                                >
                                  Rotate Token
                                </button>
                              )}
                              <button
                                className="btn btn-secondary btn-sm"
                                onClick={() => handleToggleTunnel(t)}
                              >
                                {t.is_enabled ? "Disable" : "Enable"}
                              </button>
                              <button
                                className="btn btn-danger btn-sm"
                                onClick={() => handleDeleteTunnel(t)}
                              >
                                Delete
                              </button>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            </div>
          )}

          {tab === "audit" && (
            <section className="card">
              <h3>Recent Audit Logs</h3>
              {auditLogs.length === 0 ? (
                <p className="muted">No audit events recorded yet.</p>
              ) : (
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>Time</th>
                        <th>Action</th>
                        <th>Target</th>
                        <th>Detail</th>
                      </tr>
                    </thead>
                    <tbody>
                      {auditLogs.map((log) => (
                        <tr key={log.id}>
                          <td className="small">{formatUtc(log.created_utc)}</td>
                          <td><code>{log.action}</code></td>
                          <td className="small">{log.target_type}</td>
                          <td>{log.detail || "-"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          )}
        </>
      )}
    </div>
  );
}
