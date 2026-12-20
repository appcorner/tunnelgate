from datetime import datetime
import ipaddress
import re
from typing import Literal
from pydantic import BaseModel, Field, field_validator


_LOCAL_HOST_RE = re.compile(r"^[a-zA-Z0-9._:-]{1,255}$")


def _validate_local_host(value: str) -> str:
    cleaned = value.strip()
    if not cleaned or any(ch.isspace() for ch in cleaned) or not _LOCAL_HOST_RE.match(cleaned):
        raise ValueError("local_host must be a valid IP address or hostname without whitespace")
    return cleaned


def _validate_cidrs(value: str | None) -> str | None:
    if value is None:
        return None
    parts = [p.strip() for p in value.split(",") if p.strip()]
    if not parts:
        return None
    normalized = [str(ipaddress.ip_network(p, strict=False)) for p in parts]
    return ",".join(normalized)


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
    auth_mode: Literal["none", "bearer"] = "none"
    allowed_cidrs: str | None = Field(default=None, max_length=500)

    @field_validator("local_host")
    @classmethod
    def check_local_host(cls, v: str) -> str:
        return _validate_local_host(v)

    @field_validator("allowed_cidrs")
    @classmethod
    def check_allowed_cidrs(cls, v: str | None) -> str | None:
        return _validate_cidrs(v)


class UpdateTunnelRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    local_host: str | None = Field(default=None, min_length=1, max_length=255)
    local_port: int | None = Field(default=None, ge=1, le=65535)
    auth_mode: Literal["none", "bearer"] | None = None
    allowed_cidrs: str | None = Field(default=None, max_length=500)
    is_enabled: bool | None = None

    @field_validator("local_host")
    @classmethod
    def check_local_host(cls, v: str | None) -> str | None:
        return _validate_local_host(v) if v is not None else None

    @field_validator("allowed_cidrs")
    @classmethod
    def check_allowed_cidrs(cls, v: str | None) -> str | None:
        return _validate_cidrs(v)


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
    auth_mode: str = "none"
    allowed_cidrs: str | None = None
    access_token: str | None = None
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
