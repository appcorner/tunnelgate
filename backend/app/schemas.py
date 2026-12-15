from datetime import datetime
from typing import Literal
from pydantic import BaseModel, Field


class CreateServerRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=255)


class UpdateServerRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=255)
    is_enabled: bool | None = None


class AgentStatusDto(BaseModel):
    status: str
    agent_version: str | None = None
    frpc_running: bool = False
    active_proxies: int = 0
    config_hash: str | None = None
    last_error: str | None = None
    last_heartbeat_utc: datetime | None = None


class ServerDto(BaseModel):
    id: str
    name: str
    description: str | None
    is_enabled: bool
    is_online: bool
    last_seen_utc: datetime | None
    created_utc: datetime
    tunnel_count: int
    agent_status: AgentStatusDto | None = None


class CreateServerResponse(BaseModel):
    server_id: str
    name: str
    registration_token: str


class CreateTunnelRequest(BaseModel):
    server_id: str
    name: str = Field(..., min_length=1, max_length=80)
    protocol: Literal["http", "tcp"]
    public_host: str | None = None
    public_port: int | None = Field(default=None, ge=1, le=65535)
    local_host: str = Field(..., min_length=1, max_length=255)
    local_port: int = Field(..., ge=1, le=65535)


class UpdateTunnelRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    local_host: str | None = Field(default=None, min_length=1, max_length=255)
    local_port: int | None = Field(default=None, ge=1, le=65535)
    is_enabled: bool | None = None


class TunnelDto(BaseModel):
    id: str
    name: str
    server_id: str
    server_name: str
    protocol: str
    public_host: str | None
    public_port: int | None
    local_host: str
    local_port: int
    is_enabled: bool
    created_utc: datetime


class HeartbeatRequest(BaseModel):
    agent_version: str | None = Field(default=None, max_length=40)
    frpc_running: bool = False
    active_proxies: int = Field(default=0, ge=0)
    config_hash: str | None = Field(default=None, max_length=64)
    last_error: str | None = Field(default=None, max_length=500)


class OverviewDto(BaseModel):
    servers: int
    online: int
    tunnels: int
    active_tunnels: int
    http_tunnels: int
    tcp_tunnels: int


class AuditLogDto(BaseModel):
    id: int
    actor: str
    action: str
    target_type: str
    target_id: str | None
    detail: str | None
    created_utc: datetime
