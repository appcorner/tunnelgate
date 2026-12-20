from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import hmac
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response, WebSocket, WebSocketDisconnect, status
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, text
from sqlalchemy.orm import Session, joinedload

from .config import Settings
from .database import Base, build_engine, create_session_factory
from .models import AgentStatus, AuditLog, PrivateServer, Tunnel, utcnow
from .schemas import (
    AgentStatusDto,
    AuditLogDto,
    CreateServerRequest,
    CreateServerResponse,
    CreateTunnelRequest,
    HeartbeatRequest,
    OverviewDto,
    ServerDto,
    TunnelDto,
    UpdateServerRequest,
    UpdateTunnelRequest,
)
from .security import generate_token, hash_token, is_valid_hostname, verify_admin_key
from .services.config_generator import (
    build_client_config,
    reload_caddy,
    write_caddy_config,
    write_traefik_agent_config,
    write_traefik_config,
)
from .services.realtime import RealtimeHub


ONLINE_WINDOW = timedelta(minutes=2)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _is_server_online(server: PrivateServer, now: datetime) -> bool:
    if not server.is_enabled:
        return False
    seen = _as_utc(server.last_seen_utc)
    return seen is not None and (now - seen) <= ONLINE_WINDOW


def _to_server_dto(server: PrivateServer, now: datetime) -> ServerDto:
    agent_dto = None
    if server.agent_status is not None:
        st = server.agent_status
        online = _is_server_online(server, now)
        effective_status = st.status if online else "offline"
        agent_dto = AgentStatusDto(
            status=effective_status,
            agent_version=st.agent_version,
            frpc_running=st.frpc_running and online,
            active_proxies=st.active_proxies if online else 0,
            config_hash=st.config_hash,
            last_error=st.last_error,
            last_heartbeat_utc=_as_utc(st.last_heartbeat_utc),
        )

    return ServerDto(
        id=server.id,
        name=server.name,
        description=server.description,
        is_enabled=server.is_enabled,
        is_online=_is_server_online(server, now),
        last_seen_utc=_as_utc(server.last_seen_utc),
        created_utc=_as_utc(server.created_utc) or now,
        tunnel_count=len(server.tunnels),
        agent_status=agent_dto,
    )


def _to_tunnel_dto(tunnel: Tunnel, server_name: str, access_token: str | None = None) -> TunnelDto:
    return TunnelDto(
        id=tunnel.id,
        name=tunnel.name,
        server_id=tunnel.server_id,
        server_name=server_name,
        protocol=tunnel.protocol,
        public_host=tunnel.public_host,
        public_port=tunnel.public_port,
        local_host=tunnel.local_host,
        local_port=tunnel.local_port,
        auth_mode=getattr(tunnel, "auth_mode", "none"),
        allowed_cidrs=getattr(tunnel, "allowed_cidrs", None),
        access_token=access_token,
        is_enabled=tunnel.is_enabled,
        created_utc=_as_utc(tunnel.created_utc) or utcnow(),
    )


def _record_audit(
    db: Session,
    action: str,
    target_type: str,
    target_id: str | None = None,
    detail: str | None = None,
    actor: str = "admin",
) -> None:
    db.add(
        AuditLog(
            actor=actor,
            action=action,
            target_type=target_type,
            target_id=target_id,
            detail=detail,
            created_utc=utcnow(),
        )
    )


def _ensure_tunnel_columns(engine) -> None:
    with engine.begin() as conn:
        cols = {row[1] for row in conn.execute(text("PRAGMA table_info(tunnels)")).fetchall()}
        if "auth_mode" not in cols:
            conn.execute(text("ALTER TABLE tunnels ADD COLUMN auth_mode VARCHAR(20) NOT NULL DEFAULT 'none'"))
        if "auth_token_hash" not in cols:
            conn.execute(text("ALTER TABLE tunnels ADD COLUMN auth_token_hash VARCHAR(64)"))
        if "allowed_cidrs" not in cols:
            conn.execute(text("ALTER TABLE tunnels ADD COLUMN allowed_cidrs TEXT"))


def _sync_traefik(db: Session, settings: Settings) -> None:
    http_tunnels = db.scalars(
        select(Tunnel)
        .join(PrivateServer, Tunnel.server_id == PrivateServer.id)
        .where(
            Tunnel.protocol == "http",
            Tunnel.is_enabled.is_(True),
            PrivateServer.is_enabled.is_(True),
        )
    ).all()
    write_traefik_config(http_tunnels, settings)
    if write_caddy_config(http_tunnels, settings) is not None:
        reload_caddy(settings)


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or Settings.from_env()
    engine = build_engine(cfg.database_path)
    session_factory = create_session_factory(engine)
    hub = RealtimeHub()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        Base.metadata.create_all(bind=engine)
        _ensure_tunnel_columns(engine)
        with session_factory() as db:
            write_traefik_agent_config(cfg)
            _sync_traefik(db, cfg)
        yield
        engine.dispose()

    app = FastAPI(title="TunnelGate Control Plane", version="0.2.0", lifespan=lifespan)

    def get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    def require_admin(x_admin_key: str | None = Header(default=None, alias="X-Admin-Key")) -> None:
        if not verify_admin_key(cfg.admin_key, x_admin_key):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid admin key")

    def require_agent_server(
        authorization: str | None = Header(default=None, alias="Authorization"),
        db: Session = Depends(get_db),
    ) -> PrivateServer:
        if not authorization or not authorization.lower().startswith("bearer "):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token")
        raw_token = authorization[7:].strip()
        if not raw_token:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token")

        server = db.scalar(
            select(PrivateServer)
            .options(joinedload(PrivateServer.tunnels), joinedload(PrivateServer.agent_status))
            .where(PrivateServer.token_hash == hash_token(raw_token), PrivateServer.is_enabled.is_(True))
        )
        if server is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or disabled server token")
        return server

    @app.get("/healthz")
    def healthz():
        return {"status": "ok", "version": "0.2.0"}

    @app.get("/internal/tunnel-auth")
    def internal_tunnel_auth(
        x_forwarded_host: str | None = Header(default=None, alias="X-Forwarded-Host"),
        authorization: str | None = Header(default=None, alias="Authorization"),
        db: Session = Depends(get_db),
    ):
        host = (x_forwarded_host or "").split(",")[0].split(":")[0].strip().lower()
        if not host:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing forwarded host")

        tunnel = db.scalar(
            select(Tunnel)
            .join(PrivateServer, Tunnel.server_id == PrivateServer.id)
            .where(
                Tunnel.protocol == "http",
                Tunnel.public_host == host,
                Tunnel.is_enabled.is_(True),
                PrivateServer.is_enabled.is_(True),
            )
        )
        if tunnel is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Tunnel not active")

        if tunnel.auth_mode != "bearer":
            return {"status": "ok"}

        if not authorization or not authorization.lower().startswith("bearer "):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token")

        raw_token = authorization[7:].strip()
        if not raw_token or not tunnel.auth_token_hash:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid tunnel token")

        if not hmac.compare_digest(hash_token(raw_token), tunnel.auth_token_hash):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid tunnel token")

        return {"status": "ok"}

    def _authenticate_frps_server(db: Session, server_id: str | None, metas: dict | None) -> PrivateServer | None:
        if not server_id or not isinstance(metas, dict):
            return None
        raw_token = metas.get("token")
        if not isinstance(raw_token, str) or not raw_token.strip():
            return None
        server = db.scalar(
            select(PrivateServer)
            .options(joinedload(PrivateServer.tunnels))
            .where(PrivateServer.id == server_id.strip(), PrivateServer.is_enabled.is_(True))
        )
        if server is None:
            return None
        if not hmac.compare_digest(hash_token(raw_token.strip()), server.token_hash):
            return None
        return server

    @app.post("/internal/frps-plugin")
    async def internal_frps_plugin(
        request: Request,
        op: str = Query(default=""),
        db: Session = Depends(get_db),
    ):
        try:
            body = await request.json()
        except Exception:
            return {"reject": True, "reject_reason": "Invalid JSON payload"}

        content = body.get("content") if isinstance(body, dict) else None
        if not isinstance(content, dict):
            return {"reject": True, "reject_reason": "Missing content"}

        if op == "Login":
            server = _authenticate_frps_server(db, content.get("user"), content.get("metas"))
            if server is None:
                return {"reject": True, "reject_reason": "Invalid or disabled server credentials"}
            return {"reject": False, "unchange": True}

        if op == "NewProxy":
            user_info = content.get("user")
            if not isinstance(user_info, dict):
                return {"reject": True, "reject_reason": "Missing user info"}
            server = _authenticate_frps_server(db, user_info.get("user"), user_info.get("metas"))
            if server is None:
                return {"reject": True, "reject_reason": "Invalid or disabled server credentials"}

            proxy_type = str(content.get("proxy_type") or "").strip().lower()
            if proxy_type not in ("http", "tcp"):
                return {"reject": True, "reject_reason": f"Unsupported proxy type: {proxy_type}"}

            raw_proxy_name = str(content.get("proxy_name") or "").strip()
            prefix = f"{server.id}."
            proxy_name = raw_proxy_name[len(prefix):] if raw_proxy_name.startswith(prefix) else raw_proxy_name

            matched_tunnel = None
            for t in server.tunnels:
                expected_name = f"tg-{t.id.replace('-', '')}"
                if t.is_enabled and t.protocol == proxy_type and proxy_name == expected_name:
                    matched_tunnel = t
                    break

            if matched_tunnel is None:
                return {"reject": True, "reject_reason": "Proxy not authorized for this server"}

            if proxy_type == "http":
                domains = content.get("custom_domains")
                if (
                    not isinstance(domains, list)
                    or len(domains) != 1
                    or str(domains[0]).strip().lower() != (matched_tunnel.public_host or "").lower()
                ):
                    return {"reject": True, "reject_reason": "Domain not authorized for this proxy"}
            else:
                remote_port = content.get("remote_port")
                if remote_port != matched_tunnel.public_port:
                    return {"reject": True, "reject_reason": "Remote port not authorized for this proxy"}

            return {"reject": False, "unchange": True}

        return {"reject": True, "reject_reason": f"Unsupported plugin op: {op}"}

    # ---------------- Agent Endpoints ----------------

    @app.get("/agent/config", response_class=PlainTextResponse)
    async def agent_config(
        authorization: str | None = Header(default=None, alias="Authorization"),
        server: PrivateServer = Depends(require_agent_server),
        db: Session = Depends(get_db),
    ):
        now = utcnow()
        server.last_seen_utc = now
        tunnels = sorted(server.tunnels, key=lambda t: t.created_utc)
        raw_token = authorization[7:].strip() if authorization and authorization.lower().startswith("bearer ") else ""
        toml_text, config_hash = build_client_config(
            tunnels,
            cfg,
            server_id=server.id,
            server_token=raw_token or None,
        )
        db.commit()
        return PlainTextResponse(
            content=toml_text,
            headers={"X-Config-Hash": config_hash},
        )

    @app.post("/agent/heartbeat")
    async def agent_heartbeat(
        payload: HeartbeatRequest,
        server: PrivateServer = Depends(require_agent_server),
        db: Session = Depends(get_db),
    ):
        now = utcnow()
        server.last_seen_utc = now
        derived_status = "online" if payload.frpc_running else "degraded"

        agent_status = server.agent_status
        if agent_status is None:
            agent_status = AgentStatus(server_id=server.id)
            db.add(agent_status)

        agent_status.status = derived_status
        agent_status.agent_version = payload.agent_version
        agent_status.frpc_running = payload.frpc_running
        agent_status.active_proxies = payload.active_proxies
        agent_status.config_hash = payload.config_hash
        agent_status.last_error = payload.last_error
        agent_status.last_heartbeat_utc = now

        db.commit()
        await hub.broadcast("heartbeat", {"server_id": server.id, "status": derived_status})
        return {"status": "ok", "server_time_utc": now.isoformat()}

    # ---------------- Admin API ----------------

    @app.get("/api/overview", response_model=OverviewDto, dependencies=[Depends(require_admin)])
    def get_overview(db: Session = Depends(get_db)):
        now = utcnow()
        servers = db.scalars(select(PrivateServer)).all()
        tunnels = db.scalars(select(Tunnel)).all()
        return OverviewDto(
            servers=len(servers),
            online=sum(1 for s in servers if _is_server_online(s, now)),
            tunnels=len(tunnels),
            active_tunnels=sum(1 for t in tunnels if t.is_enabled),
            http_tunnels=sum(1 for t in tunnels if t.protocol == "http"),
            tcp_tunnels=sum(1 for t in tunnels if t.protocol == "tcp"),
        )

    @app.get("/api/servers", response_model=list[ServerDto], dependencies=[Depends(require_admin)])
    def list_servers(db: Session = Depends(get_db)):
        now = utcnow()
        servers = (
            db.scalars(
                select(PrivateServer)
                .options(joinedload(PrivateServer.tunnels), joinedload(PrivateServer.agent_status))
                .order_by(PrivateServer.created_utc.desc())
            )
            .unique()
            .all()
        )
        return [_to_server_dto(s, now) for s in servers]

    @app.post("/api/servers", response_model=CreateServerResponse, dependencies=[Depends(require_admin)])
    async def create_server(request: CreateServerRequest, db: Session = Depends(get_db)):
        name = request.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="Server name is required.")

        raw_token = generate_token()
        server = PrivateServer(
            name=name,
            description=request.description.strip() if request.description else None,
            token_hash=hash_token(raw_token),
            is_enabled=True,
            created_utc=utcnow(),
        )
        db.add(server)
        db.flush()
        _record_audit(db, "server.create", "server", server.id, f"Created server '{server.name}'")
        db.commit()
        await hub.broadcast("servers_updated", {"server_id": server.id})
        return CreateServerResponse(
            server_id=server.id,
            name=server.name,
            registration_token=raw_token,
        )

    @app.patch("/api/servers/{server_id}", response_model=ServerDto, dependencies=[Depends(require_admin)])
    async def update_server(server_id: str, request: UpdateServerRequest, db: Session = Depends(get_db)):
        server = db.scalar(
            select(PrivateServer)
            .options(joinedload(PrivateServer.tunnels), joinedload(PrivateServer.agent_status))
            .where(PrivateServer.id == server_id)
        )
        if server is None:
            raise HTTPException(status_code=404, detail="Server not found.")

        if request.name is not None:
            cleaned = request.name.strip()
            if not cleaned:
                raise HTTPException(status_code=400, detail="Server name cannot be empty.")
            server.name = cleaned
        if request.description is not None:
            server.description = request.description.strip() or None
        if request.is_enabled is not None:
            server.is_enabled = request.is_enabled

        _record_audit(db, "server.update", "server", server.id, f"Updated server '{server.name}'")
        db.commit()
        if request.is_enabled is not None:
            _sync_traefik(db, cfg)
            await hub.broadcast("tunnels_updated", {"server_id": server.id})
        await hub.broadcast("servers_updated", {"server_id": server.id})
        return _to_server_dto(server, utcnow())

    @app.post(
        "/api/servers/{server_id}/rotate-token",
        response_model=CreateServerResponse,
        dependencies=[Depends(require_admin)],
    )
    async def rotate_server_token(server_id: str, db: Session = Depends(get_db)):
        server = db.get(PrivateServer, server_id)
        if server is None:
            raise HTTPException(status_code=404, detail="Server not found.")

        raw_token = generate_token()
        server.token_hash = hash_token(raw_token)
        _record_audit(db, "server.rotate_token", "server", server.id, f"Rotated token for '{server.name}'")
        db.commit()
        await hub.broadcast("servers_updated", {"server_id": server.id})
        return CreateServerResponse(
            server_id=server.id,
            name=server.name,
            registration_token=raw_token,
        )

    @app.delete("/api/servers/{server_id}", status_code=204, dependencies=[Depends(require_admin)])
    async def delete_server(server_id: str, db: Session = Depends(get_db)):
        server = db.scalar(
            select(PrivateServer)
            .options(joinedload(PrivateServer.tunnels))
            .where(PrivateServer.id == server_id)
        )
        if server is None:
            raise HTTPException(status_code=404, detail="Server not found.")

        name = server.name
        db.delete(server)
        _record_audit(db, "server.delete", "server", server_id, f"Deleted server '{name}'")
        db.commit()
        _sync_traefik(db, cfg)
        await hub.broadcast("servers_updated", {"server_id": server_id})
        await hub.broadcast("tunnels_updated", {})
        return Response(status_code=204)

    @app.get("/api/tunnels", response_model=list[TunnelDto], dependencies=[Depends(require_admin)])
    def list_tunnels(db: Session = Depends(get_db)):
        tunnels = (
            db.scalars(
                select(Tunnel)
                .options(joinedload(Tunnel.server))
                .order_by(Tunnel.created_utc.asc())
            )
            .unique()
            .all()
        )
        return [_to_tunnel_dto(t, t.server.name) for t in tunnels]

    @app.post("/api/tunnels", response_model=TunnelDto, dependencies=[Depends(require_admin)])
    async def create_tunnel(request: CreateTunnelRequest, db: Session = Depends(get_db)):
        server = db.scalar(
            select(PrivateServer).where(PrivateServer.id == request.server_id, PrivateServer.is_enabled.is_(True))
        )
        if server is None:
            raise HTTPException(status_code=400, detail="Server not found or disabled.")

        tunnel = Tunnel(
            server_id=server.id,
            name=request.name.strip(),
            protocol=request.protocol,
            local_host=request.local_host.strip(),
            local_port=request.local_port,
            is_enabled=True,
            created_utc=utcnow(),
        )

        if request.protocol == "http":
            host = (request.public_host or "").strip().lower()
            if not is_valid_hostname(host):
                raise HTTPException(
                    status_code=400,
                    detail="A valid public DNS hostname is required for HTTP tunnels.",
                )
            if cfg.base_domain and host != cfg.base_domain and not host.endswith("." + cfg.base_domain):
                raise HTTPException(
                    status_code=400,
                    detail=f"Hostname must be inside {cfg.base_domain}.",
                )
            if cfg.agent_domain and host == cfg.agent_domain:
                raise HTTPException(
                    status_code=409,
                    detail=f"Hostname {host} is reserved for the agent endpoint.",
                )
            existing = db.scalar(
                select(Tunnel.id).where(Tunnel.protocol == "http", Tunnel.public_host == host)
            )
            if existing is not None:
                raise HTTPException(status_code=409, detail="Hostname already allocated.")
            tunnel.public_host = host
        else:
            used_ports = set(
                db.scalars(
                    select(Tunnel.public_port).where(
                        Tunnel.protocol == "tcp",
                        Tunnel.public_port.is_not(None),
                    )
                ).all()
            )
            if request.public_port is not None:
                port = request.public_port
            else:
                port = next(
                    (p for p in range(cfg.public_tcp_start, cfg.public_tcp_end + 1) if p not in used_ports),
                    None,
                )
            if port is None or port < cfg.public_tcp_start or port > cfg.public_tcp_end or port in used_ports:
                raise HTTPException(
                    status_code=409,
                    detail=f"TCP port unavailable. Allowed range: {cfg.public_tcp_start}-{cfg.public_tcp_end}.",
                )
            tunnel.public_port = port

        if request.allowed_cidrs and request.protocol != "http":
            raise HTTPException(
                status_code=400,
                detail="IP allowlist (allowed_cidrs) is supported on HTTP tunnels only.",
            )

        raw_tunnel_token: str | None = None
        if request.auth_mode == "bearer":
            if request.protocol != "http":
                raise HTTPException(status_code=400, detail="Bearer auth is supported on HTTP tunnels only.")
            raw_tunnel_token = generate_token()
            tunnel_token_hash = hash_token(raw_tunnel_token)
        else:
            tunnel_token_hash = None

        tunnel.auth_mode = request.auth_mode
        tunnel.auth_token_hash = tunnel_token_hash
        tunnel.allowed_cidrs = request.allowed_cidrs

        db.add(tunnel)
        db.flush()
        endpoint_desc = tunnel.public_host if tunnel.protocol == "http" else f":{tunnel.public_port}"
        _record_audit(
            db,
            "tunnel.create",
            "tunnel",
            tunnel.id,
            f"Created {tunnel.protocol.upper()} tunnel '{tunnel.name}' ({endpoint_desc} -> {tunnel.local_host}:{tunnel.local_port})",
        )
        db.commit()
        _sync_traefik(db, cfg)
        await hub.broadcast("tunnels_updated", {"tunnel_id": tunnel.id})
        return _to_tunnel_dto(tunnel, server.name, access_token=raw_tunnel_token)

    @app.patch("/api/tunnels/{tunnel_id}", response_model=TunnelDto, dependencies=[Depends(require_admin)])
    async def update_tunnel(tunnel_id: str, request: UpdateTunnelRequest, db: Session = Depends(get_db)):
        tunnel = db.scalar(
            select(Tunnel).options(joinedload(Tunnel.server)).where(Tunnel.id == tunnel_id)
        )
        if tunnel is None:
            raise HTTPException(status_code=404, detail="Tunnel not found.")

        if request.name is not None:
            cleaned = request.name.strip()
            if not cleaned:
                raise HTTPException(status_code=400, detail="Tunnel name cannot be empty.")
            tunnel.name = cleaned
        if request.local_host is not None:
            tunnel.local_host = request.local_host.strip()
        if request.local_port is not None:
            tunnel.local_port = request.local_port
        if request.allowed_cidrs and request.protocol != "http":
            raise HTTPException(
                status_code=400,
                detail="IP allowlist (allowed_cidrs) is supported on HTTP tunnels only.",
            )

        raw_tunnel_token: str | None = None
        if request.auth_mode is not None:
            if request.auth_mode == "bearer" and tunnel.protocol != "http":
                raise HTTPException(status_code=400, detail="Bearer auth is supported on HTTP tunnels only.")
            if request.auth_mode == "bearer" and tunnel.auth_mode != "bearer":
                raw_tunnel_token = generate_token()
                tunnel.auth_token_hash = hash_token(raw_tunnel_token)
            elif request.auth_mode == "none":
                tunnel.auth_token_hash = None
            tunnel.auth_mode = request.auth_mode
        if "allowed_cidrs" in request.model_fields_set:
            if request.allowed_cidrs and tunnel.protocol != "http":
                raise HTTPException(
                    status_code=400,
                    detail="IP allowlist (allowed_cidrs) is supported on HTTP tunnels only.",
                )
            tunnel.allowed_cidrs = request.allowed_cidrs
        if request.is_enabled is not None:
            tunnel.is_enabled = request.is_enabled

        _record_audit(db, "tunnel.update", "tunnel", tunnel.id, f"Updated tunnel '{tunnel.name}'")
        db.commit()
        _sync_traefik(db, cfg)
        await hub.broadcast("tunnels_updated", {"tunnel_id": tunnel.id})
        return _to_tunnel_dto(tunnel, tunnel.server.name, access_token=raw_tunnel_token)

    @app.post("/api/tunnels/{tunnel_id}/rotate-token", response_model=TunnelDto, dependencies=[Depends(require_admin)])
    async def rotate_tunnel_token(tunnel_id: str, db: Session = Depends(get_db)):
        tunnel = db.scalar(
            select(Tunnel).options(joinedload(Tunnel.server)).where(Tunnel.id == tunnel_id)
        )
        if tunnel is None:
            raise HTTPException(status_code=404, detail="Tunnel not found.")
        if tunnel.protocol != "http" or tunnel.auth_mode != "bearer":
            raise HTTPException(status_code=400, detail="Bearer auth is not enabled on this tunnel.")

        raw_tunnel_token = generate_token()
        tunnel.auth_token_hash = hash_token(raw_tunnel_token)
        _record_audit(db, "tunnel.rotate_token", "tunnel", tunnel.id, f"Rotated tunnel token for '{tunnel.name}'")
        db.commit()
        return _to_tunnel_dto(tunnel, tunnel.server.name, access_token=raw_tunnel_token)

    @app.delete("/api/tunnels/{tunnel_id}", status_code=204, dependencies=[Depends(require_admin)])
    async def delete_tunnel(tunnel_id: str, db: Session = Depends(get_db)):
        tunnel = db.get(Tunnel, tunnel_id)
        if tunnel is None:
            raise HTTPException(status_code=404, detail="Tunnel not found.")

        name = tunnel.name
        db.delete(tunnel)
        _record_audit(db, "tunnel.delete", "tunnel", tunnel_id, f"Deleted tunnel '{name}'")
        db.commit()
        _sync_traefik(db, cfg)
        await hub.broadcast("tunnels_updated", {"tunnel_id": tunnel_id})
        return Response(status_code=204)

    @app.get("/api/audit-logs", response_model=list[AuditLogDto], dependencies=[Depends(require_admin)])
    def list_audit_logs(
        limit: int = Query(default=50, ge=1, le=200),
        db: Session = Depends(get_db),
    ):
        rows = db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)).all()
        return [
            AuditLogDto(
                id=r.id,
                actor=r.actor,
                action=r.action,
                target_type=r.target_type,
                target_id=r.target_id,
                detail=r.detail,
                created_utc=_as_utc(r.created_utc) or utcnow(),
            )
            for r in rows
        ]

    # ---------------- Real-time WebSocket ----------------

    @app.websocket("/ws")
    async def websocket_endpoint(websocket: WebSocket):
        await websocket.accept()
        try:
            auth_msg = await websocket.receive_json()
            supplied_key = auth_msg.get("admin_key") if isinstance(auth_msg, dict) else None
            if not verify_admin_key(cfg.admin_key, supplied_key):
                await websocket.close(code=4401, reason="Unauthorized")
                return

            await hub.connect(websocket)
            await websocket.send_json({"type": "connected", "payload": {"version": "0.2.0"}})

            while True:
                msg = await websocket.receive_text()
                if msg == "ping":
                    await websocket.send_text("pong")
        except WebSocketDisconnect:
            pass
        finally:
            await hub.disconnect(websocket)

    # ---------------- Static React Dashboard (SPA) ----------------

    static_path = Path(cfg.static_dir)
    if (static_path / "index.html").is_file():
        assets_dir = static_path / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str):
            if full_path.startswith(("api/", "agent/", "internal/", "ws")):
                raise HTTPException(status_code=404, detail="Not found")
            candidate = static_path / full_path
            if full_path and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(static_path / "index.html")

    return app


app = create_app()
