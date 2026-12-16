# TunnelGate v0.2

**Self-hosted, lightweight reverse-tunnel control plane** — expose private apps, home labs, and **Google Colab GPUs** securely to the public internet with **zero inbound ports**.

Built with **FastAPI (Python)**, **SQLite (WAL)**, **React + TypeScript**, **Rust Agent**, **FRP**, and **Traefik / Caddy**.

![TunnelGate Architecture Infographic](docs/images/tunnelgate-infographic.jpg)

---

## Why TunnelGate?

Need a self-hosted alternative to ngrok or Cloudflare Tunnel that you **100% own and control** on your own VPS? **TunnelGate** turns any lightweight VPS into a full-featured reverse-tunnel gateway with a real-time web dashboard—without opening a single inbound port on your private network or running a heavy database stack.

### Key Highlights

- **Zero Inbound Ports:** Private servers and notebooks connect *outbound* over forced TLS (`:7000`) and HTTPS (`:443`). Works effortlessly behind NAT, CGNAT, and strict corporate firewalls.
- **Ultra-Lightweight Stack:** A single-file **SQLite (WAL)** database (no separate DB container) paired with a low-memory **Rust Agent (`tunnelgate-agent`)** that auto-verifies configs with `frpc verify`, auto-reloads, and self-heals.
- **Google Colab GPU Ready (No Docker):** Publish Gradio, Streamlit, or FastAPI AI/ML demos directly from Google Colab using a zero-dependency Python helper (`agent/colab_connect.py`).
- **Auto-HTTPS & Raw TCP:** Automatic Let's Encrypt TLS certificates and domain routing via **Traefik v3** (or plug into your existing **Caddy** instance), plus raw TCP port forwarding (`10000-10100`).
- **Security-First by Design:** Admin Dashboard & API are locked to `127.0.0.1:8081` (SSH tunnel access only), isolated `dmz`/`internal` Docker networks, and per-server SHA-256 hashed Bearer tokens.

### How It Works

1. **Public Internet -> Your VPS:** End users hit your custom domain over `HTTPS :443` (handled by Traefik/Caddy with auto-TLS) or connect directly to raw TCP endpoints (`:10000-10100`).
2. **Control Plane & Tunnel Engine:** Traffic is routed to `FRPS`, while the **FastAPI + React** Control Plane manages servers, pushes live dashboard updates via WebSocket, and atomically writes Traefik routing YAML.
3. **Private Targets (Outbound Only):** Your **Rust Agent + FRPC** (on Docker/Linux) or **Python script** (on Google Colab) initiates an encrypted outbound TLS tunnel to `FRPS` and syncs configuration over HTTPS—forwarding traffic seamlessly to local services (`127.0.0.1`).

> **Ideal Use Cases:** Hosting Home Lab services behind CGNAT • Sharing live AI/LLM & Gradio demos from Google Colab GPUs • Exposing internal staging APIs & webhooks • Managing multi-server reverse tunnels from one unified dashboard.

---

## Architecture

| Component | Technology | Role |
| --- | --- | --- |
| Public Gateway | Traefik v3 | TLS termination (ACME), HTTP/HTTPS domain routing, restricted agent API exposure |
| Tunnel Engine | FRP (`frps` / `frpc`) | Outbound persistent encrypted tunnels (HTTP virtual host + raw TCP ports) |
| Control Plane | Python 3.12 + FastAPI + SQLAlchemy | Admin API, Agent config/heartbeat API, WebSocket real-time updates, Traefik YAML generator |
| Database | SQLite (WAL mode) | Embedded single-file persistence (`servers`, `tunnels`, `agent_status`, `audit_logs`) — no DB container needed |
| Dashboard | React + TypeScript (Vite) | Real-time SPA served directly by the Control Plane container |
| Private Agent | Rust (`tunnelgate-agent`) + `frpc` | Low-memory binary supervising `frpc`, config sync with `frpc verify`, heartbeat, auto-restart |

## Network & Security Model

- **`dmz` network**: Traefik only, publishing public ports `80` and `443`.
- **`internal` network (`internal: true`)**: `frps`, `tunnelgate`, and `traefik`.
- **Admin Dashboard / API**: Bound to `127.0.0.1:8081` on the VPS only. Access securely via SSH local port forwarding.
- **Agent Endpoints**: Only `/agent/config` and `/agent/heartbeat` are exposed via Traefik on `AGENT_DOMAIN` (HTTPS) and authenticated with per-server SHA-256 hashed Bearer tokens.
- **FRP**: Control port `7000` (TLS forced) and TCP endpoint range `10000-10100` are published on the VPS. Private servers need outbound TCP `7000` and HTTPS `443` only (no inbound firewall rules).

## Repository Layout

```text
.
├── backend/         # FastAPI control plane, SQLite models, WebSocket hub, pytest suite
├── dashboard/       # React + TypeScript + Vite SPA
├── agent/           # Rust lifecycle agent + FRPC Docker setup for private servers
├── deploy/          # FRPS container & Traefik dynamic routes
├── docs/
│   ├── images/
│   │   └── tunnelgate-infographic.jpg  # High-level architecture infographic
│   ├── network-diagram.md              # Data plane & control plane network diagrams
│   └── schema.sql                      # SQLite schema reference
└── docker-compose.yml
```

## Quick Start (VPS)

1. Copy `.env.example` to `.env` and set strong unique secrets:

   ```bash
   cp .env.example .env
   openssl rand -hex 32   # TG_ADMIN_KEY
   openssl rand -hex 32   # TG_FRP_TOKEN
   ```

2. Edit `.env` to set `FRP_SERVER_ADDR`, `BASE_DOMAIN`, `ACME_EMAIL`, and `AGENT_DOMAIN`.
3. Create DNS A/AAAA records pointing to your VPS for `agent.example.com` (update `deploy/traefik/dynamic/agent.yml` if using another hostname) and any HTTP tunnel domains.
4. Start the VPS stack:

   - **Standalone VPS (with bundled Traefik on ports 80/443):**

     ```bash
     docker compose --profile traefik up -d --build
     docker compose logs -f tunnelgate
     ```

   - **VPS with an existing Caddy container (e.g. shared `caddy_net`):**

     ```bash
     docker compose -f docker-compose.yml -f docker-compose.caddy.yml up -d --build
     ```

     Then append the routes from [deploy/caddy/Caddyfile.example](deploy/caddy/Caddyfile.example) to your `Caddyfile` and reload Caddy.

5. Open the Dashboard securely via SSH port forwarding:

   ```bash
   ssh -L 8081:127.0.0.1:8081 user@YOUR_VPS
   ```

   Browse to `http://127.0.0.1:8081` and enter `TG_ADMIN_KEY` (stored only in browser memory for the current tab).

## Private Server Setup (Rust Agent + FRPC)

1. In the Dashboard, register a new Private Server and copy its one-time registration token.
2. On the private server, copy the `agent/` directory and create `.env` from `agent/.env.example`:

   ```bash
   cd agent
   cp .env.example .env
   ```

3. Set `TUNNELGATE_URL=https://agent.example.com` and `TUNNELGATE_TOKEN=<registration-token>`.
4. Start the Rust Agent + FRPC container:

   ```bash
   docker compose up -d --build
   docker compose logs -f tunnelgate-agent
   ```

5. Add HTTP or TCP tunnels in the Dashboard. The Rust agent automatically polls, validates with `frpc verify`, reloads `frpc`, and reports status via `/agent/heartbeat`.

## Google Colab Setup (No Docker)

Google Colab runtimes do not run Docker. Use [agent/colab_connect.py](agent/colab_connect.py) (standard-library Python only) to download `frpc`, sync config, auto-restart, and send heartbeats:

1. In the Dashboard, register a Private Server (e.g. `colab-gpu`) and create an HTTP tunnel pointing to your Colab app port (e.g. `127.0.0.1:7860` for Gradio or `127.0.0.1:8000` for FastAPI).
2. In Colab **Secrets** (key icon on the left sidebar), add:
   - `TUNNELGATE_URL` = `https://agent.example.com`
   - `TUNNELGATE_TOKEN` = `<registration-token>`
3. Copy `agent/colab_connect.py` into your Colab session (or mount from Drive/Git) and run in a cell:

   ```python
   from colab_connect import start_tunnelgate

   tg = start_tunnelgate()
   # Check FRPC logs anytime:
   # print(tg.tail_logs())
   # Stop when finished:
   # tg.stop()
   ```

## Local Development

### Backend (FastAPI + SQLite)

```bash
cd backend
python -m venv .venv
# activate venv, then:
pip install -r requirements.txt
pytest
```

### Dashboard (React + Vite)

```bash
cd dashboard
npm install
npm run dev
```

## Operations & Backups

- SQLite database is stored in the `tgdata` Docker volume (`/data/tunnelgate.db`) in WAL mode.
- Back up safely using SQLite's online backup command:

  ```bash
  docker compose exec tunnelgate python -c "import sqlite3; src=sqlite3.connect('/data/tunnelgate.db'); dst=sqlite3.connect('/data/backup.db'); src.backup(dst); dst.close(); src.close()"
  ```

- Never commit `.env`, `agent/.env`, tokens, certificates, or `.db` files.
