from pathlib import Path
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


ADMIN_KEY = "super-secret-admin-key-for-testing-123456"
FRP_TOKEN = "super-secret-frp-token-for-testing-123456"


def make_client(tmp_path: Path) -> tuple[TestClient, Path, Path]:
    traefik_dir = tmp_path / "traefik"
    caddy_dir = tmp_path / "caddy"
    settings = Settings(
        admin_key=ADMIN_KEY,
        frp_token=FRP_TOKEN,
        frp_server_addr="203.0.113.10",
        frp_server_port=7000,
        public_tcp_start=10000,
        public_tcp_end=10100,
        base_domain="example.com",
        agent_domain="agent.example.com",
        traefik_dynamic_dir=str(traefik_dir),
        caddy_config_dir=str(caddy_dir),
        database_path=str(tmp_path / "tunnelgate.db"),
        static_dir=str(tmp_path / "no-static"),
    )
    app = create_app(settings)
    return TestClient(app), traefik_dir, caddy_dir


def test_full_lifecycle(tmp_path: Path):
    client, traefik_dir, _caddy_dir = make_client(tmp_path)
    headers = {"X-Admin-Key": ADMIN_KEY}

    with client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/api/overview").status_code == 401
        assert "Host(`agent.example.com`)" in (traefik_dir / "agent.yml").read_text(encoding="utf-8")

        # Create server
        res = client.post(
            "/api/servers",
            headers=headers,
            json={"name": "home-lab", "description": "Private Docker host"},
        )
        assert res.status_code == 200
        server_data = res.json()
        server_id = server_data["server_id"]
        token = server_data["registration_token"]

        # Create HTTP tunnel
        http_res = client.post(
            "/api/tunnels",
            headers=headers,
            json={
                "server_id": server_id,
                "name": "web-app",
                "protocol": "http",
                "public_host": "app.example.com",
                "local_host": "127.0.0.1",
                "local_port": 8080,
            },
        )
        assert http_res.status_code == 200
        assert (traefik_dir / "tunnels.yml").read_text(encoding="utf-8").find("Host(`app.example.com`)") != -1

        # Reject hostname outside base domain
        bad_domain = client.post(
            "/api/tunnels",
            headers=headers,
            json={
                "server_id": server_id,
                "name": "bad",
                "protocol": "http",
                "public_host": "evil.other.org",
                "local_host": "127.0.0.1",
                "local_port": 8080,
            },
        )
        assert bad_domain.status_code == 400

        # Reject hostname reserved for AGENT_DOMAIN
        reserved_domain = client.post(
            "/api/tunnels",
            headers=headers,
            json={
                "server_id": server_id,
                "name": "agent-collision",
                "protocol": "http",
                "public_host": "agent.example.com",
                "local_host": "127.0.0.1",
                "local_port": 8080,
            },
        )
        assert reserved_domain.status_code == 409

        # Create TCP tunnel (auto-assigned port)
        tcp_res = client.post(
            "/api/tunnels",
            headers=headers,
            json={
                "server_id": server_id,
                "name": "postgres-dev",
                "protocol": "tcp",
                "local_host": "127.0.0.1",
                "local_port": 5432,
            },
        )
        assert tcp_res.status_code == 200
        assert tcp_res.json()["public_port"] == 10000

        # Agent config fetch
        cfg_res = client.get("/agent/config", headers={"Authorization": f"Bearer {token}"})
        assert cfg_res.status_code == 200
        assert "X-Config-Hash" in cfg_res.headers
        assert 'customDomains = ["app.example.com"]' in cfg_res.text
        assert "remotePort = 10000" in cfg_res.text

        # Agent heartbeat
        hb_res = client.post(
            "/agent/heartbeat",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "agent_version": "0.2.0",
                "frpc_running": True,
                "active_proxies": 2,
                "config_hash": cfg_res.headers["X-Config-Hash"],
            },
        )
        assert hb_res.status_code == 200

        # Overview reflects online server and 2 active tunnels
        ov = client.get("/api/overview", headers=headers).json()
        assert ov["servers"] == 1
        assert ov["online"] == 1
        assert ov["tunnels"] == 2
        assert ov["http_tunnels"] == 1
        assert ov["tcp_tunnels"] == 1

        # Audit logs recorded
        logs = client.get("/api/audit-logs", headers=headers).json()
        assert len(logs) >= 3

        # Delete server cascades tunnels and updates Traefik
        del_res = client.delete(f"/api/servers/{server_id}", headers=headers)
        assert del_res.status_code == 204
        assert "app.example.com" not in (traefik_dir / "tunnels.yml").read_text(encoding="utf-8")


def test_tunnel_auth_ip_allowlist_and_server_disable(tmp_path: Path):
    client, traefik_dir, caddy_dir = make_client(tmp_path)
    headers = {"X-Admin-Key": ADMIN_KEY}

    with client:
        srv = client.post("/api/servers", headers=headers, json={"name": "mcp-host"}).json()
        server_id = srv["server_id"]

        # Reject invalid local_host with whitespace/newline
        bad_local = client.post(
            "/api/tunnels",
            headers=headers,
            json={
                "server_id": server_id,
                "name": "bad-local",
                "protocol": "http",
                "public_host": "mcp.example.com",
                "local_host": "127.0.0.1\nevil",
                "local_port": 3000,
            },
        )
        assert bad_local.status_code == 422

        # Reject allowed_cidrs on TCP tunnel
        bad_tcp_cidr = client.post(
            "/api/tunnels",
            headers=headers,
            json={
                "server_id": server_id,
                "name": "bad-tcp-cidr",
                "protocol": "tcp",
                "local_host": "127.0.0.1",
                "local_port": 5432,
                "allowed_cidrs": "203.0.113.10/32",
            },
        )
        assert bad_tcp_cidr.status_code == 400

        # Create bearer-protected HTTP tunnel with IP allowlist
        res = client.post(
            "/api/tunnels",
            headers=headers,
            json={
                "server_id": server_id,
                "name": "private-mcp",
                "protocol": "http",
                "public_host": "mcp.example.com",
                "local_host": "127.0.0.1",
                "local_port": 3000,
                "auth_mode": "bearer",
                "allowed_cidrs": "203.0.113.10/32",
            },
        )
        assert res.status_code == 200
        data = res.json()
        tunnel_id = data["id"]
        tunnel_token = data["access_token"]
        assert tunnel_token

        tunnels_yml = (traefik_dir / "tunnels.yml").read_text(encoding="utf-8")
        assert "tunnelgate-forward-auth" in tunnels_yml
        assert "trustForwardHeader: false" in tunnels_yml
        assert "ipAllowList" in tunnels_yml
        assert "203.0.113.10/32" in tunnels_yml

        caddy_conf = (caddy_dir / "tunnelgate.caddy").read_text(encoding="utf-8")
        assert "agent.example.com {" in caddy_conf
        assert "mcp.example.com {" in caddy_conf
        assert "@blocked not remote_ip 203.0.113.10/32" in caddy_conf
        assert "forward_auth tunnelgate-api:8080 {" in caddy_conf
        assert "header_up X-Forwarded-Host {host}" in caddy_conf
        assert "flush_interval -1" in caddy_conf

        # ForwardAuth checks
        assert client.get("/internal/tunnel-auth", headers={"X-Forwarded-Host": "mcp.example.com"}).status_code == 401
        assert (
            client.get(
                "/internal/tunnel-auth",
                headers={"X-Forwarded-Host": "mcp.example.com", "Authorization": "Bearer wrong"},
            ).status_code
            == 401
        )
        assert (
            client.get(
                "/internal/tunnel-auth",
                headers={"X-Forwarded-Host": "mcp.example.com", "Authorization": f"Bearer {tunnel_token}"},
            ).status_code
            == 200
        )

        # Disabling server removes its Traefik route and blocks ForwardAuth
        upd = client.patch(f"/api/servers/{server_id}", headers=headers, json={"is_enabled": False})
        assert upd.status_code == 200
        assert "mcp.example.com" not in (traefik_dir / "tunnels.yml").read_text(encoding="utf-8")
        assert "mcp.example.com" not in (caddy_dir / "tunnelgate.caddy").read_text(encoding="utf-8")
        assert (
            client.get(
                "/internal/tunnel-auth",
                headers={"X-Forwarded-Host": "mcp.example.com", "Authorization": f"Bearer {tunnel_token}"},
            ).status_code
            == 401
        )

        # Re-enabling server restores route and token rotation invalidates old token
        client.patch(f"/api/servers/{server_id}", headers=headers, json={"is_enabled": True})
        rot = client.post(f"/api/tunnels/{tunnel_id}/rotate-token", headers=headers)
        assert rot.status_code == 200
        new_token = rot.json()["access_token"]
        assert new_token and new_token != tunnel_token
        assert (
            client.get(
                "/internal/tunnel-auth",
                headers={"X-Forwarded-Host": "mcp.example.com", "Authorization": f"Bearer {tunnel_token}"},
            ).status_code
            == 401
        )
        assert (
            client.get(
                "/internal/tunnel-auth",
                headers={"X-Forwarded-Host": "mcp.example.com", "Authorization": f"Bearer {new_token}"},
            ).status_code
            == 200
        )

        # Updating allowed_cidrs on HTTP tunnel works without AttributeError (regression test)
        patch_http = client.patch(
            f"/api/tunnels/{tunnel_id}",
            headers=headers,
            json={"allowed_cidrs": "198.51.100.0/24"},
        )
        assert patch_http.status_code == 200
        assert patch_http.json()["allowed_cidrs"] == "198.51.100.0/24"
        assert "@blocked not remote_ip 198.51.100.0/24" in (caddy_dir / "tunnelgate.caddy").read_text(encoding="utf-8")

        # Updating allowed_cidrs on TCP tunnel returns 400 (not 500)
        tcp_srv = client.post(
            "/api/tunnels",
            headers=headers,
            json={
                "server_id": server_id,
                "name": "tcp-no-cidr",
                "protocol": "tcp",
                "local_host": "127.0.0.1",
                "local_port": 5432,
            },
        ).json()
        patch_tcp = client.patch(
            f"/api/tunnels/{tcp_srv['id']}",
            headers=headers,
            json={"allowed_cidrs": "198.51.100.0/24"},
        )
        assert patch_tcp.status_code == 400


def test_frps_http_plugin_per_server_auth(tmp_path: Path):
    client, _traefik_dir, _caddy_dir = make_client(tmp_path)
    headers = {"X-Admin-Key": ADMIN_KEY}

    with client:
        srv1 = client.post("/api/servers", headers=headers, json={"name": "home-pc"}).json()
        srv2 = client.post("/api/servers", headers=headers, json={"name": "colab-tmp"}).json()
        s1_id, s1_tok = srv1["server_id"], srv1["registration_token"]
        s2_id, s2_tok = srv2["server_id"], srv2["registration_token"]

        http_t = client.post(
            "/api/tunnels",
            headers=headers,
            json={
                "server_id": s1_id,
                "name": "mcp",
                "protocol": "http",
                "public_host": "mcp.example.com",
                "local_host": "127.0.0.1",
                "local_port": 3000,
            },
        ).json()
        tcp_t = client.post(
            "/api/tunnels",
            headers=headers,
            json={
                "server_id": s1_id,
                "name": "db",
                "protocol": "tcp",
                "local_host": "127.0.0.1",
                "local_port": 5432,
            },
        ).json()

        # Client config uses per-server identity & token (no shared FRP_TOKEN)
        cfg_res = client.get("/agent/config", headers={"Authorization": f"Bearer {s1_tok}"})
        assert cfg_res.status_code == 200
        assert f'user = "{s1_id}"' in cfg_res.text
        assert f'token = "{s1_tok}"' in cfg_res.text
        assert FRP_TOKEN not in cfg_res.text

        # Login checks
        ok_login = client.post(
            "/internal/frps-plugin?op=Login",
            json={"content": {"user": s1_id, "metas": {"token": s1_tok}}},
        ).json()
        assert ok_login["reject"] is False

        bad_login = client.post(
            "/internal/frps-plugin?op=Login",
            json={"content": {"user": s1_id, "metas": {"token": s2_tok}}},
        ).json()
        assert bad_login["reject"] is True

        # NewProxy checks (authorized HTTP & TCP)
        http_proxy_name = f"{s1_id}.tg-{http_t['id'].replace('-', '')}"
        tcp_proxy_name = f"{s1_id}.tg-{tcp_t['id'].replace('-', '')}"

        assert (
            client.post(
                "/internal/frps-plugin?op=NewProxy",
                json={
                    "content": {
                        "user": {"user": s1_id, "metas": {"token": s1_tok}},
                        "proxy_name": http_proxy_name,
                        "proxy_type": "http",
                        "custom_domains": ["mcp.example.com"],
                    }
                },
            ).json()["reject"]
            is False
        )
        assert (
            client.post(
                "/internal/frps-plugin?op=NewProxy",
                json={
                    "content": {
                        "user": {"user": s1_id, "metas": {"token": s1_tok}},
                        "proxy_name": tcp_proxy_name,
                        "proxy_type": "tcp",
                        "remote_port": tcp_t["public_port"],
                    }
                },
            ).json()["reject"]
            is False
        )

        # Reject spoofed domain, wrong port, or cross-server hijack
        assert (
            client.post(
                "/internal/frps-plugin?op=NewProxy",
                json={
                    "content": {
                        "user": {"user": s1_id, "metas": {"token": s1_tok}},
                        "proxy_name": http_proxy_name,
                        "proxy_type": "http",
                        "custom_domains": ["evil.example.com"],
                    }
                },
            ).json()["reject"]
            is True
        )
        assert (
            client.post(
                "/internal/frps-plugin?op=NewProxy",
                json={
                    "content": {
                        "user": {"user": s1_id, "metas": {"token": s1_tok}},
                        "proxy_name": tcp_proxy_name,
                        "proxy_type": "tcp",
                        "remote_port": 10099,
                    }
                },
            ).json()["reject"]
            is True
        )
        assert (
            client.post(
                "/internal/frps-plugin?op=NewProxy",
                json={
                    "content": {
                        "user": {"user": s2_id, "metas": {"token": s2_tok}},
                        "proxy_name": http_proxy_name,
                        "proxy_type": "http",
                        "custom_domains": ["mcp.example.com"],
                    }
                },
            ).json()["reject"]
            is True
        )

        # Disabling server immediately rejects Login & NewProxy
        client.patch(f"/api/servers/{s1_id}", headers=headers, json={"is_enabled": False})
        assert (
            client.post(
                "/internal/frps-plugin?op=Login",
                json={"content": {"user": s1_id, "metas": {"token": s1_tok}}},
            ).json()["reject"]
            is True
        )
        assert (
            client.post(
                "/internal/frps-plugin?op=NewProxy",
                json={
                    "content": {
                        "user": {"user": s1_id, "metas": {"token": s1_tok}},
                        "proxy_name": http_proxy_name,
                        "proxy_type": "http",
                        "custom_domains": ["mcp.example.com"],
                    }
                },
            ).json()["reject"]
            is True
        )
