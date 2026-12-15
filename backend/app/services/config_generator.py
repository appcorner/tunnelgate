import hashlib
import os
from pathlib import Path
from typing import Iterable

from ..config import Settings
from ..models import Tunnel


def _escape_toml(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def build_client_config(tunnels: Iterable[Tunnel], settings: Settings) -> tuple[str, str]:
    lines: list[str] = [
        f'serverAddr = "{_escape_toml(settings.frp_server_addr)}"',
        f"serverPort = {settings.frp_server_port}",
        "loginFailExit = false",
        "",
        "[auth]",
        'method = "token"',
        f'token = "{_escape_toml(settings.frp_token)}"',
        "",
        "[transport]",
        'protocol = "tcp"',
        "tls.enable = true",
        "",
    ]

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
        (t for t in http_tunnels if t.is_enabled and t.protocol == "http" and t.public_host),
        key=lambda t: t.public_host or "",
    )

    lines: list[str] = ["http:"]
    if enabled_tunnels:
        lines.append("  routers:")
        for tunnel in enabled_tunnels:
            key = "tg-" + tunnel.id.replace("-", "")
            lines.append(f"    {key}:")
            lines.append(f'      rule: "Host(`{tunnel.public_host}`)"')
            lines.append("      entryPoints: [websecure]")
            lines.append("      service: frps-http")
            lines.append("      tls:")
            lines.append("        certResolver: le")
    else:
        lines.append("  routers: {}")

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
