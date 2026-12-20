import type {
  AuditLogItem,
  CreateServerResponse,
  Overview,
  ServerItem,
  TunnelItem,
} from "./types";

async function request<T>(
  path: string,
  adminKey: string,
  init: RequestInit = {}
): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      "X-Admin-Key": adminKey,
      ...(init.headers || {}),
    },
  });

  if (!res.ok) {
    let message = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      if (data?.detail) message = String(data.detail);
      else if (data?.error) message = String(data.error);
    } catch {
      // ignore non-json error bodies
    }
    throw new Error(message);
  }

  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}

export const api = {
  getOverview: (key: string) => request<Overview>("/api/overview", key),
  listServers: (key: string) => request<ServerItem[]>("/api/servers", key),
  createServer: (key: string, body: { name: string; description?: string }) =>
    request<CreateServerResponse>("/api/servers", key, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  updateServer: (
    key: string,
    id: string,
    body: { is_enabled?: boolean; name?: string; description?: string }
  ) =>
    request<ServerItem>(`/api/servers/${id}`, key, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  rotateToken: (key: string, id: string) =>
    request<CreateServerResponse>(`/api/servers/${id}/rotate-token`, key, {
      method: "POST",
    }),
  deleteServer: (key: string, id: string) =>
    request<void>(`/api/servers/${id}`, key, { method: "DELETE" }),

  listTunnels: (key: string) => request<TunnelItem[]>("/api/tunnels", key),
  createTunnel: (
    key: string,
    body: {
      server_id: string;
      name: string;
      protocol: "http" | "tcp";
      public_host?: string;
      public_port?: number;
      local_host: string;
      local_port: number;
      auth_mode?: "none" | "bearer";
      allowed_cidrs?: string;
    }
  ) =>
    request<TunnelItem>("/api/tunnels", key, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  updateTunnel: (
    key: string,
    id: string,
    body: {
      is_enabled?: boolean;
      local_host?: string;
      local_port?: number;
      auth_mode?: "none" | "bearer";
      allowed_cidrs?: string | null;
    }
  ) =>
    request<TunnelItem>(`/api/tunnels/${id}`, key, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  rotateTunnelToken: (key: string, id: string) =>
    request<TunnelItem>(`/api/tunnels/${id}/rotate-token`, key, {
      method: "POST",
    }),
  deleteTunnel: (key: string, id: string) =>
    request<void>(`/api/tunnels/${id}`, key, { method: "DELETE" }),

  listAuditLogs: (key: string, limit = 50) =>
    request<AuditLogItem[]>(`/api/audit-logs?limit=${limit}`, key),
};

export function connectRealtime(
  adminKey: string,
  onEvent: (event: { type: string; payload: Record<string, unknown> }) => void,
  onStatusChange: (connected: boolean) => void
): () => void {
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  const wsUrl = `${protocol}//${window.location.host}/ws`;
  let socket: WebSocket | null = null;
  let closed = false;
  let pingTimer: number | undefined;
  let reconnectTimer: number | undefined;

  const open = () => {
    if (closed) return;
    socket = new WebSocket(wsUrl);
    socket.onopen = () => {
      socket?.send(JSON.stringify({ admin_key: adminKey }));
      pingTimer = window.setInterval(() => {
        if (socket?.readyState === WebSocket.OPEN) {
          socket.send("ping");
        }
      }, 25000);
    };
    socket.onmessage = (ev) => {
      if (ev.data === "pong") return;
      try {
        const parsed = JSON.parse(ev.data);
        if (parsed.type === "connected") {
          onStatusChange(true);
        } else {
          onEvent(parsed);
        }
      } catch {
        // ignore malformed frames
      }
    };
    socket.onclose = () => {
      onStatusChange(false);
      if (pingTimer) window.clearInterval(pingTimer);
      if (!closed) {
        reconnectTimer = window.setTimeout(open, 4000);
      }
    };
  };

  open();

  return () => {
    closed = true;
    if (pingTimer) window.clearInterval(pingTimer);
    if (reconnectTimer) window.clearTimeout(reconnectTimer);
    socket?.close();
  };
}
