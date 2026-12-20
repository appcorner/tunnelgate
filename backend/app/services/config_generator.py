import hashlib
import logging
import os
from pathlib import Path
from typing import Iterable
import urllib.error
import urllib.request

from ..config import Settings
from ..models import Tunnel
from ..security import is_valid_hostname

logger = logging.getLogger(__name__)


def _escape_toml(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def build_client_config(
    tunnels: Iterable[Tunnel],
    settings: Settings,
    *,
    server_id: str | None = None,
    server_token: str | None = None,
) -> tuple[str, str]:
    lines: list[str] = [
        f'serverAddr = "{_escape_toml(settings.frp_server_addr)}"',
        f"serverPort = {settings.frp_server_port}",
        "loginFailExit = false",
    ]
    if server_id and server_token:
        lines.extend(
            [
                f'user = "{_escape_toml(server_id)}"',
                "",
                "[metadatas]",
                f'token = "{_escape_toml(server_token)}"',
            ]
        )
    else:
        lines.extend(
            [
                "",
                "[auth]",
                'method = "token"',
                f'token = "{_escape_toml(settings.frp_token)}"',
            ]
        )

    lines.extend(
        [
            "",
            "[transport]",
            'protocol = "tcp"',
            "tls.enable = true",
            "",
        ]
    )

    for tunnel in tunnels:
        if not tunnel.is_enabled:
            continue
        clean_id = tunnel.id.replace("-", "")
        lines.append("[[proxies]]")
        lines.append(f'name = "tg-{clean_id}"')
        lines.append(f'type = "{tunnel.protocol}"')
        lines.append(f'localIP = "{_escape_toml(tunnel.local_host)}"')
        lines.append(f"localPort = {tunnel.local_port}")
        if tunnel.protocol == "http":
            lines.append(f'customDomains = ["{_escape_toml(tunnel.public_host or "")}"]')
        else:
            lines.append(f"remotePort = {tunnel.public_port}")
        lines.append("")

    content = "\n".join(lines)
    config_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
    return content, config_hash


def write_traefik_config(http_tunnels: Iterable[Tunnel], settings: Settings) -> Path | None:
    target_dir = settings.traefik_dynamic_dir.strip()
    if not target_dir:
        return None

    dir_path = Path(target_dir)
    dir_path.mkdir(parents=True, exist_ok=True)

    enabled_tunnels = sorted(
        (
            t
            for t in http_tunnels
            if t.is_enabled and t.protocol == "http" and t.public_host and is_valid_hostname(t.public_host)
        ),
        key=lambda t: t.public_host or "",
    )

    lines: list[str] = ["http:"]
    middlewares: dict[str, list[str]] = {}
    if enabled_tunnels:
        lines.append("  routers:")
        for tunnel in enabled_tunnels:
            clean_id = tunnel.id.replace("-", "")
            key = f"tg-{clean_id}"
            router_mws: list[str] = []
            if tunnel.allowed_cidrs:
                mw_name = f"ip-{clean_id}"
                cidrs = [c.strip() for c in tunnel.allowed_cidrs.split(",") if c.strip()]
                if cidrs:
                    middlewares[mw_name] = [
                        f"    {mw_name}:",
                        "      ipAllowList:",
                        "        sourceRange:",
                        *[f'          - "{c}"' for c in cidrs],
                    ]
                    router_mws.append(mw_name)
            if getattr(tunnel, "auth_mode", "none") == "bearer":
                router_mws.append("tunnelgate-forward-auth")

            lines.append(f"    {key}:")
            lines.append(f'      rule: "Host(`{tunnel.public_host}`)"')
            lines.append("      entryPoints: [websecure]")
            if router_mws:
                lines.append(f"      middlewares: [{', '.join(router_mws)}]")
            lines.append("      service: frps-http")
            lines.append("      tls:")
            lines.append("        certResolver: le")
    else:
        lines.append("  routers: {}")

    if enabled_tunnels and (
        middlewares or any(getattr(t, "auth_mode", "none") == "bearer" for t in enabled_tunnels)
    ):
        lines.append("  middlewares:")
        if any(getattr(t, "auth_mode", "none") == "bearer" for t in enabled_tunnels):
            lines.extend(
                [
                    "    tunnelgate-forward-auth:",
                    "      forwardAuth:",
                    '        address: "http://tunnelgate:8080/internal/tunnel-auth"',
                    "        trustForwardHeader: false",
                ]
            )
        for mw_lines in middlewares.values():
            lines.extend(mw_lines)

    lines.extend(
        [
            "  services:",
            "    frps-http:",
            "      loadBalancer:",
            "        servers:",
            '          - url: "http://frps:8080"',
            "",
        ]
    )

    output_path = dir_path / "tunnels.yml"
    temp_path = dir_path / "tunnels.yml.tmp"
    temp_path.write_text("\n".join(lines), encoding="utf-8")
    os.replace(temp_path, output_path)
    return output_path


def write_traefik_agent_config(settings: Settings) -> Path | None:
    target_dir = settings.traefik_dynamic_dir.strip()
    agent_domain = settings.agent_domain.strip().lower()
    if not target_dir or not agent_domain:
        return None
    if not is_valid_hostname(agent_domain):
        raise ValueError(f"Invalid AGENT_DOMAIN hostname: {agent_domain}")

    dir_path = Path(target_dir)
    dir_path.mkdir(parents=True, exist_ok=True)

    lines = [
        "http:",
        "  routers:",
        "    tunnelgate-agent-api:",
        f'      rule: "Host(`{agent_domain}`) && (Path(`/agent/config`) || Path(`/agent/heartbeat`))"',
        "      entryPoints: [websecure]",
        "      service: tunnelgate-api",
        "      tls:",
        "        certResolver: le",
        "  services:",
        "    tunnelgate-api:",
        "      loadBalancer:",
        "        servers:",
        '          - url: "http://tunnelgate:8080"',
        "",
    ]

    output_path = dir_path / "agent.yml"
    temp_path = dir_path / "agent.yml.tmp"
    temp_path.write_text("\n".join(lines), encoding="utf-8")
    os.replace(temp_path, output_path)
    return output_path


def build_caddy_config(http_tunnels: Iterable[Tunnel], settings: Settings) -> str:
    upstream_api = settings.caddy_upstream_api.strip() or "tunnelgate-api:8080"
    upstream_frps = settings.caddy_upstream_frps.strip() or "tunnelgate-frps:8080"
    agent_domain = settings.agent_domain.strip().lower()

    lines: list[str] = [
        "# Auto-generated by TunnelGate Control Plane. Do not edit manually.",
        "",
    ]

    if agent_domain:
        if not is_valid_hostname(agent_domain):
            raise ValueError(f"Invalid AGENT_DOMAIN hostname: {agent_domain}")
        lines.extend(
            [
                f"{agent_domain} {{",
                "    @agent path /agent/config /agent/heartbeat",
                "    handle @agent {",
                f"        reverse_proxy {upstream_api}",
                "    }",
                "    handle {",
                '        respond "Forbidden" 403',
                "    }",
                "}",
                "",
            ]
        )

    enabled_tunnels = sorted(
        (
            t
            for t in http_tunnels
            if t.is_enabled and t.protocol == "http" and t.public_host and is_valid_hostname(t.public_host)
        ),
        key=lambda t: t.public_host or "",
    )

    for tunnel in enabled_tunnels:
        lines.append(f"{tunnel.public_host} {{")
        if tunnel.allowed_cidrs:
            cidrs = [c.strip() for c in tunnel.allowed_cidrs.split(",") if c.strip()]
            if cidrs:
                lines.append(f"    @blocked not remote_ip {' '.join(cidrs)}")
                lines.append('    respond @blocked "Forbidden" 403')
        if getattr(tunnel, "auth_mode", "none") == "bearer":
            lines.extend(
                [
                    f"    forward_auth {upstream_api} {{",
                    "        uri /internal/tunnel-auth",
                    "        header_up X-Forwarded-Host {host}",
                    "    }",
                ]
            )
        lines.extend(
            [
                f"    reverse_proxy {upstream_frps} {{",
                "        flush_interval -1",
                "    }",
                "}",
                "",
            ]
        )

    return "\n".join(lines)


def write_caddy_config(http_tunnels: Iterable[Tunnel], settings: Settings) -> Path | None:
    target_dir = settings.caddy_config_dir.strip()
    if not target_dir:
        return None

    dir_path = Path(target_dir)
    dir_path.mkdir(parents=True, exist_ok=True)

    content = build_caddy_config(http_tunnels, settings)
    output_path = dir_path / "tunnelgate.caddy"
    temp_path = dir_path / "tunnelgate.caddy.tmp"
    temp_path.write_text(content, encoding="utf-8")
    os.replace(temp_path, output_path)
    return output_path


def reload_caddy(settings: Settings) -> bool:
    admin_url = settings.caddy_admin_url.strip().rstrip("/")
    main_caddyfile = settings.caddy_main_caddyfile.strip()
    if not admin_url or not main_caddyfile:
        return False

    caddyfile_path = Path(main_caddyfile)
    if not caddyfile_path.is_file():
        logger.warning("Caddy main Caddyfile not found: %s", main_caddyfile)
        return False

    data = caddyfile_path.read_bytes()
    req = urllib.request.Request(
        f"{admin_url}/load",
        data=data,
        headers={"Content-Type": "text/caddyfile"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return 200 <= resp.status < 300
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        logger.warning("Failed to reload Caddy via %s/load: %s", admin_url, exc)
        return False
