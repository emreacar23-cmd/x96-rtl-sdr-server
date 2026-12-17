#!/usr/bin/env python3
"""Local ADS-B/RTL-SDR ownership manager for the X96 Android TV box.

No shell commands are accepted over HTTP or the Unix socket. Decoder execution
is configured as an argv array in a root-owned JSON file.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import os
import signal
import socket
import stat
import time
from pathlib import Path
from typing import Any

STATE_DIR = Path(os.environ.get("X96_SDR_STATE_DIR", "/data/local/tmp/x96-rtl-sdr"))
CONFIG_PATH = Path(os.environ.get("X96_ADSB_CONFIG", str(STATE_DIR / "adsb-manager.json")))
SOCKET_PATH = Path(os.environ.get("X96_SDR_SOCKET", str(STATE_DIR / "control.sock")))
DEFAULT_LOG = STATE_DIR / "adsb.log"
DEFAULT_PID = STATE_DIR / "adsb.pid"
MAX_HTTP_BODY = 16 * 1024


class Manager:
    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config
        self.token = str(config.get("api_token", ""))
        if len(self.token) < 24:
            raise ValueError("api_token must contain at least 24 characters")
        self.http_host = str(config.get("http_host", "127.0.0.1"))
        self.http_port = int(config.get("http_port", 8765))
        self.decoder_command = config.get("decoder_command", [])
        if not isinstance(self.decoder_command, list) or not all(
            isinstance(x, str) and x for x in self.decoder_command
        ):
            raise ValueError("decoder_command must be a non-empty-string argv array")
        self.decoder_env = config.get("decoder_env", {})
        if not isinstance(self.decoder_env, dict):
            raise ValueError("decoder_env must be an object")
        self.decoder_log = Path(config.get("decoder_log", str(DEFAULT_LOG)))
        self.decoder_pid = Path(config.get("decoder_pid", str(DEFAULT_PID)))
        self.lock = asyncio.Lock()
        self.mode = "IDLE"
        self.last_error: str | None = None
        self.decoder: asyncio.subprocess.Process | None = None
        self.decoder_log_handle = None
        self.lease_writer: asyncio.StreamWriter | None = None
        self.started_at: float | None = None
        self.proxy_connected_at: float | None = None
        self.stopping = False

    def status(self) -> dict[str, Any]:
        proc_running = self.decoder is not None and self.decoder.returncode is None
        return {
            "mode": self.mode,
            "adsb_running": proc_running,
            "adsb_pid": self.decoder.pid if proc_running and self.decoder else None,
            "sdrpp_connected": self.mode == "SDRPP",
            "proxy_lease_since": self.proxy_connected_at,
            "adsb_started_at": self.started_at,
            "last_error": self.last_error,
        }

    async def start_adsb(self) -> tuple[int, dict[str, Any]]:
        async with self.lock:
            if self.mode == "SDRPP" or self.lease_writer is not None:
                return 409, {"error": "SDR++ currently owns the SDR device", **self.status()}
            if self.decoder is not None and self.decoder.returncode is None:
                self.mode = "ADSB"
                return 200, self.status()
            if not self.decoder_command:
                return 503, {"error": "ADS-B decoder is not configured yet"}
            self.decoder_log.parent.mkdir(parents=True, exist_ok=True)
            self.decoder_pid.parent.mkdir(parents=True, exist_ok=True)
            try:
                self.decoder_log_handle = open(self.decoder_log, "ab", buffering=0)
                env = os.environ.copy()
                env.update({str(k): str(v) for k, v in self.decoder_env.items()})
                self.decoder = await asyncio.create_subprocess_exec(
                    *self.decoder_command,
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=self.decoder_log_handle,
                    stderr=asyncio.subprocess.STDOUT,
                    env=env,
                    start_new_session=True,
                )
                self.decoder_pid.write_text(f"{self.decoder.pid}\n", encoding="ascii")
                await asyncio.sleep(0.25)
                if self.decoder.returncode is not None:
                    code = self.decoder.returncode
                    self._clear_decoder_files()
                    self.decoder = None
                    self.mode = "IDLE"
                    self.last_error = f"ADS-B decoder exited during startup (code {code})"
                    return 500, {"error": self.last_error}
                self.mode = "ADSB"
                self.started_at = time.time()
                self.last_error = None
                asyncio.create_task(self._watch_decoder(self.decoder))
                return 200, self.status()
            except Exception as exc:
                self.last_error = f"Could not start ADS-B decoder: {exc}"
                self._close_decoder_log()
                self.decoder = None
                self.mode = "IDLE"
                return 500, {"error": self.last_error}

    async def _watch_decoder(self, proc: asyncio.subprocess.Process) -> None:
        code = await proc.wait()
        async with self.lock:
            if self.decoder is proc and self.mode == "ADSB":
                self.decoder = None
                self._close_decoder_log()
                self._clear_decoder_files()
                self.mode = "IDLE"
                self.started_at = None
                self.last_error = f"ADS-B decoder exited unexpectedly (code {code})"

    async def stop_adsb_locked(self) -> None:
        proc = self.decoder
        if proc is None:
            self._clear_decoder_files()
            if self.mode == "ADSB":
                self.mode = "IDLE"
            return
        if proc.returncode is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                await proc.wait()
        self.decoder = None
        self._close_decoder_log()
        self._clear_decoder_files()
        if self.mode == "ADSB":
            self.mode = "IDLE"
        self.started_at = None

    async def stop_adsb(self) -> tuple[int, dict[str, Any]]:
        async with self.lock:
            if self.mode == "SDRPP" or self.lease_writer is not None:
                return 409, {"error": "SDR++ owns the SDR device; ADS-B is already stopped", **self.status()}
            await self.stop_adsb_locked()
            self.last_error = None
            return 200, self.status()

    def _close_decoder_log(self) -> None:
        if self.decoder_log_handle is not None:
            try:
                self.decoder_log_handle.close()
            except OSError:
                pass
            self.decoder_log_handle = None

    def _clear_decoder_files(self) -> None:
        for path in (self.decoder_pid,):
            try:
                path.unlink()
            except FileNotFoundError:
                pass

    async def handle_proxy(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        granted = False
        try:
            line = await asyncio.wait_for(reader.readline(), timeout=5.0)
            if line != b"SDRPP_CONNECT\n":
                writer.write(b"ERROR invalid request\n")
                await writer.drain()
                return

            async with self.lock:
                if self.lease_writer is not None:
                    writer.write(b"BUSY another SDR++ lease is active\n")
                    await writer.drain()
                    return
                await self.stop_adsb_locked()
                if self.decoder is not None and self.decoder.returncode is None:
                    writer.write(b"BUSY ADS-B decoder did not stop\n")
                    await writer.drain()
                    return
                self.mode = "SDRPP"
                self.lease_writer = writer
                self.proxy_connected_at = time.time()
                granted = True
                writer.write(b"OK\n")
                await writer.drain()

            # The proxy keeps this stream open for the entire exclusive lease.
            # A disconnect/EOF releases the lease even if the explicit message
            # was lost due to a proxy crash or network teardown.
            line = await reader.readline()
            if line not in (b"SDRPP_DISCONNECT\n", b""):
                self.last_error = "Unexpected message on proxy control socket"
        except (asyncio.TimeoutError, ConnectionError, OSError) as exc:
            self.last_error = f"Proxy control connection error: {exc}"
        finally:
            if granted:
                async with self.lock:
                    if self.lease_writer is writer:
                        self.lease_writer = None
                        self.proxy_connected_at = None
                        self.mode = "IDLE"
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass

    async def shutdown(self) -> None:
        self.stopping = True
        async with self.lock:
            if self.lease_writer is not None:
                self.lease_writer.close()
                self.lease_writer = None
            await self.stop_adsb_locked()
            self.mode = "IDLE"


async def write_http(writer: asyncio.StreamWriter, status: int, payload: dict[str, Any]) -> None:
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    reason = {200: "OK", 400: "Bad Request", 401: "Unauthorized",
              404: "Not Found", 409: "Conflict", 413: "Payload Too Large",
              500: "Internal Server Error", 503: "Service Unavailable"}.get(status, "Error")
    headers = (
        f"HTTP/1.1 {status} {reason}\r\n"
        "Content-Type: application/json; charset=utf-8\r\n"
        f"Content-Length: {len(body)}\r\n"
        "Cache-Control: no-store\r\n"
        "Connection: close\r\n\r\n"
    ).encode("ascii")
    writer.write(headers + body)
    await writer.drain()


async def handle_http(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, manager: Manager) -> None:
    try:
        request_line = await asyncio.wait_for(reader.readline(), timeout=5.0)
        parts = request_line.decode("ascii", "replace").strip().split()
        if len(parts) != 3:
            await write_http(writer, 400, {"error": "Malformed request"})
            return
        method, path, _version = parts
        headers: dict[str, str] = {}
        while True:
            line = await asyncio.wait_for(reader.readline(), timeout=5.0)
            if line in (b"\r\n", b"\n", b""):
                break
            if b":" not in line:
                continue
            key, value = line.decode("latin-1").split(":", 1)
            headers[key.strip().lower()] = value.strip()

        if method == "GET" and path == "/health":
            await write_http(writer, 200, {"ok": True})
            return

        supplied = headers.get("authorization", "")
        expected = f"Bearer {manager.token}"
        if not hmac.compare_digest(supplied, expected):
            await write_http(writer, 401, {"error": "Unauthorized"})
            return

        if method == "GET" and path == "/api/status":
            await write_http(writer, 200, manager.status())
            return
        if method == "POST" and path in ("/api/adsb/start", "/api/adsb/stop"):
            length = int(headers.get("content-length", "0") or "0")
            if length < 0 or length > MAX_HTTP_BODY:
                await write_http(writer, 413, {"error": "Request body too large"})
                return
            if length:
                await asyncio.wait_for(reader.readexactly(length), timeout=5.0)
            code, payload = await (manager.start_adsb() if path.endswith("/start")
                                   else manager.stop_adsb())
            await write_http(writer, code, payload)
            return
        await write_http(writer, 404, {"error": "Not found"})
    except (asyncio.TimeoutError, ValueError, UnicodeError, ConnectionError, OSError) as exc:
        try:
            await write_http(writer, 400, {"error": f"Bad request: {exc}"})
        except OSError:
            pass
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except OSError:
            pass


def load_config() -> dict[str, Any]:
    if not CONFIG_PATH.is_file():
        raise FileNotFoundError(
            f"Config not found: {CONFIG_PATH}. Copy adsb-manager.example.json and set api_token."
        )
    st = CONFIG_PATH.stat()
    if st.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise PermissionError(f"Config must not be accessible by group/other: chmod 600 {CONFIG_PATH}")
    with CONFIG_PATH.open("r", encoding="utf-8") as f:
        cfg = json.load(f)
    if not isinstance(cfg, dict):
        raise ValueError("Configuration root must be a JSON object")
    return cfg


async def run() -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    config = load_config()
    manager = Manager(config)

    # Do not unlink a live manager's socket if a second instance is started.
    if SOCKET_PATH.exists():
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        probe.settimeout(1.0)
        try:
            probe.connect(str(SOCKET_PATH))
        except (ConnectionRefusedError, FileNotFoundError):
            SOCKET_PATH.unlink(missing_ok=True)
        except OSError as exc:
            raise RuntimeError(f"Cannot safely replace existing control socket: {exc}") from exc
        else:
            raise RuntimeError(f"Another manager is already listening on {SOCKET_PATH}")
        finally:
            probe.close()

    unix_server = await asyncio.start_unix_server(manager.handle_proxy, path=str(SOCKET_PATH))
    os.chmod(SOCKET_PATH, 0o660)

    http_server = await asyncio.start_server(
        lambda r, w: handle_http(r, w, manager),
        host=manager.http_host,
        port=manager.http_port,
    )
    print(f"ADS-B manager control socket: {SOCKET_PATH}", flush=True)
    print(f"ADS-B manager HTTP: {manager.http_host}:{manager.http_port}", flush=True)

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    async with unix_server, http_server:
        await stop_event.wait()
    http_server.close()
    unix_server.close()
    await http_server.wait_closed()
    await unix_server.wait_closed()
    await manager.shutdown()
    try:
        SOCKET_PATH.unlink()
    except FileNotFoundError:
        pass


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except Exception as exc:
        raise SystemExit(f"ADS-B manager failed: {exc}")
