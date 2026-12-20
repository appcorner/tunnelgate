export interface AgentStatus {
  status: "online" | "degraded" | "offline" | string;
  agent_version: string | null;
  frpc_running: boolean;
  active_proxies: number;
  config_hash: string | null;
  last_error: string | null;
  last_heartbeat_utc: string | null;
}

export interface ServerItem {
  id: string;
  name: string;
  description: string | null;
  is_enabled: boolean;
  is_online: boolean;
  last_seen_utc: string | null;
  created_utc: string;
  tunnel_count: number;
  agent_status: AgentStatus | null;
}

export interface CreateServerResponse {
  server_id: string;
  name: string;
  registration_token: string;
}

export interface TunnelItem {
  id: string;
  name: string;
  server_id: string;
  server_name: string;
  protocol: "http" | "tcp";
  public_host: string | null;
  public_port: number | null;
  local_host: string;
  local_port: number;
  auth_mode: "none" | "bearer" | string;
  allowed_cidrs: string | null;
  access_token?: string | null;
  is_enabled: boolean;
  created_utc: string;
}

export interface Overview {
  servers: number;
  online: number;
  tunnels: number;
  active_tunnels: number;
  http_tunnels: number;
  tcp_tunnels: number;
}

export interface AuditLogItem {
  id: number;
  actor: string;
  action: string;
  target_type: string;
  target_id: string | null;
  detail: string | null;
  created_utc: string;
}
