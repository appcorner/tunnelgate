from pathlib import Path
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


ADMIN_KEY = "super-secret-admin-key-for-testing-123456"
FRP_TOKEN = "super-secret-frp-token-for-testing-123456"


def make_client(tmp_path: Path) -> tuple[TestClient, Path]:
    traefik_dir = tmp_path / "traefik"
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
        database_path=str(tmp_path / "tunnelgate.db"),
        static_dir=str(tmp_path / "no-static"),
    )
    app = create_app(settings)
    return TestClient(app), traefik_dir


def test_full_lifecycle(tmp_path: Path):
    client, traefik_dir = make_client(tmp_path)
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
