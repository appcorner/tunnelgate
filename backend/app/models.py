from datetime import datetime, timezone
import uuid
from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class PrivateServer(Base):
    __tablename__ = "servers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    last_seen_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    tunnels: Mapped[list["Tunnel"]] = relationship(
        back_populates="server",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    agent_status: Mapped["AgentStatus | None"] = relationship(
        back_populates="server",
        cascade="all, delete-orphan",
        uselist=False,
        passive_deletes=True,
    )


class Tunnel(Base):
    __tablename__ = "tunnels"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    server_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("servers.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    protocol: Mapped[str] = mapped_column(String(10), nullable=False)  # "http" | "tcp"
    public_host: Mapped[str | None] = mapped_column(String(253), nullable=True, unique=True)
    public_port: Mapped[int | None] = mapped_column(Integer, nullable=True, unique=True)
    local_host: Mapped[str] = mapped_column(String(255), nullable=False, default="127.0.0.1")
    local_port: Mapped[int] = mapped_column(Integer, nullable=False)
    auth_mode: Mapped[str] = mapped_column(String(20), nullable=False, default="none")  # "none" | "bearer"
    auth_token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    allowed_cidrs: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    server: Mapped["PrivateServer"] = relationship(back_populates="tunnels")


class AgentStatus(Base):
    __tablename__ = "agent_status"

    server_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("servers.id", ondelete="CASCADE"),
        primary_key=True,
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="offline")
    agent_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    frpc_running: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    active_proxies: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    config_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    last_heartbeat_utc: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    server: Mapped["PrivateServer"] = relationship(back_populates="agent_status")


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    actor: Mapped[str] = mapped_column(String(60), nullable=False, default="admin")
    action: Mapped[str] = mapped_column(String(60), nullable=False)
    target_type: Mapped[str] = mapped_column(String(40), nullable=False)
    target_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    __table_args__ = (Index("ix_audit_logs_created_utc", "created_utc"),)
