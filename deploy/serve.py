#!/usr/bin/env python3
"""High-concurrency in-memory asyncio HTTP/1.1 static server with pre-gzip, ETag & /healthz."""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import email.utils
import gzip
import hashlib
import json
import mimetypes
import os
import posixpath
import signal
import socket
import sys
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

from sync_engine import SyncConfig, SyncService
from telemetry_engine import (
    AsyncRedisPool,
    TelemetryConfig,
    TelemetryService,
    discover_questions_file,
    is_origin_allowed_for_host,
    is_setup_locked,
    load_env_file,
    load_question_catalog,
    migrate_legacy_release_env,
    resolve_telemetry_env_path,
    test_mysql_connection,
    test_redis_connection,
    write_locked_telemetry_env,
)

NO_CACHE_FILENAMES = frozenset({"index.html", "sw.js", "manifest.webmanifest"})

EXPLICIT_MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".webmanifest": "application/manifest+json; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".txt": "text/plain; charset=utf-8",
    ".xml": "application/xml; charset=utf-8",
    ".wasm": "application/wasm",
}

COMPRESSIBLE_EXTS = frozenset(
    {
        ".html",
        ".htm",
        ".js",
        ".mjs",
        ".css",
        ".svg",
        ".webmanifest",
        ".json",
        ".txt",
        ".xml",
    }
)

for _ext, _mime in EXPLICIT_MIME_TYPES.items():
    mimetypes.add_type(_mime, _ext)

KEEPALIVE_TIMEOUT_SEC = 15.0
MAX_REQUESTS_PER_CONN = 1000
MAX_HEADER_BYTES = 16384
MAX_API_BODY_BYTES = 32768
MAX_SYNC_UPLOAD_BYTES = 512 * 1024
MAX_SYNC_DOWNLOAD_BYTES = 512


@dataclasses.dataclass(frozen=True)
class AssetEntry:
    raw: bytes
    gz: bytes | None
    etag: str
    cache_control: str
    compressible: bool
    raw_head_ka: bytes
    raw_head_close: bytes
    gz_head_ka: bytes | None
    gz_head_close: bytes | None
    head_304_ka: bytes
    head_304_close: bytes


def resolve_version(serve_dir: Path) -> str:
    """Resolve app version from VERSION files adjacent to dist/ or serve.py."""
    candidates = [
        serve_dir / "VERSION",
        serve_dir.parent / "VERSION",
        Path(__file__).resolve().parent.parent / "VERSION",
        Path(__file__).resolve().parent / "VERSION",
    ]
    for candidate in candidates:
        if candidate.is_file():
            text = candidate.read_text(encoding="utf-8").strip()
            if text:
                return text
    return "unknown"


def guess_content_type(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in EXPLICIT_MIME_TYPES:
        return EXPLICIT_MIME_TYPES[ext]
    guessed, _ = mimetypes.guess_type(str(path))
    return guessed or "application/octet-stream"


def cache_control_for(url_path: str) -> str:
    if url_path in ("", "/", "/index.html"):
        return "no-cache"
    name = posixpath.basename(url_path)
    if name in NO_CACHE_FILENAMES:
        return "no-cache"
    if url_path.startswith("/data/"):
        return "no-cache"
    if url_path.startswith("/assets/"):
        return "public, max-age=31536000, immutable"
    return "public, max-age=86400"


def build_asset_entry(
    raw: bytes,
    content_type: str,
    last_modified: str,
    cache_control: str,
    compressible: bool,
) -> AssetEntry:
    etag = f'"{hashlib.sha256(raw).hexdigest()[:16]}"'
    gz: bytes | None = None
    if compressible and len(raw) >= 256:
        compressed = gzip.compress(raw, compresslevel=9)
        if len(compressed) < len(raw):
            gz = compressed

    vary_line = "Vary: Accept-Encoding\r\n" if compressible else ""

    def make_200(length: int, is_gz: bool, conn: str) -> bytes:
        enc_line = "Content-Encoding: gzip\r\n" if is_gz else ""
        return (
            "HTTP/1.1 200 OK\r\n"
            f"Content-Type: {content_type}\r\n"
            f"Content-Length: {length}\r\n"
            f"Last-Modified: {last_modified}\r\n"
            f"ETag: {etag}\r\n"
            f"Cache-Control: {cache_control}\r\n"
            f"{enc_line}"
            f"{vary_line}"
            "X-Content-Type-Options: nosniff\r\n"
            f"Connection: {conn}\r\n"
            "\r\n"
        ).encode("ascii")

    def make_304(conn: str) -> bytes:
        return (
            "HTTP/1.1 304 Not Modified\r\n"
            f"ETag: {etag}\r\n"
            f"Cache-Control: {cache_control}\r\n"
            f"{vary_line}"
            "X-Content-Type-Options: nosniff\r\n"
            f"Connection: {conn}\r\n"
            "\r\n"
        ).encode("ascii")

    return AssetEntry(
        raw=raw,
        gz=gz,
        etag=etag,
        cache_control=cache_control,
        compressible=compressible,
        raw_head_ka=make_200(len(raw), False, "keep-alive"),
        raw_head_close=make_200(len(raw), False, "close"),
        gz_head_ka=make_200(len(gz), True, "keep-alive") if gz is not None else None,
        gz_head_close=make_200(len(gz), True, "close") if gz is not None else None,
        head_304_ka=make_304("keep-alive"),
        head_304_close=make_304("close"),
    )


def load_static_assets(serve_dir: Path, app_version: str) -> tuple[dict[str, AssetEntry], AssetEntry]:
    assets: dict[str, AssetEntry] = {}
    total_raw = 0
    total_gz = 0

    for file_path in sorted(serve_dir.rglob("*")):
        if not file_path.is_file():
            continue
        rel = file_path.relative_to(serve_dir).as_posix()
        url_path = f"/{rel}"
        raw = file_path.read_bytes()
        stat = file_path.stat()
        last_mod = email.utils.formatdate(stat.st_mtime, usegmt=True)
        ctype = guess_content_type(file_path)
        cc = cache_control_for(url_path)
        compressible = file_path.suffix.lower() in COMPRESSIBLE_EXTS
        entry = build_asset_entry(raw, ctype, last_mod, cc, compressible)
        assets[url_path] = entry
        total_raw += len(raw)
        total_gz += len(entry.gz) if entry.gz is not None else len(raw)

    if "/index.html" not in assets:
        raise FileNotFoundError(f"index.html not found in {serve_dir}")

    assets["/"] = assets["/index.html"]

    health_payload = json.dumps(
        {"status": "ok", "version": app_version},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    health_entry = build_asset_entry(
        health_payload,
        "application/json; charset=utf-8",
        email.utils.formatdate(time.time(), usegmt=True),
        "no-cache",
        True,
    )

    sys.stdout.write(
        f"Preloaded {len(assets) - 1} files into RAM "
        f"({total_raw / 1024:.1f} KiB raw -> {total_gz / 1024:.1f} KiB pre-gzip)\n"
    )
    sys.stdout.flush()
    return assets, health_entry


def etag_matches(if_none_match: str, etag: str) -> bool:
    if not if_none_match:
        return False
    stripped = if_none_match.strip()
    if stripped == "*":
        return True
    for candidate in stripped.split(","):
        token = candidate.strip()
        if token.startswith("W/"):
            token = token[2:].strip()
        if token == etag:
            return True
    return False


def build_error_response(status_line: str, body: bytes, keep_alive: bool) -> bytes:
    conn = "keep-alive" if keep_alive else "close"
    return (
        f"HTTP/1.1 {status_line}\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n"
        f"Content-Length: {len(body)}\r\n"
        "X-Content-Type-Options: nosniff\r\n"
        f"Connection: {conn}\r\n"
        "\r\n"
    ).encode("ascii") + body


def build_json_response(
    status_line: str,
    body: bytes,
    keep_alive: bool,
    extra_headers: str = "",
    cache_control: str = "no-store",
) -> bytes:
    conn = "keep-alive" if keep_alive else "close"
    return (
        f"HTTP/1.1 {status_line}\r\n"
        "Content-Type: application/json; charset=utf-8\r\n"
        f"Content-Length: {len(body)}\r\n"
        f"Cache-Control: {cache_control}\r\n"
        "X-Content-Type-Options: nosniff\r\n"
        f"{extra_headers}"
        f"Connection: {conn}\r\n"
        "\r\n"
    ).encode("ascii") + body


def build_preflight_response(keep_alive: bool, cors_headers: str) -> bytes:
    conn = "keep-alive" if keep_alive else "close"
    return (
        "HTTP/1.1 204 No Content\r\n"
        f"{cors_headers}"
        "Content-Length: 0\r\n"
        f"Connection: {conn}\r\n"
        "\r\n"
    ).encode("ascii")


ERR_400_CLOSE = build_error_response("400 Bad Request", b"Bad Request\n", False)
ERR_403_KA = build_error_response("403 Forbidden", b"Forbidden\n", True)
ERR_403_CLOSE = build_error_response("403 Forbidden", b"Forbidden\n", False)
ERR_404_KA = build_error_response("404 Not Found", b"File not found\n", True)
ERR_404_CLOSE = build_error_response("404 Not Found", b"File not found\n", False)
ERR_405_KA = build_error_response("405 Method Not Allowed", b"Method Not Allowed\n", True)
ERR_405_CLOSE = build_error_response("405 Method Not Allowed", b"Method Not Allowed\n", False)
ERR_413_CLOSE = build_error_response("413 Payload Too Large", b"Payload Too Large\n", False)
ERR_503_KA = build_error_response("503 Service Unavailable", b"Telemetry disabled\n", True)
ERR_503_CLOSE = build_error_response("503 Service Unavailable", b"Telemetry disabled\n", False)


def resolve_route(clean_path: str, assets: dict[str, AssetEntry]) -> AssetEntry | None:
    if clean_path in ("", "/"):
        return assets.get("/index.html")

    if "\\" in clean_path:
        return None
    parts = [p for p in clean_path.split("/") if p]
    if any(p in (".", "..") for p in parts):
        return None

    normalized = "/" + "/".join(parts)
    entry = assets.get(normalized)
    if entry is not None:
        return entry

    dir_index = normalized.rstrip("/") + "/index.html"
    entry = assets.get(dir_index)
    if entry is not None:
        return entry

    # SPA fallback for extensionless paths; missing assets with '.' return 404.
    if "." not in posixpath.basename(normalized):
        return assets.get("/index.html")
    return None


class AsyncHttpServer:
    def __init__(
        self,
        assets: dict[str, AssetEntry],
        health_entry: AssetEntry,
        access_log: bool = False,
        telemetry: TelemetryService | None = None,
        sync_service: SyncService | None = None,
        app_version: str = "unknown",
        env_path: Path | None = None,
        serve_dir: Path | None = None,
        questions_file: Path | None = None,
    ) -> None:
        self.assets = assets
        self.health_entry = health_entry
        self.access_log = access_log
        self.telemetry = telemetry
        self.sync_service = sync_service
        self.app_version = app_version
        self.env_path = env_path
        self.serve_dir = serve_dir
        self.questions_file = questions_file
        self.setup_locked = True if (telemetry is not None and env_path is None) else (
            is_setup_locked(env_path) if env_path is not None else True
        )
        self._setup_lock = asyncio.Lock()

    def _is_setup_open(self) -> bool:
        if self.setup_locked or self.env_path is None:
            return False
        if self.telemetry is not None and self.telemetry.cfg.enabled:
            self.setup_locked = True
            return False
        if is_setup_locked(self.env_path):
            self.setup_locked = True
            return False
        return True

    def _client_ip(self, xff: str, x_real_ip: str, peer_ip: str) -> str:
        if peer_ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1") or peer_ip.startswith("172.") or peer_ip.startswith("10."):
            if xff:
                first = xff.split(",")[0].strip()
                if first:
                    return first
            if x_real_ip:
                return x_real_ip.strip()
        return peer_ip

    async def handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        sock = writer.get_extra_info("socket")
        if sock is not None:
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass

        peer = writer.get_extra_info("peername")
        peer_ip = peer[0] if isinstance(peer, tuple) and peer else "-"

        try:
            for req_idx in range(MAX_REQUESTS_PER_CONN):
                try:
                    raw_head = await asyncio.wait_for(
                        reader.readuntil(b"\r\n\r\n"),
                        timeout=KEEPALIVE_TIMEOUT_SEC,
                    )
                except (
                    asyncio.TimeoutError,
                    asyncio.IncompleteReadError,
                    ConnectionResetError,
                    BrokenPipeError,
                ):
                    break
                except asyncio.LimitOverrunError:
                    writer.write(ERR_400_CLOSE)
                    await writer.drain()
                    break

                if len(raw_head) > MAX_HEADER_BYTES:
                    writer.write(ERR_400_CLOSE)
                    await writer.drain()
                    break

                lines = raw_head[:-4].split(b"\r\n")
                if not lines or not lines[0]:
                    writer.write(ERR_400_CLOSE)
                    await writer.drain()
                    break

                req_parts = lines[0].decode("latin-1").split(" ")
                if len(req_parts) != 3:
                    writer.write(ERR_400_CLOSE)
                    await writer.drain()
                    break

                method, target, version = req_parts
                accept_encoding = ""
                if_none_match = ""
                conn_header = ""
                xff = ""
                x_real_ip = ""
                origin_header = ""
                host_header = ""
                auth_header = ""
                content_length = 0

                for header_line in lines[1:]:
                    colon = header_line.find(b":")
                    if colon <= 0:
                        continue
                    name = header_line[:colon].strip().lower()
                    val = header_line[colon + 1 :].strip().decode("latin-1")
                    if name == b"accept-encoding":
                        accept_encoding = val
                    elif name == b"if-none-match":
                        if_none_match = val
                    elif name == b"connection":
                        conn_header = val.lower()
                    elif name == b"origin":
                        origin_header = val
                    elif name == b"host":
                        host_header = val
                    elif name == b"authorization":
                        auth_header = val
                    elif name == b"x-forwarded-for":
                        xff = val
                    elif name == b"x-real-ip":
                        x_real_ip = val
                    elif name == b"content-length":
                        try:
                            content_length = max(0, int(val))
                        except ValueError:
                            content_length = 0

                is_last = req_idx + 1 >= MAX_REQUESTS_PER_CONN
                if version == "HTTP/1.0":
                    keep_alive = ("keep-alive" in conn_header) and not is_last
                else:
                    keep_alive = ("close" not in conn_header) and not is_last

                raw_path = urlsplit(target).path
                clean_path = unquote(raw_path)

                if clean_path == "/api/sync/upload":
                    max_body = MAX_SYNC_UPLOAD_BYTES
                elif clean_path == "/api/sync/download":
                    max_body = MAX_SYNC_DOWNLOAD_BYTES
                else:
                    max_body = MAX_API_BODY_BYTES

                if content_length > max_body:
                    writer.write(ERR_413_CLOSE)
                    await writer.drain()
                    break

                body_bytes = b""
                if content_length > 0:
                    body_bytes = await asyncio.wait_for(
                        reader.readexactly(content_length),
                        timeout=KEEPALIVE_TIMEOUT_SEC,
                    )

                if clean_path.startswith("/api/sync/"):
                    await self._handle_sync(
                        writer=writer,
                        method=method,
                        clean_path=clean_path,
                        body_bytes=body_bytes,
                        origin_header=origin_header,
                        host_header=host_header,
                        xff=xff,
                        x_real_ip=x_real_ip,
                        peer_ip=peer_ip,
                        keep_alive=keep_alive,
                    )
                    if not keep_alive:
                        break
                    continue

                if clean_path.startswith("/api/telemetry/"):
                    await self._handle_telemetry(
                        writer=writer,
                        method=method,
                        clean_path=clean_path,
                        body_bytes=body_bytes,
                        accept_encoding=accept_encoding,
                        if_none_match=if_none_match,
                        origin_header=origin_header,
                        host_header=host_header,
                        auth_header=auth_header,
                        xff=xff,
                        x_real_ip=x_real_ip,
                        peer_ip=peer_ip,
                        keep_alive=keep_alive,
                    )
                    if not keep_alive:
                        break
                    continue

                if method not in ("GET", "HEAD"):
                    writer.write(ERR_405_KA if keep_alive else ERR_405_CLOSE)
                    await writer.drain()
                    if self.access_log:
                        self._log(xff, x_real_ip, peer_ip, method, target, 405)
                    if not keep_alive:
                        break
                    continue

                if clean_path == "/healthz":
                    if self.telemetry is not None or self.sync_service is not None:
                        health_obj: dict[str, Any] = {"status": "ok", "version": self.app_version}
                        if self.telemetry is not None:
                            health_obj.update(self.telemetry.health_fields())
                        if self.sync_service is not None:
                            health_obj.update(self.sync_service.health_fields())
                        h_body = json.dumps(
                            health_obj,
                            ensure_ascii=False,
                            separators=(",", ":"),
                        ).encode("utf-8")
                        writer.write(build_json_response("200 OK", h_body, keep_alive))
                        await writer.drain()
                        if self.access_log:
                            self._log(xff, x_real_ip, peer_ip, method, target, 200)
                        if not keep_alive:
                            break
                        continue
                    entry: AssetEntry | None = self.health_entry
                else:
                    entry = resolve_route(clean_path, self.assets)

                if entry is None:
                    writer.write(ERR_404_KA if keep_alive else ERR_404_CLOSE)
                    await writer.drain()
                    if self.access_log:
                        self._log(xff, x_real_ip, peer_ip, method, target, 404)
                    if not keep_alive:
                        break
                    continue

                if if_none_match and etag_matches(if_none_match, entry.etag):
                    writer.write(entry.head_304_ka if keep_alive else entry.head_304_close)
                    await writer.drain()
                    if self.access_log:
                        self._log(xff, x_real_ip, peer_ip, method, target, 304)
                    if not keep_alive:
                        break
                    continue

                use_gz = (
                    entry.gz is not None
                    and entry.gz_head_ka is not None
                    and entry.gz_head_close is not None
                    and "gzip" in accept_encoding.lower()
                )
                if use_gz:
                    headers = entry.gz_head_ka if keep_alive else entry.gz_head_close
                    body = entry.gz
                else:
                    headers = entry.raw_head_ka if keep_alive else entry.raw_head_close
                    body = entry.raw

                assert headers is not None and body is not None
                writer.write(headers)
                if method == "GET":
                    writer.write(body)
                await writer.drain()

                if self.access_log:
                    self._log(xff, x_real_ip, peer_ip, method, target, 200)

                if not keep_alive:
                    break
        except (ConnectionResetError, BrokenPipeError, asyncio.IncompleteReadError):
            pass
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    async def _handle_telemetry(
        self,
        writer: asyncio.StreamWriter,
        method: str,
        clean_path: str,
        body_bytes: bytes,
        accept_encoding: str,
        if_none_match: str,
        origin_header: str,
        host_header: str,
        auth_header: str,
        xff: str,
        x_real_ip: str,
        peer_ip: str,
        keep_alive: bool,
    ) -> None:
        svc = self.telemetry
        allowed_origins = svc.cfg.allowed_origins if svc else ("https://xg.buugoo.com",)
        if origin_header and not is_origin_allowed_for_host(
            origin_header, host_header, allowed_origins
        ):
            writer.write(ERR_403_KA if keep_alive else ERR_403_CLOSE)
            await writer.drain()
            return

        cors = ""
        if origin_header:
            cors = (
                f"Access-Control-Allow-Origin: {origin_header}\r\n"
                "Access-Control-Allow-Methods: GET, POST, OPTIONS\r\n"
                "Access-Control-Allow-Headers: Content-Type, Authorization\r\n"
                "Access-Control-Max-Age: 86400\r\n"
                "Vary: Origin\r\n"
            )

        if method == "OPTIONS":
            writer.write(build_preflight_response(keep_alive, cors))
            await writer.drain()
            return

        if clean_path.startswith("/api/telemetry/setup/"):
            if not self._is_setup_open():
                writer.write(ERR_404_KA if keep_alive else ERR_404_CLOSE)
                await writer.drain()
                return
            await self._handle_setup_api(
                writer=writer,
                method=method,
                clean_path=clean_path,
                body_bytes=body_bytes,
                cors=cors,
                keep_alive=keep_alive,
            )
            return

        if clean_path == "/api/telemetry/stats":
            if method not in ("GET", "HEAD"):
                writer.write(ERR_405_KA if keep_alive else ERR_405_CLOSE)
                await writer.drain()
                return
            if svc is None or not svc.cfg.enabled:
                needs_setup = self._is_setup_open()
                fallback_body = json.dumps(
                    {
                        "enabled": False,
                        "needsSetup": needs_setup,
                        "generatedAt": int(time.time()),
                        "minSamples": 5,
                        "valueModel": {
                            "minAnswers": 10,
                            "minVotes": 5,
                            "readyQuestions": 0,
                            "gemQuestions": 0,
                            "lowValueQuestions": 0,
                        },
                        "questions": {},
                    },
                    separators=(",", ":"),
                ).encode("utf-8")
                cc = "no-store" if needs_setup else "public, max-age=60"
                writer.write(
                    build_json_response(
                        "200 OK",
                        fallback_body if method == "GET" else b"",
                        keep_alive,
                        cors,
                        cache_control=cc,
                    )
                    if method == "GET"
                    else (
                        "HTTP/1.1 200 OK\r\n"
                        "Content-Type: application/json; charset=utf-8\r\n"
                        f"Content-Length: {len(fallback_body)}\r\n"
                        f"Cache-Control: {cc}\r\n"
                        "X-Content-Type-Options: nosniff\r\n"
                        f"{cors}"
                        f"Connection: {'keep-alive' if keep_alive else 'close'}\r\n\r\n"
                    ).encode("ascii")
                )
                await writer.drain()
                return

            if if_none_match and etag_matches(if_none_match, svc.stats_etag):
                head_304 = svc.stats_304_ka if keep_alive else svc.stats_304_close
                if cors:
                    head_304 = head_304[:-2] + cors.encode("ascii") + b"\r\n"
                writer.write(head_304)
                await writer.drain()
                return
            use_gz = (
                svc.stats_gz is not None
                and svc.stats_gz_headers_ka is not None
                and svc.stats_gz_headers_close is not None
                and "gzip" in accept_encoding.lower()
            )
            if use_gz:
                headers = svc.stats_gz_headers_ka if keep_alive else svc.stats_gz_headers_close
                body = svc.stats_gz
            else:
                headers = svc.stats_headers_ka if keep_alive else svc.stats_headers_close
                body = svc.stats_raw
            assert headers is not None
            if cors:
                headers = headers[:-2] + cors.encode("ascii") + b"\r\n"
            writer.write(headers)
            if method == "GET":
                writer.write(body)
            await writer.drain()
            return

        if svc is None or not svc.cfg.enabled:
            writer.write(ERR_503_KA if keep_alive else ERR_503_CLOSE)
            await writer.drain()
            return

        if clean_path == "/api/telemetry/events":
            if method != "POST":
                writer.write(ERR_405_KA if keep_alive else ERR_405_CLOSE)
                await writer.drain()
                return
            try:
                payload = json.loads(body_bytes.decode("utf-8"))
                client_id = str(payload.get("clientId") or "").strip()
                events = payload.get("events")
                if not client_id or len(client_id) > 64 or not isinstance(events, list) or not events:
                    raise ValueError("invalid event payload")
                valid_events = [e for e in events if isinstance(e, dict)]
                if not valid_events:
                    raise ValueError("empty valid events")
            except Exception:
                err_b = b'{"ok":false,"error":"invalid_payload"}'
                writer.write(build_json_response("400 Bad Request", err_b, keep_alive, cors))
                await writer.drain()
                return

            client_ip = self._client_ip(xff, x_real_ip, peer_ip)
            queued = svc.enqueue_batch(client_id, valid_events, client_ip)
            ok_b = json.dumps({"ok": True, "queued": queued}, separators=(",", ":")).encode("utf-8")
            writer.write(build_json_response("202 Accepted", ok_b, keep_alive, cors))
            await writer.drain()
            return

        if clean_path == "/api/telemetry/votes":
            if method != "POST":
                writer.write(ERR_405_KA if keep_alive else ERR_405_CLOSE)
                await writer.drain()
                return
            try:
                payload = json.loads(body_bytes.decode("utf-8"))
                client_id = str(payload.get("clientId") or "").strip()
                votes = payload.get("votes")
                if not client_id or len(client_id) > 64 or not isinstance(votes, list) or not votes:
                    raise ValueError("invalid vote payload")
                valid_votes = [v for v in votes if isinstance(v, dict)]
                if not valid_votes:
                    raise ValueError("empty valid votes")
            except Exception:
                err_b = b'{"ok":false,"error":"invalid_payload"}'
                writer.write(build_json_response("400 Bad Request", err_b, keep_alive, cors))
                await writer.drain()
                return

            client_ip = self._client_ip(xff, x_real_ip, peer_ip)
            queued = svc.enqueue_vote_batch(client_id, valid_votes, client_ip)
            ok_b = json.dumps({"ok": True, "queued": queued}, separators=(",", ":")).encode("utf-8")
            writer.write(build_json_response("202 Accepted", ok_b, keep_alive, cors))
            await writer.drain()
            return

        if clean_path == "/api/telemetry/summary":
            if method != "GET":
                writer.write(ERR_405_KA if keep_alive else ERR_405_CLOSE)
                await writer.drain()
                return
            token = svc.cfg.admin_token
            client_ip = self._client_ip(xff, x_real_ip, peer_ip)
            is_loopback = client_ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1")
            if token:
                if auth_header != f"Bearer {token}":
                    writer.write(ERR_403_KA if keep_alive else ERR_403_CLOSE)
                    await writer.drain()
                    return
            elif not is_loopback:
                writer.write(ERR_403_KA if keep_alive else ERR_403_CLOSE)
                await writer.drain()
                return
            summary_bytes = await svc.get_summary_bytes()
            writer.write(build_json_response("200 OK", summary_bytes, keep_alive, cors))
            await writer.drain()
            return

        writer.write(ERR_404_KA if keep_alive else ERR_404_CLOSE)
        await writer.drain()

    async def _handle_sync(
        self,
        writer: asyncio.StreamWriter,
        method: str,
        clean_path: str,
        body_bytes: bytes,
        origin_header: str,
        host_header: str,
        xff: str,
        x_real_ip: str,
        peer_ip: str,
        keep_alive: bool,
    ) -> None:
        origins_raw = os.environ.get("TELEMETRY_ALLOWED_ORIGINS", "https://xg.buugoo.com")
        allowed_origins = (
            self.telemetry.cfg.allowed_origins
            if self.telemetry is not None
            else tuple(o.strip().rstrip("/") for o in origins_raw.split(",") if o.strip())
        )
        if origin_header and not is_origin_allowed_for_host(
            origin_header, host_header, allowed_origins
        ):
            writer.write(ERR_403_KA if keep_alive else ERR_403_CLOSE)
            await writer.drain()
            return

        cors = ""
        if origin_header:
            cors = (
                f"Access-Control-Allow-Origin: {origin_header}\r\n"
                "Access-Control-Allow-Methods: POST, OPTIONS\r\n"
                "Access-Control-Allow-Headers: Content-Type\r\n"
                "Access-Control-Max-Age: 86400\r\n"
                "Vary: Origin\r\n"
            )

        if method == "OPTIONS":
            writer.write(build_preflight_response(keep_alive, cors))
            await writer.drain()
            return

        if method != "POST":
            writer.write(ERR_405_KA if keep_alive else ERR_405_CLOSE)
            await writer.drain()
            return

        if self.sync_service is None:
            writer.write(ERR_503_KA if keep_alive else ERR_503_CLOSE)
            await writer.drain()
            return

        client_ip = self._client_ip(xff, x_real_ip, peer_ip)
        if clean_path == "/api/sync/upload":
            status_code, data = await self.sync_service.upload(body_bytes, client_ip)
        elif clean_path == "/api/sync/download":
            status_code, data = await self.sync_service.download(body_bytes, client_ip)
        else:
            writer.write(ERR_404_KA if keep_alive else ERR_404_CLOSE)
            await writer.drain()
            return

        status_map = {
            200: "200 OK",
            201: "201 Created",
            400: "400 Bad Request",
            404: "404 Not Found",
            413: "413 Payload Too Large",
            429: "429 Too Many Requests",
            500: "500 Internal Server Error",
            503: "503 Service Unavailable",
        }
        status_line = status_map.get(status_code, f"{status_code} Error")
        extra_headers = cors
        if "retryAfterSec" in data and status_code in (429, 503):
            extra_headers += f"Retry-After: {int(data['retryAfterSec'])}\r\n"
        res_b = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        writer.write(build_json_response(status_line, res_b, keep_alive, extra_headers))
        await writer.drain()

    async def _handle_setup_api(
        self,
        writer: asyncio.StreamWriter,
        method: str,
        clean_path: str,
        body_bytes: bytes,
        cors: str,
        keep_alive: bool,
    ) -> None:
        if method != "POST":
            writer.write(ERR_405_KA if keep_alive else ERR_405_CLOSE)
            await writer.drain()
            return

        try:
            params = json.loads(body_bytes.decode("utf-8"))
            if not isinstance(params, dict):
                raise ValueError("object expected")
            redis_host = str(params.get("redisHost") or "").strip()
            redis_port = int(params.get("redisPort") or 6379)
            redis_pass = str(params.get("redisPassword") or "")
            redis_db = int(params.get("redisDb") or 0)
            mysql_enabled = bool(params.get("mysqlEnabled", True))
            mysql_host = str(params.get("mysqlHost") or "").strip()
            mysql_port = int(params.get("mysqlPort") or 3306)
            mysql_user = str(params.get("mysqlUser") or "xigai").strip()
            mysql_pass = str(params.get("mysqlPassword") or "")
            mysql_db = str(params.get("mysqlDatabase") or "xigai_telemetry").strip()
        except Exception:
            err_b = b'{"ok":false,"message":"\xe5\x8f\x82\xe6\x95\xb0\xe6\xa0\xbc\xe5\xbc\x8f\xe6\x97\xa0\xe6\x95\x88"}'
            writer.write(build_json_response("400 Bad Request", err_b, keep_alive, cors))
            await writer.drain()
            return

        schema_path = Path(__file__).resolve().parent / "telemetry_schema.sql"

        if clean_path == "/api/telemetry/setup/test":
            redis_res = await test_redis_connection(redis_host, redis_port, redis_pass, redis_db)
            if mysql_enabled:
                mysql_res = await test_mysql_connection(
                    mysql_host, mysql_port, mysql_user, mysql_pass, mysql_db, schema_path, False
                )
            else:
                mysql_res = {"ok": True, "latencyMs": 0.0, "message": "已关闭 MySQL（使用纯 Redis 持久化模式）"}
            overall = bool(redis_res["ok"] and mysql_res["ok"])
            res_b = json.dumps(
                {"ok": overall, "redis": redis_res, "mysql": mysql_res},
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
            writer.write(build_json_response("200 OK", res_b, keep_alive, cors))
            await writer.drain()
            return

        if clean_path == "/api/telemetry/setup/apply":
            async with self._setup_lock:
                if not self._is_setup_open():
                    writer.write(ERR_404_KA if keep_alive else ERR_404_CLOSE)
                    await writer.drain()
                    return

                redis_res = await test_redis_connection(redis_host, redis_port, redis_pass, redis_db)
                if not redis_res["ok"]:
                    res_b = json.dumps(
                        {"ok": False, "message": redis_res["message"], "redis": redis_res},
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ).encode("utf-8")
                    writer.write(build_json_response("400 Bad Request", res_b, keep_alive, cors))
                    await writer.drain()
                    return

                if mysql_enabled:
                    mysql_res = await test_mysql_connection(
                        mysql_host, mysql_port, mysql_user, mysql_pass, mysql_db, schema_path, True
                    )
                    if not mysql_res["ok"]:
                        res_b = json.dumps(
                            {"ok": False, "message": mysql_res["message"], "redis": redis_res, "mysql": mysql_res},
                            ensure_ascii=False,
                            separators=(",", ":"),
                        ).encode("utf-8")
                        writer.write(build_json_response("400 Bad Request", res_b, keep_alive, cors))
                        await writer.drain()
                        return
                else:
                    mysql_res = {"ok": True, "latencyMs": 0.0, "message": "纯 Redis 模式"}

                assert self.env_path is not None
                cfg, _salt, admin_token = write_locked_telemetry_env(self.env_path, params)
                q_path = discover_questions_file(self.questions_file, self.serve_dir)
                if q_path is None:
                    err_b = json.dumps(
                        {"ok": False, "message": "未找到 questions.json，无法激活题库遥测"},
                        ensure_ascii=False,
                    ).encode("utf-8")
                    writer.write(build_json_response("500 Internal Server Error", err_b, keep_alive, cors))
                    await writer.drain()
                    return

                catalog = load_question_catalog(q_path)
                svc = TelemetryService(cfg, catalog)
                await svc.start()
                self.telemetry = svc
                if self.sync_service is not None and svc.redis is not None:
                    self.sync_service.attach_redis(svc.redis)
                self.setup_locked = True

                workers = max(1, min(16, int(params.get("workers") or 4)))
                ok_b = json.dumps(
                    {
                        "ok": True,
                        "locked": True,
                        "adminToken": admin_token,
                        "redis": redis_res,
                        "mysql": mysql_res,
                        "workers": workers,
                        "needsRestartForWorkers": workers > 1,
                    },
                    ensure_ascii=False,
                    separators=(",", ":"),
                ).encode("utf-8")
                writer.write(build_json_response("200 OK", ok_b, keep_alive, cors))
                await writer.drain()
                return

        writer.write(ERR_404_KA if keep_alive else ERR_404_CLOSE)
        await writer.drain()

    @staticmethod
    def _log(
        xff: str,
        x_real_ip: str,
        peer_ip: str,
        method: str,
        target: str,
        status: int,
    ) -> None:
        client = xff.split(",")[0].strip() if xff else (x_real_ip or peer_ip)
        sys.stdout.write(f'{client} "{method} {target}" {status}\n')
        sys.stdout.flush()


def default_dist_dir() -> Path:
    script_dir = Path(__file__).resolve().parent
    for candidate in (script_dir.parent / "dist", script_dir / "dist", Path("dist")):
        if candidate.is_dir():
            return candidate
    return Path("dist")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="High-concurrency in-memory asyncio static + telemetry server"
    )
    parser.add_argument("--host", default="0.0.0.0", help="Bind address (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=17891, help="Listen port (default: 17891)")
    parser.add_argument("--dir", type=Path, default=default_dist_dir(), help="Static root directory")
    parser.add_argument(
        "--workers",
        type=int,
        default=0,
        help="Worker process count using SO_REUSEPORT (default: TELEMETRY_WORKERS env or 1)",
    )
    parser.add_argument(
        "--telemetry-only",
        action="store_true",
        help="Serve only /api/telemetry/* and /healthz without requiring dist/index.html",
    )
    parser.add_argument(
        "--questions-file",
        type=Path,
        default=None,
        help="Path to questions.json for telemetry ground-truth re-grading",
    )
    parser.add_argument(
        "--access-log",
        action="store_true",
        help="Enable per-request stdout access logging (disabled by default for peak throughput)",
    )
    return parser.parse_args(argv)


def _create_reuseport_socket(host: str, port: int) -> socket.socket:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if hasattr(socket, "SO_REUSEPORT"):
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        except OSError:
            pass
    sock.bind((host, port))
    sock.listen(4096)
    sock.setblocking(False)
    return sock


def build_telemetry_service(
    args: argparse.Namespace,
    serve_dir: Path | None,
) -> tuple[TelemetryService | None, Path]:
    env_path = resolve_telemetry_env_path(serve_dir)
    migrated = migrate_legacy_release_env(env_path)
    if migrated is not None:
        sys.stdout.write(f"[telemetry] migrated legacy config {migrated} -> {env_path}\n")
        sys.stdout.flush()
    script_dir = Path(__file__).resolve().parent
    for env_cand in (
        env_path,
        script_dir.parent / "telemetry.env",
        script_dir.parent.parent / "telemetry.env",
        script_dir / "telemetry.env",
    ):
        load_env_file(env_cand)

    cfg = TelemetryConfig.from_env()
    if not cfg.enabled:
        return None, env_path
    q_path = discover_questions_file(args.questions_file, serve_dir)
    if q_path is None:
        sys.stderr.write("[telemetry] questions.json not found; telemetry disabled\n")
        sys.stderr.flush()
        return None, env_path
    catalog = load_question_catalog(q_path)
    return TelemetryService(cfg, catalog), env_path


async def run_worker(
    args: argparse.Namespace,
    serve_dir: Path | None,
    use_reuseport: bool = False,
) -> int:
    app_version = resolve_version(serve_dir or Path(__file__).resolve().parent)
    if args.telemetry_only:
        assets: dict[str, AssetEntry] = {}
        health_payload = json.dumps(
            {"status": "ok", "version": app_version, "mode": "telemetry-only"},
            separators=(",", ":"),
        ).encode("utf-8")
        health_entry = build_asset_entry(
            health_payload,
            "application/json; charset=utf-8",
            email.utils.formatdate(time.time(), usegmt=True),
            "no-cache",
            True,
        )
    else:
        assert serve_dir is not None
        assets, health_entry = load_static_assets(serve_dir, app_version)

    telemetry, env_path = build_telemetry_service(args, serve_dir)
    if telemetry is not None:
        await telemetry.start()

    sync_redis = telemetry.redis if telemetry is not None else None
    own_sync_redis: AsyncRedisPool | None = None
    if sync_redis is None:
        r_host = os.environ.get("REDIS_HOST", "").strip()
        if r_host:
            own_sync_redis = AsyncRedisPool(
                host=r_host,
                port=int(os.environ.get("REDIS_PORT", "6379") or 6379),
                password=os.environ.get("REDIS_PASSWORD", ""),
                db=int(os.environ.get("REDIS_DB", "0") or 0),
            )
            sync_redis = own_sync_redis

    sync_service = SyncService(SyncConfig.from_env(), redis=sync_redis)
    await sync_service.start()

    http_server = AsyncHttpServer(
        assets,
        health_entry,
        access_log=args.access_log,
        telemetry=telemetry,
        sync_service=sync_service,
        app_version=app_version,
        env_path=env_path,
        serve_dir=serve_dir,
        questions_file=args.questions_file,
    )

    if use_reuseport:
        srv_sock = _create_reuseport_socket(args.host, args.port)
        server = await asyncio.start_server(
            http_server.handle_client,
            sock=srv_sock,
            limit=65536,
        )
    else:
        server = await asyncio.start_server(
            http_server.handle_client,
            host=args.host,
            port=args.port,
            backlog=4096,
            reuse_address=True,
            limit=65536,
        )

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    mode_str = "telemetry-only" if args.telemetry_only else str(serve_dir)
    tel_str = " + telemetry" if telemetry is not None else ""
    sys.stdout.write(
        f"xigai-exam-prep ({app_version}) serving {mode_str}{tel_str} on http://{args.host}:{args.port} (asyncio)\n"
    )
    sys.stdout.flush()

    try:
        await stop_event.wait()
    finally:
        server.close()
        await server.wait_closed()
        await sync_service.stop()
        if own_sync_redis is not None:
            await own_sync_redis.close()
        if http_server.telemetry is not None:
            await http_server.telemetry.stop()
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    serve_dir: Path | None = None
    if not args.telemetry_only:
        serve_dir = args.dir.resolve()
        if not (serve_dir / "index.html").is_file():
            sys.stderr.write(f"Error: index.html not found in {serve_dir}\n")
            return 1

    # Load canonical env (and auto-migrate legacy release env) early to detect TELEMETRY_WORKERS
    env_path = resolve_telemetry_env_path(serve_dir)
    migrated = migrate_legacy_release_env(env_path)
    if migrated is not None:
        sys.stdout.write(f"[telemetry] migrated legacy config {migrated} -> {env_path}\n")
        sys.stdout.flush()
    script_dir = Path(__file__).resolve().parent
    for env_cand in (
        env_path,
        script_dir.parent / "telemetry.env",
        script_dir.parent.parent / "telemetry.env",
        script_dir / "telemetry.env",
    ):
        load_env_file(env_cand)

    workers = args.workers or max(1, int(os.environ.get("TELEMETRY_WORKERS", "1") or 1))
    can_fork = workers > 1 and hasattr(os, "fork") and hasattr(socket, "SO_REUSEPORT")

    if can_fork:
        child_pids: list[int] = []
        for _ in range(workers):
            pid = os.fork()
            if pid == 0:
                try:
                    return asyncio.run(run_worker(args, serve_dir, use_reuseport=True))
                except KeyboardInterrupt:
                    return 0
            child_pids.append(pid)

        def forward_stop(signum: int, _frame: Any) -> None:
            for cpid in child_pids:
                try:
                    os.kill(cpid, signum)
                except OSError:
                    pass

        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, forward_stop)

        exit_code = 0
        for cpid in child_pids:
            _, status = os.waitpid(cpid, 0)
            if os.WIFEXITED(status) and os.WEXITSTATUS(status) != 0:
                exit_code = os.WEXITSTATUS(status)
        return exit_code

    try:
        return asyncio.run(run_worker(args, serve_dir, use_reuseport=False))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
