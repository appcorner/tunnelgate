# TunnelGate v0.2 — Network Architecture Diagram

This document illustrates the network topology of **TunnelGate v0.2** across two diagrams:
1. **Data Plane** — End-user traffic flowing through Traefik and FRPS into private services and Google Colab runtimes.
2. **Control Plane & Agent Sync** — Operator access via SSH tunnel and outbound agent configuration/heartbeat synchronization.

---

## 1. Data Plane (User Traffic -> Reverse Tunnel -> Private Apps)

> Private servers and Google Colab runtimes initiate an **outbound TLS connection on TCP `7000`** to `FRPS` (no inbound firewall rules required). User traffic then flows back through that established reverse tunnel to the target local service.

```mermaid
flowchart LR
    subgraph PUBLIC["Public Internet"]
        USER["End Users / Clients"]
    end

    subgraph DMZ["VPS: dmz network (80 / 443)"]
        TRAEFIK["Traefik v3\nTLS / Let's Encrypt ACME"]
    end

    subgraph INTERNAL["VPS: internal network"]
        FRPS["FRPS Tunnel Server\nControl: 7000 (TLS)\nVHost HTTP: 8080\nRaw TCP: 10000-10100"]
    end

    subgraph PRIV_DOCKER["Private Server (Docker)"]
        FRPC1["FRPC Client"]
        SVC1["Local Services\n127.0.0.1:8080 / 5432"]
    end

    subgraph PRIV_COLAB["Google Colab (No Docker)"]
        FRPC2["FRPC Linux Binary"]
        SVC2["Colab Apps\n127.0.0.1:7860 / 8000"]
    end

    USER -->|"HTTPS :443\n*.gw.example.com"| TRAEFIK
    TRAEFIK -->|"HTTP :8080\nRoute by Host header"| FRPS
    USER -->|"Raw TCP :10000-10100\nagent.example.com"| FRPS

    FRPS -->|"Reverse Tunnel\n(via Outbound TLS :7000)"| FRPC1
    FRPC1 -->|"Local forward"| SVC1

    FRPS -->|"Reverse Tunnel\n(via Outbound TLS :7000)"| FRPC2
    FRPC2 -->|"Local forward"| SVC2
```

---

## 2. Control Plane & Agent Config Sync

> The Admin Dashboard and `/api/*` endpoints are bound strictly to `127.0.0.1:8081` on the VPS and accessed via SSH local port forwarding. Traefik exposes only `/agent/config` and `/agent/heartbeat` over HTTPS on `AGENT_DOMAIN` (`agent.example.com`).

```mermaid
flowchart LR
    subgraph CALLERS["Operator & Private Agents"]
        ADMIN["Operator Workstation"]
        RUST["Private Server\nRust Agent (tunnelgate-agent)"]
        COLAB["Google Colab\nPython Script (Colab Secret)"]
    end

    subgraph DMZ["VPS: dmz network (443)"]
        TRAEFIK_C["Traefik v3\nHost: agent.example.com"]
    end

    subgraph CTRL["VPS: internal network"]
        TG["TunnelGate Control Plane\nFastAPI + React SPA + WS\n127.0.0.1:8081 -> 8080"]
        SQLITE[("SQLite (WAL Mode)\n/data/tunnelgate.db")]
        YAML["Traefik Dynamic Files\ntunnels.yml & agent.yml"]
    end

    ADMIN -.->|"SSH Local Forward\nssh -L 8081:127.0.0.1:8081"| TG
    RUST -->|"Outbound HTTPS :443\n/agent/config & /agent/heartbeat"| TRAEFIK_C
    COLAB -->|"Outbound HTTPS :443\n/agent/config"| TRAEFIK_C
    TRAEFIK_C -->|"Allow /agent/* only\n(Bearer Token Auth)"| TG

    TG -->|"Persist state & logs"| SQLITE
    TG -->|"Atomic write (auto-reload)"| YAML
```

---

## Port & Firewall Summary

| Side | Port | Direction | Purpose |
| --- | --- | --- | --- |
| **VPS** | TCP `80`, `443` | Inbound | Traefik (HTTPS apps, ACME HTTP-01, `/agent/*`) |
| **VPS** | TCP `7000` | Inbound | FRPS control tunnel (TLS forced) |
| **VPS** | TCP `10000-10100` | Inbound | Raw TCP endpoints |
| **VPS** | `127.0.0.1:8081` | Loopback only | Admin Dashboard & API (via SSH tunnel) |
| **Private / Colab** | None | Outbound `:443`, `:7000` only | No inbound firewall ports required |
