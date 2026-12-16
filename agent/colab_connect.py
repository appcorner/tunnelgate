"""TunnelGate lightweight agent for Google Colab (no Docker required).

Features:
- Pure Python standard library (zero extra pip dependencies).
- Automatically reads TUNNELGATE_TOKEN / TUNNELGATE_URL from Colab Secrets or env vars.
- Downloads the official FRPC Linux binary once per Colab runtime.
- Polls /agent/config, validates with `frpc verify`, reloads FRPC on changes, and auto-restarts if FRPC exits.
- Sends periodic /agent/heartbeat updates so the Colab runtime shows as Online in the TunnelGate Dashboard.

Quick usage in a Google Colab cell:
    # 1) Add TUNNELGATE_TOKEN (and optionally TUNNELGATE_URL) in Colab Secrets.
    # 2) Download or mount this script, then run:
    from colab_connect import start_tunnelgate
    agent = start_tunnelgate(control_url="https://agent.example.com")
    # To stop later:
    # agent.stop()
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

AGENT_VERSION = "0.2.0-colab"
DEFAULT_FRP_VERSION = "v0.61.1"


def _get_secret_or_env(name: str, default: str = "") -> str:
    value = os.getenv(name, "").strip()
    if value:
        return value
    try:
        from google.colab import userdata  # type: ignore

        secret = userdata.get(name)
        if secret:
            return str(secret).strip()
    except Exception:
        pass
    return default


def _detect_frp_arch() -> str:
    machine = platform.machine().lower()
    if machine in ("x86_64", "amd64"):
        return "amd64"
    if machine in ("aarch64", "arm64"):
        return "arm64"
    raise RuntimeError(f"Unsupported architecture for FRPC: {machine}")


def ensure_frpc_binary(
    frp_version: str = DEFAULT_FRP_VERSION,
    install_dir: str = "/tmp/tunnelgate",
) -> Path:
    """Download and cache the Linux `frpc` binary if not already present."""
    existing = shutil.which("frpc")
    if existing:
        return Path(existing)

    target_dir = Path(install_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    frpc_path = target_dir / "frpc"
    if frpc_path.is_file() and os.access(frpc_path, os.X_OK):
        return frpc_path

    arch = _detect_frp_arch()
    ver_num = frp_version.lstrip("v")
    url = f"https://github.com/fatedier/frp/releases/download/{frp_version}/frp_{ver_num}_linux_{arch}.tar.gz"
    print(f"[tunnelgate-colab] Downloading frpc {frp_version} ({arch})...")

    with tempfile.TemporaryDirectory() as tmpdir:
        tgz_path = Path(tmpdir) / "frp.tar.gz"
        urllib.request.urlretrieve(url, tgz_path)
        with tarfile.open(tgz_path, "r:gz") as tar:
            member_name = f"frp_{ver_num}_linux_{arch}/frpc"
            member = tar.getmember(member_name)
            extracted = tar.extractfile(member)
            if extracted is None:
                raise RuntimeError("Failed to extract frpc binary from archive")
            frpc_path.write_bytes(extracted.read())

    frpc_path.chmod(frpc_path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    print(f"[tunnelgate-colab] Installed frpc at {frpc_path}")
    return frpc_path


class ColabTunnelAgent:
    """Background supervisor for FRPC inside a Google Colab runtime."""

    def __init__(
        self,
        control_url: str,
        token: str,
        frp_version: str = DEFAULT_FRP_VERSION,
        work_dir: str = "/tmp/tunnelgate",
        poll_seconds: int = 20,
        heartbeat_seconds: int = 30,
    ) -> None:
        self.control_url = control_url.rstrip("/")
        self.token = token
        self.frp_version = frp_version
        self.work_dir = Path(work_dir)
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.work_dir / "frpc.toml"
        self.log_path = self.work_dir / "frpc.log"
        self.poll_seconds = max(5, poll_seconds)
        self.heartbeat_seconds = max(10, heartbeat_seconds)

        self.frpc_bin: Optional[Path] = None
        self._proc: Optional[subprocess.Popen] = None
        self._current_hash: Optional[str] = None
        self._active_proxies: int = 0
        self._last_error: Optional[str] = None
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def _is_frpc_running(self) -> bool:
        if self._proc is None:
            return False
        code = self._proc.poll()
        if code is None:
            return True
        self._last_error = f"frpc exited with status {code}"
        self._proc = None
        return False

    def _stop_frpc(self) -> None:
        if self._proc is not None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=5)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None

    def _verify_config(self, path: Path) -> None:
        assert self.frpc_bin is not None
        result = subprocess.run(
            [str(self.frpc_bin), "verify", "-c", str(path)],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if result.returncode != 0:
            msg = (result.stderr or result.stdout or "unknown error").strip()
            raise RuntimeError(f"frpc verify failed: {msg}")

    def _start_frpc(self) -> None:
        assert self.frpc_bin is not None
        self._stop_frpc()
        log_file = open(self.log_path, "ab")
        self._proc = subprocess.Popen(
            [str(self.frpc_bin), "-c", str(self.config_path)],
            stdout=log_file,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
        )
        self._last_error = None
        print(f"[tunnelgate-colab] frpc started (pid={self._proc.pid}, proxies={self._active_proxies})")

    def sync_once(self) -> bool:
        req = urllib.request.Request(
            f"{self.control_url}/agent/config",
            headers={
                "Authorization": f"Bearer {self.token}",
                "User-Agent": f"tunnelgate-agent/{AGENT_VERSION}",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                body = resp.read().decode("utf-8")
        except Exception as exc:
            self._last_error = f"config sync error: {exc}"
            print(f"[tunnelgate-colab] {self._last_error}")
            return False

        new_hash = hashlib.sha256(body.encode("utf-8")).hexdigest()
        if new_hash == self._current_hash and self._is_frpc_running():
            return True

        tmp_path = self.work_dir / "frpc.toml.tmp"
        tmp_path.write_text(body, encoding="utf-8")
        try:
            self._verify_config(tmp_path)
            os.replace(tmp_path, self.config_path)
            self._active_proxies = sum(1 for line in body.splitlines() if line.strip() == "[[proxies]]")
            self._start_frpc()
            self._current_hash = new_hash
            return True
        except Exception as exc:
            self._last_error = str(exc)
            print(f"[tunnelgate-colab] {self._last_error}")
            tmp_path.unlink(missing_ok=True)
            return False

    def send_heartbeat(self) -> None:
        payload = json.dumps(
            {
                "agent_version": AGENT_VERSION,
                "frpc_running": self._is_frpc_running(),
                "active_proxies": self._active_proxies,
                "config_hash": self._current_hash,
                "last_error": self._last_error,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{self.control_url}/agent/heartbeat",
            data=payload,
            method="POST",
            headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json",
                "User-Agent": f"tunnelgate-agent/{AGENT_VERSION}",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=10):
                pass
        except Exception as exc:
            print(f"[tunnelgate-colab] heartbeat error: {exc}")

    def _run_loop(self) -> None:
        last_sync = 0.0
        last_hb = 0.0
        while not self._stop_event.is_set():
            now = time.monotonic()
            if now - last_sync >= self.poll_seconds:
                self.sync_once()
                last_sync = now
            elif self._current_hash and not self._is_frpc_running():
                print("[tunnelgate-colab] frpc stopped unexpectedly; restarting...")
                try:
                    self._start_frpc()
                except Exception as exc:
                    self._last_error = str(exc)

            if now - last_hb >= self.heartbeat_seconds:
                self.send_heartbeat()
                last_hb = now

            self._stop_event.wait(timeout=5)

    def start(self) -> "ColabTunnelAgent":
        self.frpc_bin = ensure_frpc_binary(self.frp_version, str(self.work_dir))
        self.sync_once()
        self.send_heartbeat()
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, name="tunnelgate-colab", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop_event.set()
        self._stop_frpc()
        print("[tunnelgate-colab] stopped")

    def tail_logs(self, lines: int = 30) -> str:
        if not self.log_path.is_file():
            return ""
        content = self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(content[-lines:])


def start_tunnelgate(
    control_url: Optional[str] = None,
    token: Optional[str] = None,
    frp_version: str = DEFAULT_FRP_VERSION,
    poll_seconds: int = 20,
    heartbeat_seconds: int = 30,
) -> ColabTunnelAgent:
    """Start TunnelGate agent in the background inside Google Colab."""
    resolved_url = (control_url or _get_secret_or_env("TUNNELGATE_URL")).strip()
    resolved_token = (token or _get_secret_or_env("TUNNELGATE_TOKEN")).strip()
    if not resolved_url:
        raise ValueError(
            "Set control_url or TUNNELGATE_URL (in Colab Secrets with Notebook access enabled, or env)."
        )
    if not resolved_token:
        raise ValueError(
            "Set token or TUNNELGATE_TOKEN (in Colab Secrets with Notebook access enabled, or env)."
        )

    agent = ColabTunnelAgent(
        control_url=resolved_url,
        token=resolved_token,
        frp_version=frp_version,
        poll_seconds=poll_seconds,
        heartbeat_seconds=heartbeat_seconds,
    )
    return agent.start()


if __name__ == "__main__" and "ipykernel" not in sys.modules:
    agent = start_tunnelgate()
    print("[tunnelgate-colab] Running in foreground. Press Ctrl+C to stop.")
    try:
        while True:
            time.sleep(60)
    except KeyboardInterrupt:
        agent.stop()
