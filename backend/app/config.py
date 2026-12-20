import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    admin_key: str
    frp_token: str
    frp_server_addr: str
    frp_server_port: int
    public_tcp_start: int
    public_tcp_end: int
    base_domain: str
    agent_domain: str
    traefik_dynamic_dir: str
    database_path: str
    static_dir: str
    caddy_config_dir: str = ""
    caddy_upstream_frps: str = "tunnelgate-frps:8080"
    caddy_upstream_api: str = "tunnelgate-api:8080"
    caddy_admin_url: str = ""
    caddy_main_caddyfile: str = ""

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            admin_key=os.getenv("TG_ADMIN_KEY", ""),
            frp_token=os.getenv("TG_FRP_TOKEN", ""),
            frp_server_addr=os.getenv("TG_FRP_SERVER_ADDR", "127.0.0.1"),
            frp_server_port=int(os.getenv("TG_FRP_SERVER_PORT", "7000")),
            public_tcp_start=int(os.getenv("TG_PUBLIC_TCP_START", "10000")),
            public_tcp_end=int(os.getenv("TG_PUBLIC_TCP_END", "10100")),
            base_domain=os.getenv("TG_BASE_DOMAIN", "").strip().lower(),
            agent_domain=os.getenv("TG_AGENT_DOMAIN", "").strip().lower(),
            traefik_dynamic_dir=os.getenv("TG_TRAEFIK_DYNAMIC_DIR", ""),
            database_path=os.getenv("TG_DATABASE_PATH", "./data/tunnelgate.db"),
            static_dir=os.getenv(
                "TG_STATIC_DIR",
                str(Path(__file__).resolve().parent.parent / "static"),
            ),
            caddy_config_dir=os.getenv("TG_CADDY_CONFIG_DIR", "").strip(),
            caddy_upstream_frps=os.getenv("TG_CADDY_UPSTREAM_FRPS", "tunnelgate-frps:8080").strip() or "tunnelgate-frps:8080",
            caddy_upstream_api=os.getenv("TG_CADDY_UPSTREAM_API", "tunnelgate-api:8080").strip() or "tunnelgate-api:8080",
            caddy_admin_url=os.getenv("TG_CADDY_ADMIN_URL", "").strip().rstrip("/"),
            caddy_main_caddyfile=os.getenv("TG_CADDY_MAIN_CADDYFILE", "").strip(),
        )
