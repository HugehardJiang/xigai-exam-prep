#!/usr/bin/env python3
"""High-concurrency psychometric telemetry engine for XiGai Exam Prep.

Uses pure Python 3.9+ stdlib asyncio with pipelined RESP2 Redis + batched
background MySQL persistence, requiring zero external pip dependencies on the
main HTTP hot path. Also supports an in-memory store for isolated unit tests
and lightweight previews.
"""

from __future__ import annotations

import asyncio
from collections import deque
import dataclasses
import email.utils
import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import time
from typing import Any

try:
    import pymysql  # type: ignore
except ImportError:  # pragma: no cover
    pymysql = None  # type: ignore

ALLOWED_SOURCES = frozenset({"practice", "exam", "multi_drill", "judge_drill"})
ALLOWED_VOTES = frozenset({"gem", "trash", "none"})
RT_BUCKET_UPPER_MS = (1500, 2500, 4000, 6000, 9000, 13000, 18000, 25000, 35000, 50000, 75000, 180000)

BETA_PRIORS: dict[str, tuple[float, float]] = {
    "single": (0.72, 4.0),
    "multiple": (0.52, 4.0),
    "judge": (0.76, 4.0),
}

REJECTION_REASONS = (
    "rate_limited",
    "invalid_payload",
    "invalid_question",
    "non_first_attempt",
    "repeat_exposure",
    "rapid_guess",
    "rapid_memorize",
    "straightlining",
    "low_effort_session",
    "all_wrong_outlier",
    "careless_guesser",
    "rote_memorizer",
    "vote_rate_limited",
    "vote_invalid_payload",
    "vote_unseen",
    "vote_low_trust",
    "vote_no_change",
)


@dataclasses.dataclass(frozen=True)
class QuestionMeta:
    id: str
    q_type: str
    answer_keys: frozenset[str]
    option_keys: tuple[str, ...]
    text_len: int
    rt_floor_ms: int
    expected_normal_rt_ms: float


@dataclasses.dataclass(frozen=True)
class TelemetryConfig:
    enabled: bool = False
    redis_host: str = ""
    redis_port: int = 6379
    redis_password: str = ""
    redis_db: int = 0
    mysql_host: str = ""
    mysql_port: int = 3306
    mysql_user: str = "xigai"
    mysql_password: str = ""
    mysql_database: str = "xigai_telemetry"
    salt: str = "xigai-default-salt-change-me"
    admin_token: str = ""
    allowed_origins: tuple[str, ...] = ("https://my.buugoo.com",)
    min_samples: int = 5
    value_min_answers: int = 10
    value_min_votes: int = 5
    rate_limit_per_min: int = 60
    vote_rate_limit_per_min: int = 30
    max_queue_size: int = 50000
    max_vote_queue_size: int = 20000

    @classmethod
    def from_env(cls) -> "TelemetryConfig":
        raw_enabled = os.environ.get("TELEMETRY_ENABLED", "0").strip().lower()
        enabled = raw_enabled in ("1", "true", "yes", "on")
        origins_raw = os.environ.get("TELEMETRY_ALLOWED_ORIGINS", "https://my.buugoo.com")
        origins = tuple(o.strip().rstrip("/") for o in origins_raw.split(",") if o.strip())
        return cls(
            enabled=enabled,
            redis_host=os.environ.get("REDIS_HOST", "").strip(),
            redis_port=int(os.environ.get("REDIS_PORT", "6379") or 6379),
            redis_password=os.environ.get("REDIS_PASSWORD", ""),
            redis_db=int(os.environ.get("REDIS_DB", "0") or 0),
            mysql_host=os.environ.get("MYSQL_HOST", "").strip(),
            mysql_port=int(os.environ.get("MYSQL_PORT", "3306") or 3306),
            mysql_user=os.environ.get("MYSQL_USER", "xigai").strip() or "xigai",
            mysql_password=os.environ.get("MYSQL_PASSWORD", ""),
            mysql_database=os.environ.get("MYSQL_DATABASE", "xigai_telemetry").strip() or "xigai_telemetry",
            salt=os.environ.get("TELEMETRY_SALT", "xigai-default-salt-change-me"),
            admin_token=os.environ.get("TELEMETRY_ADMIN_TOKEN", "").strip(),
            allowed_origins=origins,
            min_samples=max(1, int(os.environ.get("TELEMETRY_MIN_SAMPLES", "5") or 5)),
            value_min_answers=max(5, int(os.environ.get("TELEMETRY_VALUE_MIN_ANSWERS", "10") or 10)),
            value_min_votes=max(2, int(os.environ.get("TELEMETRY_VALUE_MIN_VOTES", "5") or 5)),
            rate_limit_per_min=max(10, int(os.environ.get("TELEMETRY_RATE_LIMIT_PER_MIN", "60") or 60)),
            vote_rate_limit_per_min=max(5, int(os.environ.get("TELEMETRY_VOTE_RATE_LIMIT_PER_MIN", "30") or 30)),
        )


SAFE_DB_NAME_RE = re.compile(r"^[A-Za-z0-9_]{1,64}$")
SAFE_HOST_RE = re.compile(r"^[A-Za-z0-9._:\-\[\]]{1,255}$")


def parse_env_dict(path: Path) -> dict[str, str]:
    parsed: dict[str, str] = {}
    if not path.is_file():
        return parsed
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        parsed[k.strip()] = v.strip().strip('"').strip("'")
    return parsed


def load_env_file(path: Path, override: bool = False) -> None:
    """Load key=val pairs from an env file into os.environ."""
    for k, v in parse_env_dict(path).items():
        if override or k not in os.environ:
            os.environ[k] = v


def resolve_telemetry_env_path(serve_dir: Path | None = None) -> Path:
    explicit = os.environ.get("TELEMETRY_ENV_FILE", "").strip()
    if explicit:
        return Path(explicit).expanduser()
    base_dir = serve_dir.resolve().parent if serve_dir is not None else Path(__file__).resolve().parent.parent
    if base_dir.parent.name == "releases":
        return base_dir.parent.parent / "telemetry.env"
    return base_dir / "telemetry.env"


def migrate_legacy_release_env(env_path: Path) -> Path | None:
    """Move a telemetry.env mistakenly created under releases/<ver>/ to install root."""
    if env_path.is_file():
        return None
    install_dir = env_path.parent
    candidates: list[Path] = []
    seen_real: set[Path] = set()

    def _collect(candidate: Path) -> None:
        try:
            if candidate.is_file():
                resolved = candidate.resolve()
                if resolved not in seen_real and resolved != env_path.resolve():
                    seen_real.add(resolved)
                    candidates.append(candidate)
        except OSError:
            pass

    releases_dir = install_dir / "releases"
    if releases_dir.is_dir():
        for p in releases_dir.glob("*/telemetry.env"):
            _collect(p)
    _collect(install_dir / "current" / "telemetry.env")

    if not candidates:
        return None

    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    src = candidates[0]
    try:
        content = src.read_bytes()
        env_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = env_path.with_suffix(".env.migrating")
        tmp_path.write_bytes(content)
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, env_path)
        os.chmod(env_path, 0o600)
        try:
            src.unlink()
        except OSError:
            pass
        return src
    except OSError:
        return None


def is_setup_locked(env_path: Path) -> bool:
    if os.environ.get("TELEMETRY_DISABLE_SETUP", "").strip() in ("1", "true", "yes"):
        return True
    if os.environ.get("TELEMETRY_SETUP_LOCKED", "").strip() in ("1", "true", "yes"):
        return True
    if env_path.is_file():
        data = parse_env_dict(env_path)
        if data.get("TELEMETRY_SETUP_LOCKED", "").lower() in ("1", "true", "yes"):
            return True
        if data.get("TELEMETRY_ENABLED", "").lower() in ("1", "true", "yes") and data.get(
            "TELEMETRY_SETUP_LOCKED", ""
        ).lower() not in ("0", "false", "no"):
            return True
    return False


def is_origin_allowed_for_host(
    origin: str,
    host_header: str,
    allowed_origins: tuple[str, ...] = ("https://my.buugoo.com",),
) -> bool:
    if not origin:
        return True
    clean = origin.strip().rstrip("/")
    if clean in allowed_origins:
        return True
    if host_header:
        host_only = host_header.strip()
        if clean in (f"https://{host_only}", f"http://{host_only}"):
            return True
    return clean.startswith("http://127.0.0.1") or clean.startswith("http://localhost")


async def test_redis_connection(
    host: str,
    port: int,
    password: str = "",
    db: int = 0,
) -> dict[str, Any]:
    if not host or not SAFE_HOST_RE.match(host):
        return {"ok": False, "latencyMs": 0.0, "message": "Redis 主机地址格式无效"}
    if not (1 <= port <= 65535) or not (0 <= db <= 15):
        return {"ok": False, "latencyMs": 0.0, "message": "Redis 端口或 DB 编号超出范围"}

    pool = AsyncRedisPool(host=host, port=port, password=password, db=db, max_conns=2)
    t0 = time.perf_counter()
    try:
        res = await pool.pipeline([("PING",)])
        dt = round((time.perf_counter() - t0) * 1000.0, 1)
        if res == ["PONG"]:
            return {"ok": True, "latencyMs": dt, "message": f"Redis 连接正常 (PONG, {dt}ms)"}
        return {"ok": False, "latencyMs": dt, "message": f"Redis 响应异常: {res}"}
    except Exception as exc:
        dt = round((time.perf_counter() - t0) * 1000.0, 1)
        return {"ok": False, "latencyMs": dt, "message": f"Redis 连接失败: {exc}"}
    finally:
        await pool.close()


def _test_pymysql_sync(
    host: str,
    port: int,
    user: str,
    password: str,
    database: str,
    schema_sql: str,
    ensure_db: bool,
) -> None:
    assert pymysql is not None
    conn = pymysql.connect(
        host=host,
        port=port,
        user=user,
        password=password,
        charset="utf8mb4",
        connect_timeout=4,
        read_timeout=6,
        write_timeout=6,
        autocommit=True,
    )
    try:
        with conn.cursor() as cur:
            if ensure_db:
                cur.execute(
                    f"CREATE DATABASE IF NOT EXISTS `{database}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
                )
                cur.execute(f"USE `{database}`")
                for stmt in schema_sql.split(";"):
                    s = stmt.strip()
                    if s:
                        cur.execute(s)
            else:
                cur.execute("SELECT 1")
                cur.execute(f"SHOW DATABASES LIKE {_sql_quote(database)}")
                row = cur.fetchone()
                if not row:
                    # Try creating check only on ensure_db, else test USE or permissions
                    cur.execute("SELECT 1")
    finally:
        conn.close()


async def test_mysql_connection(
    host: str,
    port: int,
    user: str,
    password: str,
    database: str,
    schema_path: Path | None = None,
    ensure_db: bool = False,
) -> dict[str, Any]:
    if not host or not SAFE_HOST_RE.match(host):
        return {"ok": False, "latencyMs": 0.0, "message": "MySQL 主机地址格式无效"}
    if not (1 <= port <= 65535):
        return {"ok": False, "latencyMs": 0.0, "message": "MySQL 端口无效"}
    if not user or len(user) > 64:
        return {"ok": False, "latencyMs": 0.0, "message": "MySQL 用户名无效"}
    if not SAFE_DB_NAME_RE.match(database):
        return {"ok": False, "latencyMs": 0.0, "message": "数据库名仅允许字母、数字和下划线"}

    mysql_bin = shutil.which("mysql")
    if pymysql is None and mysql_bin is None:
        return {
            "ok": False,
            "latencyMs": 0.0,
            "message": "服务器未检测到 mysql 客户端或 pymysql 驱动（可在 MySQL 开启开关处关闭以使用纯 Redis 模式）",
        }

    schema_sql = schema_path.read_text(encoding="utf-8") if schema_path and schema_path.is_file() else ""
    t0 = time.perf_counter()
    try:
        if pymysql is not None:
            await asyncio.to_thread(
                _test_pymysql_sync, host, port, user, password, database, schema_sql, ensure_db
            )
        else:
            assert mysql_bin is not None
            env = os.environ.copy()
            if password:
                env["MYSQL_PWD"] = password
            else:
                env.pop("MYSQL_PWD", None)
            sql_parts = []
            if ensure_db:
                sql_parts.append(
                    f"CREATE DATABASE IF NOT EXISTS `{database}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;"
                )
                sql_parts.append(f"USE `{database}`;")
                if schema_sql:
                    sql_parts.append(schema_sql)
            else:
                sql_parts.append("SELECT 1;")
            cmd = [
                mysql_bin,
                f"-h{host}",
                f"-P{port}",
                f"-u{user}",
                "--connect-timeout=4",
                "--default-character-set=utf8mb4",
            ]
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
            )
            _, stderr = await asyncio.wait_for(
                proc.communicate("\n".join(sql_parts).encode("utf-8")),
                timeout=8.0,
            )
            if proc.returncode != 0:
                err = stderr.decode("utf-8", "replace").strip()
                raise RuntimeError(err or f"exit {proc.returncode}")

        dt = round((time.perf_counter() - t0) * 1000.0, 1)
        msg = f"MySQL 连接并建表成功 ({dt}ms)" if ensure_db else f"MySQL 连通性验证通过 ({dt}ms)"
        return {"ok": True, "latencyMs": dt, "message": msg}
    except Exception as exc:
        dt = round((time.perf_counter() - t0) * 1000.0, 1)
        return {"ok": False, "latencyMs": dt, "message": f"MySQL 连接失败: {exc}"}


def write_locked_telemetry_env(
    env_path: Path,
    params: dict[str, Any],
) -> tuple[TelemetryConfig, str, str]:
    """Persist locked telemetry.env (chmod 0600) and load into os.environ."""
    salt = secrets.token_hex(16)
    admin_token = secrets.token_hex(16)

    def _clean(val: Any) -> str:
        return str(val or "").replace("\r", "").replace("\n", "").strip()

    redis_host = _clean(params.get("redisHost"))
    redis_port = int(params.get("redisPort") or 6379)
    redis_pass = _clean(params.get("redisPassword"))
    redis_db = int(params.get("redisDb") or 0)

    mysql_enabled = bool(params.get("mysqlEnabled", True))
    mysql_host = _clean(params.get("mysqlHost")) if mysql_enabled else ""
    mysql_port = int(params.get("mysqlPort") or 3306)
    mysql_user = _clean(params.get("mysqlUser") or "xigai")
    mysql_pass = _clean(params.get("mysqlPassword")) if mysql_enabled else ""
    mysql_db = _clean(params.get("mysqlDatabase") or "xigai_telemetry")

    allowed_origins = _clean(params.get("allowedOrigins") or "https://my.buugoo.com")
    min_samples = max(1, min(100, int(params.get("minSamples") or 5)))
    workers = max(1, min(16, int(params.get("workers") or 4)))

    lines = [
        "# Auto-generated by XiGai Telemetry Visual Setup Wizard",
        "TELEMETRY_ENABLED=1",
        "TELEMETRY_SETUP_LOCKED=1",
        f"REDIS_HOST={redis_host}",
        f"REDIS_PORT={redis_port}",
        f"REDIS_PASSWORD={redis_pass}",
        f"REDIS_DB={redis_db}",
        f"MYSQL_HOST={mysql_host}",
        f"MYSQL_PORT={mysql_port}",
        f"MYSQL_USER={mysql_user}",
        f"MYSQL_PASSWORD={mysql_pass}",
        f"MYSQL_DATABASE={mysql_db}",
        f"TELEMETRY_SALT={salt}",
        f"TELEMETRY_ADMIN_TOKEN={admin_token}",
        f"TELEMETRY_ALLOWED_ORIGINS={allowed_origins}",
        f"TELEMETRY_MIN_SAMPLES={min_samples}",
        "TELEMETRY_RATE_LIMIT_PER_MIN=60",
        f"TELEMETRY_WORKERS={workers}",
        "",
    ]

    env_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = env_path.with_suffix(".env.tmp")
    tmp_path.write_text("\n".join(lines), encoding="utf-8")
    os.chmod(tmp_path, 0o600)
    os.replace(tmp_path, env_path)
    os.chmod(env_path, 0o600)
    load_env_file(env_path, override=True)
    return TelemetryConfig.from_env(), salt, admin_token


def load_question_catalog(questions_path: Path) -> dict[str, QuestionMeta]:
    data = json.loads(questions_path.read_text(encoding="utf-8"))
    catalog: dict[str, QuestionMeta] = {}
    for q in data.get("questions", []):
        qid = str(q["id"])
        q_type = str(q["type"])
        opts = q.get("options", [])
        opt_keys = tuple(str(o["key"]) for o in opts)
        ans_keys = frozenset(str(k) for k in q.get("answer", []))
        text_len = len(str(q.get("stem", ""))) + sum(len(str(o.get("text", ""))) for o in opts)
        if q_type == "multiple":
            floor = max(1800, min(4500, 650 + text_len * 42))
        else:
            floor = max(1100, min(3200, 450 + text_len * 38))
        expected_normal = max(5500.0, floor * 2.8)
        catalog[qid] = QuestionMeta(
            id=qid,
            q_type=q_type,
            answer_keys=ans_keys,
            option_keys=opt_keys,
            text_len=text_len,
            rt_floor_ms=floor,
            expected_normal_rt_ms=expected_normal,
        )

    vault_catalog_path = questions_path.parent / "vault_telemetry_catalog.json"
    if vault_catalog_path.is_file():
        vdata = json.loads(vault_catalog_path.read_text(encoding="utf-8"))
        for vq in vdata.get("questions", []):
            qid = str(vq["id"])
            if qid in catalog:
                continue
            q_type = str(vq["type"])
            opt_keys = tuple(str(k) for k in vq.get("optionKeys", []))
            ans_keys = frozenset(str(k) for k in vq.get("answer", []))
            text_len = int(vq.get("textLen", 60))
            if q_type == "multiple":
                floor = max(1800, min(4500, 650 + text_len * 42))
            else:
                floor = max(1100, min(3200, 450 + text_len * 38))
            expected_normal = max(5500.0, floor * 2.8)
            catalog[qid] = QuestionMeta(
                id=qid,
                q_type=q_type,
                answer_keys=ans_keys,
                option_keys=opt_keys,
                text_len=text_len,
                rt_floor_ms=floor,
                expected_normal_rt_ms=expected_normal,
            )

    return catalog


def discover_questions_file(explicit: Path | None = None, serve_dir: Path | None = None) -> Path | None:
    candidates: list[Path] = []
    if explicit is not None:
        candidates.append(explicit)
    env_q = os.environ.get("TELEMETRY_QUESTIONS_FILE", "").strip()
    if env_q:
        candidates.append(Path(env_q))
    if serve_dir is not None:
        candidates.append(serve_dir / "data" / "questions.json")
        candidates.append(serve_dir.parent / "src" / "data" / "questions.json")
    here = Path(__file__).resolve().parent.parent
    candidates.extend([
        here / "dist" / "data" / "questions.json",
        here / "public" / "data" / "questions.json",
        here / "src" / "data" / "questions.json",
        Path("dist/data/questions.json"),
        Path("public/data/questions.json"),
        Path("src/data/questions.json"),
    ])
    for path in candidates:
        if path.is_file():
            return path.resolve()
    return None


def encode_resp2(*args: Any) -> bytes:
    parts = [f"*{len(args)}\r\n".encode("ascii")]
    for arg in args:
        if isinstance(arg, bytes):
            raw = arg
        else:
            raw = str(arg).encode("utf-8")
        parts.append(f"${len(raw)}\r\n".encode("ascii"))
        parts.append(raw)
        parts.append(b"\r\n")
    return b"".join(parts)


async def read_resp2(reader: asyncio.StreamReader) -> Any:
    line = await reader.readuntil(b"\r\n")
    if not line:
        raise EOFError("Redis connection closed")
    prefix = line[:1]
    payload = line[1:-2]
    if prefix == b"+":
        return payload.decode("utf-8", "replace")
    if prefix == b"-":
        raise RuntimeError(f"Redis error: {payload.decode('utf-8', 'replace')}")
    if prefix == b":":
        return int(payload)
    if prefix == b"$":
        size = int(payload)
        if size == -1:
            return None
        data = await reader.readexactly(size + 2)
        return data[:-2].decode("utf-8", "replace")
    if prefix == b"*":
        count = int(payload)
        if count == -1:
            return None
        return [await read_resp2(reader) for _ in range(count)]
    raise ValueError(f"Unknown RESP2 prefix: {prefix!r}")


class AsyncRedisPool:
    """Minimal pure-stdlib async RESP2 Redis pool supporting pipelining."""

    def __init__(
        self,
        host: str,
        port: int = 6379,
        password: str = "",
        db: int = 0,
        max_conns: int = 16,
    ) -> None:
        self.host = host
        self.port = port
        self.password = password
        self.db = db
        self._pool: asyncio.Queue[tuple[asyncio.StreamReader, asyncio.StreamWriter]] = asyncio.Queue(
            maxsize=max_conns
        )
        self.last_ok = False
        self.last_error = ""

    async def _connect(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(self.host, self.port),
            timeout=3.0,
        )
        if self.password:
            writer.write(encode_resp2("AUTH", self.password))
            await writer.drain()
            await asyncio.wait_for(read_resp2(reader), timeout=3.0)
        if self.db:
            writer.write(encode_resp2("SELECT", self.db))
            await writer.drain()
            await asyncio.wait_for(read_resp2(reader), timeout=3.0)
        return reader, writer

    async def pipeline(self, commands: list[tuple[Any, ...]]) -> list[Any]:
        if not commands:
            return []
        reader: asyncio.StreamReader | None = None
        writer: asyncio.StreamWriter | None = None
        try:
            try:
                reader, writer = self._pool.get_nowait()
            except asyncio.QueueEmpty:
                reader, writer = await self._connect()

            buf = b"".join(encode_resp2(*cmd) for cmd in commands)
            writer.write(buf)
            await asyncio.wait_for(writer.drain(), timeout=5.0)
            results = [await asyncio.wait_for(read_resp2(reader), timeout=5.0) for _ in commands]
            self.last_ok = True
            self.last_error = ""
            try:
                self._pool.put_nowait((reader, writer))
            except asyncio.QueueFull:
                writer.close()
            return results
        except Exception as exc:
            self.last_ok = False
            self.last_error = str(exc)
            if writer is not None:
                try:
                    writer.close()
                except Exception:
                    pass
            raise

    async def ping(self) -> bool:
        try:
            res = await self.pipeline([("PING",)])
            return res == ["PONG"]
        except Exception:
            return False

    async def close(self) -> None:
        while not self._pool.empty():
            try:
                _, writer = self._pool.get_nowait()
                writer.close()
            except Exception:
                break


def _sql_quote(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace("\0", "\\0")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("'", "\\'")
        .replace('"', '\\"')
        .replace("\x1a", "\\Z")
    )
    return f"'{escaped}'"


class MySQLPersistence:
    """Async batched MySQL persistence using pymysql if installed, else mysql CLI."""

    def __init__(self, cfg: TelemetryConfig, schema_path: Path) -> None:
        self.cfg = cfg
        self.schema_path = schema_path
        self.mysql_bin = shutil.which("mysql")
        self.available = bool(cfg.mysql_host and (pymysql is not None or self.mysql_bin))
        self.last_ok = False
        self.last_error = ""

    def _run_pymysql(self, sql_statements: list[str], fetch: bool = False) -> list[dict[str, Any]]:
        assert pymysql is not None
        conn = pymysql.connect(
            host=self.cfg.mysql_host,
            port=self.cfg.mysql_port,
            user=self.cfg.mysql_user,
            password=self.cfg.mysql_password,
            database=self.cfg.mysql_database,
            charset="utf8mb4",
            connect_timeout=5,
            read_timeout=10,
            write_timeout=10,
            autocommit=True,
            cursorclass=pymysql.cursors.DictCursor,
        )
        try:
            rows: list[dict[str, Any]] = []
            with conn.cursor() as cur:
                for stmt in sql_statements:
                    cur.execute(stmt)
                    if fetch:
                        rows = list(cur.fetchall())
            return rows
        finally:
            conn.close()

    async def execute_sql(self, sql_text: str) -> str:
        if not self.available:
            return ""
        if pymysql is not None:
            stmts = [s.strip() for s in sql_text.split(";\n") if s.strip()]
            await asyncio.to_thread(self._run_pymysql, stmts, False)
            self.last_ok = True
            self.last_error = ""
            return ""

        assert self.mysql_bin is not None
        env = os.environ.copy()
        if self.cfg.mysql_password:
            env["MYSQL_PWD"] = self.cfg.mysql_password
        else:
            env.pop("MYSQL_PWD", None)
        cmd = [
            self.mysql_bin,
            f"-h{self.cfg.mysql_host}",
            f"-P{self.cfg.mysql_port}",
            f"-u{self.cfg.mysql_user}",
            "--default-character-set=utf8mb4",
            self.cfg.mysql_database,
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(sql_text.encode("utf-8")),
            timeout=15.0,
        )
        if proc.returncode != 0:
            err = stderr.decode("utf-8", "replace").strip()
            self.last_ok = False
            self.last_error = err
            raise RuntimeError(f"MySQL command failed ({proc.returncode}): {err}")
        self.last_ok = True
        self.last_error = ""
        return stdout.decode("utf-8", "replace")

    async def ensure_schema(self) -> None:
        if not self.available or not self.schema_path.is_file():
            return
        sql = self.schema_path.read_text(encoding="utf-8")
        await self.execute_sql(sql)
        await self._ensure_quality_column()

    async def _ensure_quality_column(self) -> None:
        if not self.available:
            return
        check_sql = (
            "SELECT COUNT(*) AS cnt FROM INFORMATION_SCHEMA.COLUMNS "
            f"WHERE TABLE_SCHEMA={_sql_quote(self.cfg.mysql_database)} "
            "AND TABLE_NAME='telemetry_question_stats' "
            "AND COLUMN_NAME='quality_json'"
        )
        try:
            has_col = False
            if pymysql is not None:
                rows = await asyncio.to_thread(self._run_pymysql, [check_sql], True)
                if rows and int(rows[0].get("cnt", 0)) > 0:
                    has_col = True
            else:
                assert self.mysql_bin is not None
                env = os.environ.copy()
                if self.cfg.mysql_password:
                    env["MYSQL_PWD"] = self.cfg.mysql_password
                else:
                    env.pop("MYSQL_PWD", None)
                cmd = [
                    self.mysql_bin,
                    "--batch",
                    "--raw",
                    "-N",
                    f"-h{self.cfg.mysql_host}",
                    f"-P{self.cfg.mysql_port}",
                    f"-u{self.cfg.mysql_user}",
                    "--default-character-set=utf8mb4",
                    self.cfg.mysql_database,
                    "-e",
                    check_sql,
                ]
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    env=env,
                )
                stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=8.0)
                if proc.returncode == 0 and stdout.decode("utf-8", "replace").strip().isdigit():
                    has_col = int(stdout.decode("utf-8", "replace").strip()) > 0
            if not has_col:
                await self.execute_sql(
                    "ALTER TABLE telemetry_question_stats ADD COLUMN quality_json TEXT NULL;"
                )
        except Exception as exc:
            sys.stderr.write(f"[telemetry] schema column check warning: {exc}\n")
            sys.stderr.flush()

    async def load_all_questions(self) -> dict[str, dict[str, Any]]:
        if not self.available:
            return {}
        query = (
            "SELECT question_id, q_type, n_raw, n_eff, correct_eff, rt_sum_ms, rt_count, "
            "elo_b, opt_counts_json, wrong_counts_json, missed_counts_json, rt_buckets_json, quality_json "
            "FROM telemetry_question_stats"
        )
        if pymysql is not None:
            rows = await asyncio.to_thread(self._run_pymysql, [query], True)
            self.last_ok = True
            self.last_error = ""
        else:
            assert self.mysql_bin is not None
            env = os.environ.copy()
            if self.cfg.mysql_password:
                env["MYSQL_PWD"] = self.cfg.mysql_password
            else:
                env.pop("MYSQL_PWD", None)
            cmd = [
                self.mysql_bin,
                "--batch",
                "--raw",
                f"-h{self.cfg.mysql_host}",
                f"-P{self.cfg.mysql_port}",
                f"-u{self.cfg.mysql_user}",
                "--default-character-set=utf8mb4",
                self.cfg.mysql_database,
                "-e",
                query,
            ]
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=15.0)
            if proc.returncode != 0:
                err = stderr.decode("utf-8", "replace").strip()
                self.last_ok = False
                self.last_error = err
                raise RuntimeError(f"MySQL load failed: {err}")
            self.last_ok = True
            self.last_error = ""
            lines = [ln for ln in stdout.decode("utf-8", "replace").splitlines() if ln.strip()]
            rows = []
            if len(lines) > 1:
                headers = lines[0].split("\t")
                for ln in lines[1:]:
                    cols = ln.split("\t")
                    if len(cols) == len(headers):
                        rows.append(dict(zip(headers, cols)))

        loaded: dict[str, dict[str, Any]] = {}
        for row in rows:
            qid = str(row["question_id"])
            raw_quality = row.get("quality_json")
            quality: dict[str, Any] = {}
            if raw_quality and str(raw_quality) not in ("NULL", "None", "null"):
                try:
                    parsed_q = json.loads(str(raw_quality))
                    if isinstance(parsed_q, dict):
                        quality = parsed_q
                except Exception:
                    quality = {}
            loaded[qid] = {
                "question_id": qid,
                "q_type": str(row["q_type"]),
                "n_raw": int(row["n_raw"]),
                "n_eff": float(row["n_eff"]),
                "correct_eff": float(row["correct_eff"]),
                "rt_sum_ms": float(row["rt_sum_ms"]),
                "rt_count": int(row["rt_count"]),
                "elo_b": float(row["elo_b"]),
                "opt_counts": json.loads(str(row["opt_counts_json"]) or "{}"),
                "wrong_counts": json.loads(str(row["wrong_counts_json"]) or "{}"),
                "missed_counts": json.loads(str(row["missed_counts_json"]) or "{}"),
                "rt_buckets": json.loads(str(row["rt_buckets_json"]) or "[0,0,0,0,0,0,0,0,0,0,0,0]"),
                "theta_c_sum": float(quality.get("theta_c_sum", 0.0)),
                "theta_c_n": float(quality.get("theta_c_n", 0.0)),
                "theta_w_sum": float(quality.get("theta_w_sum", 0.0)),
                "theta_w_n": float(quality.get("theta_w_n", 0.0)),
                "gem_raw": int(quality.get("gem_raw", 0)),
                "trash_raw": int(quality.get("trash_raw", 0)),
                "gem_eff": float(quality.get("gem_eff", 0.0)),
                "trash_eff": float(quality.get("trash_eff", 0.0)),
            }
        return loaded

    async def flush_batch(
        self,
        question_states: list[dict[str, Any]],
        rejection_deltas: dict[str, int],
    ) -> None:
        if not self.available or (not question_states and not rejection_deltas):
            return
        stmts: list[str] = []
        if question_states:
            values = []
            for st in question_states:
                quality_obj = {
                    "theta_c_sum": round(float(st.get("theta_c_sum", 0.0)), 4),
                    "theta_c_n": round(float(st.get("theta_c_n", 0.0)), 4),
                    "theta_w_sum": round(float(st.get("theta_w_sum", 0.0)), 4),
                    "theta_w_n": round(float(st.get("theta_w_n", 0.0)), 4),
                    "gem_raw": int(st.get("gem_raw", 0)),
                    "trash_raw": int(st.get("trash_raw", 0)),
                    "gem_eff": round(float(st.get("gem_eff", 0.0)), 4),
                    "trash_eff": round(float(st.get("trash_eff", 0.0)), 4),
                }
                values.append(
                    "("
                    f"{_sql_quote(st['question_id'])},"
                    f"{_sql_quote(st['q_type'])},"
                    f"{int(st['n_raw'])},"
                    f"{float(st['n_eff']):.6f},"
                    f"{float(st['correct_eff']):.6f},"
                    f"{float(st['rt_sum_ms']):.3f},"
                    f"{int(st['rt_count'])},"
                    f"{float(st['elo_b']):.6f},"
                    f"{_sql_quote(json.dumps(st['opt_counts'], separators=(',', ':')))},"
                    f"{_sql_quote(json.dumps(st['wrong_counts'], separators=(',', ':')))},"
                    f"{_sql_quote(json.dumps(st['missed_counts'], separators=(',', ':')))},"
                    f"{_sql_quote(json.dumps(st['rt_buckets'], separators=(',', ':')))},"
                    f"{_sql_quote(json.dumps(quality_obj, separators=(',', ':')))}"
                    ")"
                )
            stmts.append(
                "INSERT INTO telemetry_question_stats "
                "(question_id, q_type, n_raw, n_eff, correct_eff, rt_sum_ms, rt_count, elo_b, "
                "opt_counts_json, wrong_counts_json, missed_counts_json, rt_buckets_json, quality_json) VALUES "
                + ",".join(values)
                + " ON DUPLICATE KEY UPDATE "
                "n_raw=GREATEST(n_raw, VALUES(n_raw)),"
                "n_eff=GREATEST(n_eff, VALUES(n_eff)),"
                "correct_eff=VALUES(correct_eff),"
                "rt_sum_ms=VALUES(rt_sum_ms),"
                "rt_count=GREATEST(rt_count, VALUES(rt_count)),"
                "elo_b=VALUES(elo_b),"
                "opt_counts_json=VALUES(opt_counts_json),"
                "wrong_counts_json=VALUES(wrong_counts_json),"
                "missed_counts_json=VALUES(missed_counts_json),"
                "rt_buckets_json=VALUES(rt_buckets_json),"
                "quality_json=VALUES(quality_json);"
            )

        if rejection_deltas:
            rej_vals = []
            for reason, delta in rejection_deltas.items():
                if delta > 0:
                    rej_vals.append(f"({_sql_quote(reason)}, {int(delta)})")
            if rej_vals:
                stmts.append(
                    "INSERT INTO telemetry_rejection_stats (reason, total_count) VALUES "
                    + ",".join(rej_vals)
                    + " ON DUPLICATE KEY UPDATE total_count = total_count + VALUES(total_count);"
                )
        if stmts:
            await self.execute_sql("\n".join(stmts))


def empty_question_state(meta: QuestionMeta) -> dict[str, Any]:
    return {
        "question_id": meta.id,
        "q_type": meta.q_type,
        "n_raw": 0,
        "n_eff": 0.0,
        "correct_eff": 0.0,
        "rt_sum_ms": 0.0,
        "rt_count": 0,
        "elo_b": 0.0,
        "opt_counts": {k: 0.0 for k in meta.option_keys},
        "wrong_counts": {k: 0.0 for k in meta.option_keys},
        "missed_counts": {k: 0.0 for k in meta.option_keys},
        "rt_buckets": [0] * len(RT_BUCKET_UPPER_MS),
        "theta_c_sum": 0.0,
        "theta_c_n": 0.0,
        "theta_w_sum": 0.0,
        "theta_w_n": 0.0,
        "gem_raw": 0,
        "trash_raw": 0,
        "gem_eff": 0.0,
        "trash_eff": 0.0,
    }


def rt_bucket_index(duration_ms: int) -> int:
    for idx, bound in enumerate(RT_BUCKET_UPPER_MS):
        if duration_ms <= bound:
            return idx
    return len(RT_BUCKET_UPPER_MS) - 1


def estimate_median_rt(buckets: list[int]) -> float:
    total = sum(buckets)
    if total <= 0:
        return 0.0
    half = total / 2.0
    cum = 0
    prev_upper = 0
    for idx, cnt in enumerate(buckets):
        upper = RT_BUCKET_UPPER_MS[idx]
        cum += cnt
        if cum >= half:
            if cnt <= 0:
                return float(upper)
            pos = (half - (cum - cnt)) / cnt
            return prev_upper + pos * (upper - prev_upper)
        prev_upper = upper
    return float(RT_BUCKET_UPPER_MS[-1])


def compute_option_entropy(single_keys: list[str]) -> float:
    n = len(single_keys)
    if n == 0:
        return 0.0
    counts: dict[str, int] = {}
    for k in single_keys:
        counts[k] = counts.get(k, 0) + 1
    entropy = 0.0
    for cnt in counts.values():
        p = cnt / n
        if p > 0:
            entropy -= p * math.log2(p)
    return entropy


def compute_elo_ability_weight(theta: float) -> float:
    """Smooth Gaussian down-weighting for extreme ceiling/floor outliers."""
    dist = max(0.0, abs(theta) - 1.5)
    if dist <= 0.0:
        return 1.0
    return max(0.15, math.exp(-(dist * dist) / (2.0 * 1.2 * 1.2)))


def _detect_session_anomaly(window: list[list[Any]]) -> str | None:
    """Detect straightlining, low-effort, guessing, or rote-memorization session anomalies."""
    win_len = len(window)
    if win_len == 0:
        return None
    single_keys = [row[0] for row in window if row[0]]
    if len(single_keys) >= 6 and len(set(single_keys[-6:])) == 1:
        return "straightlining"
    if len(single_keys) >= 10 and compute_option_entropy(single_keys) < 0.65:
        return "straightlining"

    if win_len >= 6:
        effort_rate = sum(row[3] for row in window) / win_len
        if effort_rate < 0.65:
            return "low_effort_session"

    win_acc = sum(row[1] for row in window) / win_len
    mean_rt_ratio = sum(row[2] for row in window) / win_len

    if win_len >= 8 and win_acc < 0.15:
        return "all_wrong_outlier"
    if win_len >= 10 and win_acc <= 0.28 and mean_rt_ratio < 0.45:
        return "careless_guesser"
    if win_len >= 12 and win_acc >= 0.96 and mean_rt_ratio < 0.55:
        return "rote_memorizer"
    return None


@dataclasses.dataclass
class EvaluationDecision:
    accepted: bool
    reason: str
    is_correct: bool = False
    weight: float = 0.0
    winsorized_rt_ms: int | None = None
    next_theta: float = 0.0
    next_elo_b: float = 0.0
    voter_theta: float = 0.0


@dataclasses.dataclass
class VoteDecision:
    accepted: bool
    reason: str
    next_vote: str = "none"
    next_weight: float = 0.0


def evaluate_event_in_session(
    meta: QuestionMeta,
    selected: list[str],
    duration_ms: int,
    attempt_number: int,
    source: str,
    tab_hidden: bool,
    already_seen: bool,
    q_state: dict[str, Any],
    session_state: dict[str, Any],
) -> EvaluationDecision:
    """Pure deterministic 5-stage psychometric evaluation of one answer event."""
    if source not in ALLOWED_SOURCES or attempt_number != 1:
        return EvaluationDecision(accepted=False, reason="non_first_attempt")

    valid_opts = set(meta.option_keys)
    clean_sel = [str(k) for k in selected if str(k) in valid_opts]
    if not clean_sel or len(clean_sel) != len(selected):
        return EvaluationDecision(accepted=False, reason="invalid_payload")
    if meta.q_type in ("single", "judge") and len(clean_sel) != 1:
        return EvaluationDecision(accepted=False, reason="invalid_payload")
    selected_set = frozenset(clean_sel)

    if already_seen:
        return EvaluationDecision(accepted=False, reason="repeat_exposure")

    # Ground-truth server-side grading
    is_correct = selected_set == meta.answer_keys

    # Stage 2: Normative Response Time Effort (RTE / NT15)
    t_min = float(meta.rt_floor_ms)
    if q_state["n_raw"] >= 30:
        med = estimate_median_rt(q_state["rt_buckets"])
        if med > 0:
            t_min = max(t_min, min(4500.0, 0.15 * med))

    clamped_rt = max(0, duration_ms)
    is_rapid = clamped_rt < t_min
    rt_ratio = min(2.0, clamped_rt / max(1.0, meta.expected_normal_rt_ms))

    # Update rolling session window before checking session-level rules
    # entry: [single_key_or_empty, is_correct_0_1, rt_ratio, non_rapid_0_1]
    single_key = clean_sel[0] if meta.q_type in ("single", "judge") else ""
    window: list[list[Any]] = list(session_state.get("window", []))
    window.append([single_key, 1 if is_correct else 0, round(rt_ratio, 3), 0 if is_rapid else 1])
    if len(window) > 20:
        window = window[-20:]
    session_state["window"] = window

    if is_rapid:
        return EvaluationDecision(
            accepted=False,
            reason="rapid_memorize" if is_correct else "rapid_guess",
            is_correct=is_correct,
        )

    # Stage 3: Session Behavioral Anomalies
    anomaly = _detect_session_anomaly(window)
    if anomaly is not None:
        return EvaluationDecision(accepted=False, reason=anomaly, is_correct=is_correct)

    # Online Elo-IRT ability weighting & update
    theta = float(session_state.get("theta", 0.0))
    elo_b = float(q_state.get("elo_b", 0.0))
    weight = compute_elo_ability_weight(theta)
    prob = 1.0 / (1.0 + math.exp(-(theta - elo_b)))
    outcome = 1.0 if is_correct else 0.0
    next_theta = max(-3.5, min(3.5, theta + 0.25 * (outcome - prob)))
    next_elo_b = max(-3.5, min(3.5, elo_b + 0.12 * (prob - outcome) * weight))
    session_state["theta"] = round(next_theta, 4)

    winsorized_rt: int | None = None
    if not tab_hidden and t_min <= clamped_rt <= 180000:
        winsorized_rt = clamped_rt

    return EvaluationDecision(
        accepted=True,
        reason="accepted",
        is_correct=is_correct,
        weight=weight,
        winsorized_rt_ms=winsorized_rt,
        next_theta=next_theta,
        next_elo_b=next_elo_b,
        voter_theta=theta,
    )


def apply_accepted_to_question(
    meta: QuestionMeta,
    selected: list[str],
    decision: EvaluationDecision,
    q_state: dict[str, Any],
) -> None:
    w = decision.weight
    vt = float(decision.voter_theta)
    q_state["n_raw"] = int(q_state["n_raw"]) + 1
    q_state["n_eff"] = float(q_state["n_eff"]) + w
    if decision.is_correct:
        q_state["correct_eff"] = float(q_state["correct_eff"]) + w
        q_state["theta_c_sum"] = float(q_state.get("theta_c_sum", 0.0)) + vt * w
        q_state["theta_c_n"] = float(q_state.get("theta_c_n", 0.0)) + w
    else:
        q_state["theta_w_sum"] = float(q_state.get("theta_w_sum", 0.0)) + vt * w
        q_state["theta_w_n"] = float(q_state.get("theta_w_n", 0.0)) + w
    q_state["elo_b"] = round(decision.next_elo_b, 4)

    if decision.winsorized_rt_ms is not None:
        q_state["rt_sum_ms"] = float(q_state["rt_sum_ms"]) + decision.winsorized_rt_ms
        q_state["rt_count"] = int(q_state["rt_count"]) + 1
        buckets = list(q_state["rt_buckets"])
        buckets[rt_bucket_index(decision.winsorized_rt_ms)] += 1
        q_state["rt_buckets"] = buckets

    opt_counts = dict(q_state["opt_counts"])
    wrong_counts = dict(q_state["wrong_counts"])
    missed_counts = dict(q_state["missed_counts"])
    selected_set = frozenset(selected)

    for k in selected_set:
        opt_counts[k] = float(opt_counts.get(k, 0.0)) + w
        if k not in meta.answer_keys:
            wrong_counts[k] = float(wrong_counts.get(k, 0.0)) + w

    if meta.q_type == "multiple":
        for k in meta.answer_keys:
            if k not in selected_set:
                missed_counts[k] = float(missed_counts.get(k, 0.0)) + w

    q_state["opt_counts"] = opt_counts
    q_state["wrong_counts"] = wrong_counts
    q_state["missed_counts"] = missed_counts


def evaluate_vote_in_session(
    meta: QuestionMeta,
    vote: str,
    already_seen: bool,
    answered_correct: bool | None,
    duration_ms: int | None,
    prev_vote: str,
    session_state: dict[str, Any],
) -> VoteDecision:
    """5-layer anti-gaming cleaning & debiasing for a question quality vote."""
    if vote not in ALLOWED_VOTES:
        return VoteDecision(accepted=False, reason="vote_invalid_payload")

    clean_prev = prev_vote if prev_vote in ALLOWED_VOTES else "none"
    if vote == clean_prev:
        return VoteDecision(accepted=False, reason="vote_no_change")

    if vote == "none":
        return VoteDecision(accepted=True, reason="accepted", next_vote="none", next_weight=0.0)

    # Layer 1: Answer-gated proof (must have answered in telemetry or supply plausible duration)
    if not already_seen and (duration_ms is None or duration_ms < meta.rt_floor_ms):
        return VoteDecision(accepted=False, reason="vote_unseen")

    # Layer 2: Session credibility (block straightliners, rapid guessers, rote clickers)
    window: list[list[Any]] = list(session_state.get("window", []))
    if _detect_session_anomaly(window) is not None:
        return VoteDecision(accepted=False, reason="vote_low_trust")

    # Layer 3: Online IRT ability trust & exposure verification
    theta = float(session_state.get("theta", 0.0))
    sigmoid_theta = 1.0 / (1.0 + math.exp(-theta))
    w = 0.70 + 0.30 * sigmoid_theta
    if theta >= 0.6 and len(window) >= 5:
        w += 0.10
    if not already_seen:
        w *= 0.65

    # Layer 4: Outcome-conditioned rage-trashing debiasing
    if vote == "trash":
        if answered_correct is True:
            w *= 1.15
        elif answered_correct is False:
            if theta >= 0.5 and (duration_ms or 0) >= meta.expected_normal_rt_ms:
                w *= 0.75
            else:
                w *= 0.35
    elif vote == "gem":
        if answered_correct is False:
            w *= 1.15
        elif answered_correct is True:
            w *= 0.95

    # Layer 5: Polarity-spammer entropy attenuation
    vote_char = "g" if vote == "gem" else "t"
    vote_hist: list[str] = list(session_state.get("vote_hist", []))
    if len(vote_hist) >= 6:
        same_ratio = sum(1 for c in vote_hist if c == vote_char) / len(vote_hist)
        if len(vote_hist) >= 12 and same_ratio >= 0.92:
            return VoteDecision(accepted=False, reason="vote_low_trust")
        if same_ratio >= 0.85:
            w *= max(0.10, 1.0 - (same_ratio - 0.75) * 3.5)

    vote_hist.append(vote_char)
    if len(vote_hist) > 20:
        vote_hist = vote_hist[-20:]
    session_state["vote_hist"] = vote_hist

    w = round(max(0.10, min(1.25, w)), 4)
    return VoteDecision(accepted=True, reason="accepted", next_vote=vote, next_weight=w)


def apply_vote_to_question(
    q_state: dict[str, Any],
    prev_vote: str,
    prev_weight: float,
    next_vote: str,
    next_weight: float,
) -> None:
    """Apply exact O(1) idempotent vote delta onto a question state."""
    pw = max(0.0, float(prev_weight))
    if prev_vote == "gem":
        q_state["gem_raw"] = max(0, int(q_state.get("gem_raw", 0)) - 1)
        q_state["gem_eff"] = max(0.0, round(float(q_state.get("gem_eff", 0.0)) - pw, 4))
    elif prev_vote == "trash":
        q_state["trash_raw"] = max(0, int(q_state.get("trash_raw", 0)) - 1)
        q_state["trash_eff"] = max(0.0, round(float(q_state.get("trash_eff", 0.0)) - pw, 4))

    nw = max(0.0, float(next_weight))
    if next_vote == "gem":
        q_state["gem_raw"] = int(q_state.get("gem_raw", 0)) + 1
        q_state["gem_eff"] = round(float(q_state.get("gem_eff", 0.0)) + nw, 4)
    elif next_vote == "trash":
        q_state["trash_raw"] = int(q_state.get("trash_raw", 0)) + 1
        q_state["trash_eff"] = round(float(q_state.get("trash_eff", 0.0)) + nw, 4)


def compute_question_value(
    q_state: dict[str, Any],
    smoothed_acc: float,
    top_trap: dict[str, Any] | None,
) -> tuple[int, str, str | None]:
    """Compute exposure-normalized composite question value score (0-100), tier, and primary reason."""
    n_eff = max(1.0, float(q_state.get("n_eff", 0.0)))
    c_n = float(q_state.get("theta_c_n", 0.0))
    w_n = float(q_state.get("theta_w_n", 0.0))
    if c_n > 0.0 and w_n > 0.0:
        d_raw = (float(q_state.get("theta_c_sum", 0.0)) / c_n) - (
            float(q_state.get("theta_w_sum", 0.0)) / w_n
        )
        n_disc = min(c_n, w_n) * 2.0
        d_shrunk = (d_raw * n_disc + 0.30 * 6.0) / (n_disc + 6.0)
        disc_delta = max(-26.0, min(18.0, (d_shrunk - 0.30) * 28.0))
    else:
        disc_delta = 0.0

    p = max(0.0, min(1.0, smoothed_acc))
    if 0.35 <= p <= 0.76:
        diff_score = 72.0
    elif p > 0.76:
        diff_score = max(26.0, 72.0 - ((p - 0.76) / 0.22) * 46.0)
    else:
        diff_score = 42.0 if disc_delta < -6.0 else 66.0

    trap_bonus = 5.0 if (top_trap is not None and top_trap["pct"] >= 18 and disc_delta >= -4.0) else 0.0

    gem_eff = float(q_state.get("gem_eff", 0.0))
    trash_eff = float(q_state.get("trash_eff", 0.0))

    # Silent-majority denominator prevents vocal-minority negativity bias when users rarely click 'gem'
    net_trash = max(0.0, trash_eff - gem_eff * 1.2)
    trash_rate = net_trash / (n_eff + 8.0)
    trash_penalty = min(42.0, trash_rate * 150.0)

    # Zero manual gem votes can still earn 'gem' via IRT discrimination; explicit gems give asymmetric boost
    gem_boost = min(26.0, (gem_eff / (n_eff + 6.0)) * 85.0 + min(10.0, gem_eff * 2.2))

    score = diff_score + disc_delta + trap_bonus + gem_boost - trash_penalty

    # Consensus trash cap requires >=22% of exposed learners AND protects high-discrimination items
    if net_trash >= 3.5 and trash_rate >= 0.22 and disc_delta < 6.0:
        score = min(score, 36.0)
    if gem_eff >= 3.0 and gem_eff > trash_eff * 1.5 and disc_delta >= -6.0:
        score = max(score, 78.0)

    value_score = max(0, min(100, round(score)))
    if value_score >= 76:
        value_tier = "gem"
        value_reason: str | None = (
            "consensus_gem" if (gem_eff >= 2.5 and gem_eff > trash_eff * 1.5) else "high_disc"
        )
    elif value_score <= 38:
        value_tier = "low"
        if net_trash >= 2.5 and trash_rate >= 0.16:
            value_reason = "consensus_trash"
        elif disc_delta <= -8.0:
            value_reason = "negative_disc"
        else:
            value_reason = "trivial"
    else:
        value_tier = "normal"
        value_reason = None

    return value_score, value_tier, value_reason


def build_public_question_stat(
    meta: QuestionMeta,
    q_state: dict[str, Any],
    min_samples: int,
    value_min_answers: int = 10,
    value_min_votes: int = 5,
) -> dict[str, Any] | None:
    n_raw = int(q_state.get("n_raw", 0))
    n_eff = float(q_state.get("n_eff", 0.0))
    if n_raw < min_samples or n_eff <= 0:
        return None

    prior_p, prior_m = BETA_PRIORS.get(meta.q_type, (0.70, 4.0))
    correct_eff = float(q_state.get("correct_eff", 0.0))
    smoothed = (correct_eff + prior_m * prior_p) / (n_eff + prior_m)
    accuracy = max(0, min(100, round(smoothed * 100)))

    rt_count = int(q_state.get("rt_count", 0))
    avg_sec = round((float(q_state.get("rt_sum_ms", 0.0)) / rt_count) / 1000.0, 1) if rt_count > 0 else 0.0

    opt_counts = q_state.get("opt_counts", {})
    wrong_counts = q_state.get("wrong_counts", {})
    missed_counts = q_state.get("missed_counts", {})

    option_dist: dict[str, int] = {}
    for k in meta.option_keys:
        option_dist[k] = max(0, min(100, round((float(opt_counts.get(k, 0.0)) / n_eff) * 100)))

    top_trap: dict[str, Any] | None = None
    best_score = 0.0
    if meta.q_type == "multiple":
        for k in meta.option_keys:
            if k in meta.answer_keys:
                pct = (float(missed_counts.get(k, 0.0)) / n_eff) * 100.0
                if pct >= 10.0 and pct > best_score:
                    best_score = pct
                    top_trap = {"key": k, "kind": "missed", "pct": min(100, round(pct))}
            else:
                pct = (float(wrong_counts.get(k, 0.0)) / n_eff) * 100.0
                if pct >= 10.0 and pct > best_score:
                    best_score = pct
                    top_trap = {"key": k, "kind": "wrong", "pct": min(100, round(pct))}
    else:
        for k in meta.option_keys:
            if k not in meta.answer_keys:
                pct = (float(wrong_counts.get(k, 0.0)) / n_eff) * 100.0
                if pct >= 10.0 and pct > best_score:
                    best_score = pct
                    top_trap = {"key": k, "kind": "wrong", "pct": min(100, round(pct))}

    result: dict[str, Any] = {
        "n": max(1, round(n_eff)),
        "accuracy": accuracy,
        "avgSec": avg_sec,
        "optionDist": option_dist,
    }
    if top_trap is not None:
        result["topTrap"] = top_trap

    gem_raw = int(q_state.get("gem_raw", 0))
    trash_raw = int(q_state.get("trash_raw", 0))
    vote_raw = gem_raw + trash_raw
    if vote_raw >= 3:
        result["gemCount"] = gem_raw
        result["trashCount"] = trash_raw

    value_ready = (n_raw >= value_min_answers) or (vote_raw >= value_min_votes and n_raw >= min_samples)
    if value_ready:
        v_score, v_tier, v_reason = compute_question_value(q_state, smoothed, top_trap)
        result["valueScore"] = v_score
        result["valueTier"] = v_tier
        if v_reason is not None:
            result["valueReason"] = v_reason

    return result


class TelemetryService:
    """Async high-concurrency telemetry coordinator for serve.py."""

    def __init__(
        self,
        cfg: TelemetryConfig,
        catalog: dict[str, QuestionMeta],
        schema_path: Path | None = None,
    ) -> None:
        self.cfg = cfg
        self.catalog = catalog
        self.queue: deque[tuple[str, dict[str, Any]]] = deque(maxlen=cfg.max_queue_size)
        self.vote_queue: deque[tuple[str, dict[str, Any]]] = deque(maxlen=cfg.max_vote_queue_size)
        self.dropped_overflow = 0
        self.redis: AsyncRedisPool | None = (
            AsyncRedisPool(cfg.redis_host, cfg.redis_port, cfg.redis_password, cfg.redis_db)
            if cfg.redis_host
            else None
        )
        default_schema = Path(__file__).resolve().parent / "telemetry_schema.sql"
        self.mysql = MySQLPersistence(cfg, schema_path or default_schema) if cfg.mysql_host else None

        # In-memory fallback/mirror state (authoritative in memory-only mode; cache in Redis mode)
        self.mem_questions: dict[str, dict[str, Any]] = {}
        self.mem_seen: dict[str, set[str]] = {}
        self.mem_answer_outcomes: dict[str, dict[str, bool]] = {}
        self.mem_votes: dict[str, dict[str, tuple[str, float]]] = {}
        self.mem_sessions: dict[str, dict[str, Any]] = {}
        self.mem_rejections: dict[str, int] = {}
        self.mem_rate_hits: dict[str, deque[float]] = {}
        self.mem_vote_rate_hits: dict[str, deque[float]] = {}

        self._dirty_qids: set[str] = set()
        self._pending_rej_deltas: dict[str, int] = {}
        self._tasks: list[asyncio.Task[Any]] = []
        self._stop_event = asyncio.Event()

        # Pre-gzipped cached stats AssetEntry-compatible payload
        self.stats_raw: bytes = b""
        self.stats_gz: bytes | None = None
        self.stats_etag: str = '"init"'
        self.stats_headers_ka: bytes = b""
        self.stats_headers_close: bytes = b""
        self.stats_gz_headers_ka: bytes | None = None
        self.stats_gz_headers_close: bytes | None = None
        self.stats_304_ka: bytes = b""
        self.stats_304_close: bytes = b""
        self.published_count = 0
        self._rebuild_snapshot_bytes({})

    def _hash_token(self, raw: str) -> str:
        return hashlib.sha256(f"{self.cfg.salt}:{raw}".encode("utf-8")).hexdigest()[:24]

    def is_origin_allowed(self, origin: str, host_header: str) -> bool:
        if not origin:
            return True
        clean = origin.strip().rstrip("/")
        if clean in self.cfg.allowed_origins:
            return True
        if host_header:
            host_only = host_header.strip()
            if clean in (f"https://{host_only}", f"http://{host_only}"):
                return True
        return clean.startswith("http://127.0.0.1") or clean.startswith("http://localhost")

    def cors_headers(self, origin: str, host_header: str) -> str:
        if origin and self.is_origin_allowed(origin, host_header):
            return (
                f"Access-Control-Allow-Origin: {origin}\r\n"
                "Access-Control-Allow-Methods: GET, POST, OPTIONS\r\n"
                "Access-Control-Allow-Headers: Content-Type, Authorization\r\n"
                "Access-Control-Max-Age: 86400\r\n"
                "Vary: Origin\r\n"
            )
        return ""

    def _rebuild_snapshot_bytes(self, questions_stats: dict[str, dict[str, Any]]) -> None:
        ready_count = 0
        gem_count = 0
        low_count = 0
        for stat in questions_stats.values():
            tier = stat.get("valueTier")
            if tier is not None:
                ready_count += 1
                if tier == "gem":
                    gem_count += 1
                elif tier == "low":
                    low_count += 1

        payload = {
            "generatedAt": int(time.time()),
            "minSamples": self.cfg.min_samples,
            "valueModel": {
                "minAnswers": self.cfg.value_min_answers,
                "minVotes": self.cfg.value_min_votes,
                "readyQuestions": ready_count,
                "gemQuestions": gem_count,
                "lowValueQuestions": low_count,
            },
            "questions": questions_stats,
        }
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        gz: bytes | None = None
        if len(raw) >= 128:
            comp = gzip.compress(raw, compresslevel=6)
            if len(comp) < len(raw):
                gz = comp
        etag = f'"{hashlib.sha256(raw).hexdigest()[:16]}"'
        last_mod = email.utils.formatdate(time.time(), usegmt=True)

        def make_head(length: int, is_gz: bool, conn: str) -> bytes:
            enc = "Content-Encoding: gzip\r\n" if is_gz else ""
            return (
                "HTTP/1.1 200 OK\r\n"
                "Content-Type: application/json; charset=utf-8\r\n"
                f"Content-Length: {length}\r\n"
                f"Last-Modified: {last_mod}\r\n"
                f"ETag: {etag}\r\n"
                "Cache-Control: public, max-age=15, must-revalidate\r\n"
                f"{enc}"
                "Vary: Accept-Encoding\r\n"
                "X-Content-Type-Options: nosniff\r\n"
                f"Connection: {conn}\r\n"
                "\r\n"
            ).encode("ascii")

        def make_304(conn: str) -> bytes:
            return (
                "HTTP/1.1 304 Not Modified\r\n"
                f"ETag: {etag}\r\n"
                "Cache-Control: public, max-age=15, must-revalidate\r\n"
                "Vary: Accept-Encoding\r\n"
                "X-Content-Type-Options: nosniff\r\n"
                f"Connection: {conn}\r\n"
                "\r\n"
            ).encode("ascii")

        self.stats_raw = raw
        self.stats_gz = gz
        self.stats_etag = etag
        self.stats_headers_ka = make_head(len(raw), False, "keep-alive")
        self.stats_headers_close = make_head(len(raw), False, "close")
        self.stats_gz_headers_ka = make_head(len(gz), True, "keep-alive") if gz is not None else None
        self.stats_gz_headers_close = make_head(len(gz), True, "close") if gz is not None else None
        self.stats_304_ka = make_304("keep-alive")
        self.stats_304_close = make_304("close")
        self.published_count = len(questions_stats)

    async def start(self) -> None:
        if not self.cfg.enabled:
            return
        if self.mysql is not None:
            try:
                await self.mysql.ensure_schema()
                rows = await self.mysql.load_all_questions()
                for qid, st in rows.items():
                    self.mem_questions[qid] = st
                if self.redis is not None and rows:
                    cmds: list[tuple[Any, ...]] = []
                    for qid, st in rows.items():
                        cmds.append(("HSETNX", "xg:q:all", qid, json.dumps(st, separators=(",", ":"))))
                    for i in range(0, len(cmds), 200):
                        await self.redis.pipeline(cmds[i : i + 200])
            except Exception as exc:
                sys.stderr.write(f"[telemetry] MySQL init warning: {exc}\n")
                sys.stderr.flush()

        await self.force_rebuild_snapshot()
        self._stop_event.clear()
        self._tasks = [
            asyncio.create_task(self._ingest_loop()),
            asyncio.create_task(self._snapshot_loop()),
            asyncio.create_task(self._mysql_loop()),
        ]

    async def stop(self) -> None:
        self._stop_event.set()
        for t in self._tasks:
            t.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks = []
        await self.flush_ingest_once()
        await self.flush_mysql_once()
        if self.redis is not None:
            await self.redis.close()

    def enqueue_batch(self, client_id: str, events: list[dict[str, Any]], client_ip: str) -> int:
        ip_hash = self._hash_token(client_ip or "unknown")
        client_hash = self._hash_token(client_id)
        accepted = 0
        for ev in events[:25]:
            item = {
                "ipHash": ip_hash,
                "clientHash": client_hash,
                "questionId": ev.get("questionId"),
                "selected": ev.get("selected"),
                "durationMs": ev.get("durationMs"),
                "attemptNumber": ev.get("attemptNumber", 1),
                "source": ev.get("source", ""),
                "tabHidden": bool(ev.get("tabHidden", False)),
            }
            if len(self.queue) >= self.cfg.max_queue_size:
                self.dropped_overflow += 1
                break
            self.queue.append((ip_hash, item))
            accepted += 1
        return accepted

    def enqueue_vote_batch(self, client_id: str, votes: list[dict[str, Any]], client_ip: str) -> int:
        ip_hash = self._hash_token(client_ip or "unknown")
        client_hash = self._hash_token(client_id)
        accepted = 0
        for v in votes[:25]:
            item = {
                "ipHash": ip_hash,
                "clientHash": client_hash,
                "questionId": v.get("questionId"),
                "vote": v.get("vote"),
                "durationMs": v.get("durationMs"),
            }
            if len(self.vote_queue) >= self.cfg.max_vote_queue_size:
                self.dropped_overflow += 1
                break
            self.vote_queue.append((ip_hash, item))
            accepted += 1
        return accepted

    def _record_rejection(self, reason: str, mem_rej: dict[str, int] | None = None) -> None:
        self.mem_rejections[reason] = self.mem_rejections.get(reason, 0) + 1
        self._pending_rej_deltas[reason] = self._pending_rej_deltas.get(reason, 0) + 1
        if mem_rej is not None:
            mem_rej[reason] = mem_rej.get(reason, 0) + 1

    async def _ingest_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.sleep(0.2)
                await self.flush_ingest_once()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                sys.stderr.write(f"[telemetry] ingest error: {exc}\n")
                sys.stderr.flush()

    async def _snapshot_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.sleep(15.0)
                await self.force_rebuild_snapshot()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                sys.stderr.write(f"[telemetry] snapshot error: {exc}\n")
                sys.stderr.flush()

    async def _mysql_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.sleep(3.0)
                await self.flush_mysql_once()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                sys.stderr.write(f"[telemetry] mysql flush error: {exc}\n")
                sys.stderr.flush()

    async def flush_ingest_once(self) -> None:
        if self.queue:
            batch: list[dict[str, Any]] = []
            while self.queue and len(batch) < 500:
                _, item = self.queue.popleft()
                batch.append(item)
            if batch:
                if self.redis is not None:
                    try:
                        await self._process_batch_redis(batch)
                    except Exception as exc:
                        sys.stderr.write(f"[telemetry] Redis fallback to memory ({exc})\n")
                        sys.stderr.flush()
                        self._process_batch_memory(batch)
                else:
                    self._process_batch_memory(batch)

        if self.vote_queue:
            vote_batch: list[dict[str, Any]] = []
            while self.vote_queue and len(vote_batch) < 500:
                _, item = self.vote_queue.popleft()
                vote_batch.append(item)
            if vote_batch:
                if self.redis is not None:
                    try:
                        await self._process_votes_redis(vote_batch)
                    except Exception as exc:
                        sys.stderr.write(f"[telemetry] Redis votes fallback to memory ({exc})\n")
                        sys.stderr.flush()
                        self._process_votes_memory(vote_batch)
                else:
                    self._process_votes_memory(vote_batch)

    def _process_batch_memory(self, batch: list[dict[str, Any]]) -> None:
        now = time.time()
        cutoff = now - 60.0
        for ev in batch:
            ip_hash = ev["ipHash"]
            dq = self.mem_rate_hits.setdefault(ip_hash, deque())
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= self.cfg.rate_limit_per_min:
                self._record_rejection("rate_limited")
                continue
            dq.append(now)

            qid = str(ev.get("questionId") or "")
            meta = self.catalog.get(qid)
            if meta is None:
                self._record_rejection("invalid_question")
                continue
            selected = ev.get("selected")
            duration_ms = ev.get("durationMs")
            attempt_number = ev.get("attemptNumber")
            if (
                not isinstance(selected, list)
                or not isinstance(duration_ms, (int, float))
                or isinstance(duration_ms, bool)
                or not isinstance(attempt_number, int)
                or isinstance(attempt_number, bool)
            ):
                self._record_rejection("invalid_payload")
                continue

            ch = ev["clientHash"]
            seen_set = self.mem_seen.setdefault(ch, set())
            already_seen = qid in seen_set
            q_state = self.mem_questions.setdefault(qid, empty_question_state(meta))
            sess_state = self.mem_sessions.setdefault(ch, {"theta": 0.0, "window": []})

            decision = evaluate_event_in_session(
                meta=meta,
                selected=selected,
                duration_ms=int(duration_ms),
                attempt_number=attempt_number,
                source=str(ev.get("source") or ""),
                tab_hidden=bool(ev.get("tabHidden", False)),
                already_seen=already_seen,
                q_state=q_state,
                session_state=sess_state,
            )

            if decision.reason in ("non_first_attempt", "invalid_payload", "repeat_exposure"):
                self._record_rejection(decision.reason)
                continue

            seen_set.add(qid)
            self.mem_answer_outcomes.setdefault(ch, {})[qid] = bool(decision.is_correct)
            if not decision.accepted:
                self._record_rejection(decision.reason)
                continue

            apply_accepted_to_question(meta, selected, decision, q_state)
            self._dirty_qids.add(qid)

    def _process_votes_memory(self, batch: list[dict[str, Any]]) -> None:
        now = time.time()
        cutoff = now - 60.0
        for ev in batch:
            ip_hash = ev["ipHash"]
            dq = self.mem_vote_rate_hits.setdefault(ip_hash, deque())
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= self.cfg.vote_rate_limit_per_min:
                self._record_rejection("vote_rate_limited")
                continue
            dq.append(now)

            qid = str(ev.get("questionId") or "")
            meta = self.catalog.get(qid)
            if meta is None:
                self._record_rejection("vote_invalid_payload")
                continue

            raw_dur = ev.get("durationMs")
            duration_ms = (
                int(raw_dur)
                if isinstance(raw_dur, (int, float)) and not isinstance(raw_dur, bool)
                else None
            )
            ch = ev["clientHash"]
            already_seen = qid in self.mem_seen.get(ch, ())
            answered_correct = self.mem_answer_outcomes.get(ch, {}).get(qid)
            vmap = self.mem_votes.setdefault(ch, {})
            prev_vote, prev_weight = vmap.get(qid, ("none", 0.0))
            sess_state = self.mem_sessions.setdefault(ch, {"theta": 0.0, "window": []})

            decision = evaluate_vote_in_session(
                meta=meta,
                vote=str(ev.get("vote") or ""),
                already_seen=already_seen,
                answered_correct=answered_correct,
                duration_ms=duration_ms,
                prev_vote=prev_vote,
                session_state=sess_state,
            )
            if not decision.accepted:
                self._record_rejection(decision.reason)
                continue

            q_state = self.mem_questions.setdefault(qid, empty_question_state(meta))
            apply_vote_to_question(q_state, prev_vote, prev_weight, decision.next_vote, decision.next_weight)
            if decision.next_vote == "none":
                vmap.pop(qid, None)
            else:
                vmap[qid] = (decision.next_vote, decision.next_weight)
            self._dirty_qids.add(qid)

    async def _process_batch_redis(self, batch: list[dict[str, Any]]) -> None:
        assert self.redis is not None
        now = time.time()
        minute_bucket = int(now // 60)

        unique_ips = list({ev["ipHash"] for ev in batch})
        rate_cmds: list[tuple[Any, ...]] = []
        for iph in unique_ips:
            rk = f"xg:rl:{iph}:{minute_bucket}"
            rate_cmds.append(("GET", rk))
        rate_vals = await self.redis.pipeline(rate_cmds)
        ip_counts = {iph: int(val or 0) for iph, val in zip(unique_ips, rate_vals)}

        # Filter basic syntax + rate limit before Redis read pipeline
        staged: list[tuple[dict[str, Any], QuestionMeta]] = []
        rate_inc: dict[str, int] = {}
        rej_deltas: dict[str, int] = {}
        for ev in batch:
            iph = ev["ipHash"]
            if ip_counts.get(iph, 0) + rate_inc.get(iph, 0) >= self.cfg.rate_limit_per_min:
                rej_deltas["rate_limited"] = rej_deltas.get("rate_limited", 0) + 1
                self._record_rejection("rate_limited")
                continue
            rate_inc[iph] = rate_inc.get(iph, 0) + 1

            qid = str(ev.get("questionId") or "")
            meta = self.catalog.get(qid)
            if meta is None:
                rej_deltas["invalid_question"] = rej_deltas.get("invalid_question", 0) + 1
                self._record_rejection("invalid_question")
                continue
            selected = ev.get("selected")
            duration_ms = ev.get("durationMs")
            attempt_number = ev.get("attemptNumber")
            if (
                not isinstance(selected, list)
                or not isinstance(duration_ms, (int, float))
                or isinstance(duration_ms, bool)
                or not isinstance(attempt_number, int)
                or isinstance(attempt_number, bool)
            ):
                rej_deltas["invalid_payload"] = rej_deltas.get("invalid_payload", 0) + 1
                self._record_rejection("invalid_payload")
                continue
            staged.append((ev, meta))

        if not staged:
            if rej_deltas:
                cmds = [("HINCRBY", "xg:rej:totals", r, c) for r, c in rej_deltas.items()]
                await self.redis.pipeline(cmds)
            return

        unique_clients = list({ev["clientHash"] for ev, _ in staged})
        unique_qids = list({meta.id for _, meta in staged})

        read_cmds: list[tuple[Any, ...]] = []
        for ch in unique_clients:
            read_cmds.append(("GET", f"xg:sess:{ch}"))
        for qid in unique_qids:
            read_cmds.append(("HGET", "xg:q:all", qid))
        for ev, meta in staged:
            read_cmds.append(("SISMEMBER", f"xg:seen:{ev['clientHash']}", meta.id))

        read_res = await self.redis.pipeline(read_cmds)
        idx = 0
        sessions: dict[str, dict[str, Any]] = {}
        for ch in unique_clients:
            raw_s = read_res[idx]
            idx += 1
            sessions[ch] = json.loads(raw_s) if raw_s else {"theta": 0.0, "window": []}

        q_states: dict[str, dict[str, Any]] = {}
        for qid in unique_qids:
            raw_q = read_res[idx]
            idx += 1
            if raw_q:
                q_states[qid] = json.loads(raw_q)
            elif qid in self.mem_questions:
                q_states[qid] = self.mem_questions[qid]
            else:
                q_states[qid] = empty_question_state(self.catalog[qid])

        seen_flags = [bool(int(read_res[idx + i] or 0)) for i in range(len(staged))]

        dirty_qids: set[str] = set()
        dirty_clients: set[str] = set()
        new_seen: list[tuple[str, str, bool]] = []

        for (ev, meta), was_seen in zip(staged, seen_flags):
            ch = ev["clientHash"]
            qid = meta.id
            q_state = q_states[qid]
            sess_state = sessions[ch]

            decision = evaluate_event_in_session(
                meta=meta,
                selected=ev["selected"],
                duration_ms=int(ev["durationMs"]),
                attempt_number=ev["attemptNumber"],
                source=str(ev.get("source") or ""),
                tab_hidden=bool(ev.get("tabHidden", False)),
                already_seen=was_seen,
                q_state=q_state,
                session_state=sess_state,
            )

            if decision.reason in ("non_first_attempt", "invalid_payload", "repeat_exposure"):
                rej_deltas[decision.reason] = rej_deltas.get(decision.reason, 0) + 1
                self._record_rejection(decision.reason)
                continue

            new_seen.append((ch, qid, bool(decision.is_correct)))
            dirty_clients.add(ch)

            if not decision.accepted:
                rej_deltas[decision.reason] = rej_deltas.get(decision.reason, 0) + 1
                self._record_rejection(decision.reason)
                continue

            apply_accepted_to_question(meta, ev["selected"], decision, q_state)
            self.mem_questions[qid] = q_state
            dirty_qids.add(qid)
            self._dirty_qids.add(qid)

        write_cmds: list[tuple[Any, ...]] = []
        for iph, inc in rate_inc.items():
            rk = f"xg:rl:{iph}:{minute_bucket}"
            write_cmds.append(("INCRBY", rk, inc))
            write_cmds.append(("EXPIRE", rk, 120))
        for ch, qid, is_corr in new_seen:
            sk = f"xg:seen:{ch}"
            write_cmds.append(("SADD", sk, qid))
            write_cmds.append(("EXPIRE", sk, 90 * 86400))
            res_k = f"xg:res:{ch}"
            write_cmds.append(("HSET", res_k, qid, "1" if is_corr else "0"))
            write_cmds.append(("EXPIRE", res_k, 90 * 86400))
        for ch in dirty_clients:
            write_cmds.append(("SET", f"xg:sess:{ch}", json.dumps(sessions[ch], separators=(",", ":")), "EX", 7200))
        for qid in dirty_qids:
            q_json = json.dumps(q_states[qid], separators=(",", ":"))
            write_cmds.append(("HSET", "xg:q:all", qid, q_json))
            write_cmds.append(("SADD", "xg:dirty:q", qid))
        for r, cnt in rej_deltas.items():
            if cnt > 0:
                write_cmds.append(("HINCRBY", "xg:rej:totals", r, cnt))
                write_cmds.append(("HINCRBY", "xg:dirty:rej", r, cnt))
        if write_cmds:
            await self.redis.pipeline(write_cmds)

    async def _process_votes_redis(self, batch: list[dict[str, Any]]) -> None:
        assert self.redis is not None
        now = time.time()
        minute_bucket = int(now // 60)

        unique_ips = list({ev["ipHash"] for ev in batch})
        rate_vals = await self.redis.pipeline(
            [("GET", f"xg:vrl:{iph}:{minute_bucket}") for iph in unique_ips]
        )
        ip_counts = {iph: int(val or 0) for iph, val in zip(unique_ips, rate_vals)}

        staged: list[tuple[dict[str, Any], QuestionMeta]] = []
        rate_inc: dict[str, int] = {}
        rej_deltas: dict[str, int] = {}
        for ev in batch:
            iph = ev["ipHash"]
            if ip_counts.get(iph, 0) + rate_inc.get(iph, 0) >= self.cfg.vote_rate_limit_per_min:
                rej_deltas["vote_rate_limited"] = rej_deltas.get("vote_rate_limited", 0) + 1
                self._record_rejection("vote_rate_limited")
                continue
            rate_inc[iph] = rate_inc.get(iph, 0) + 1

            qid = str(ev.get("questionId") or "")
            meta = self.catalog.get(qid)
            if meta is None or str(ev.get("vote") or "") not in ALLOWED_VOTES:
                rej_deltas["vote_invalid_payload"] = rej_deltas.get("vote_invalid_payload", 0) + 1
                self._record_rejection("vote_invalid_payload")
                continue
            staged.append((ev, meta))

        if not staged:
            if rej_deltas:
                await self.redis.pipeline(
                    [("HINCRBY", "xg:rej:totals", r, c) for r, c in rej_deltas.items()]
                )
            return

        unique_clients = list({ev["clientHash"] for ev, _ in staged})
        unique_qids = list({meta.id for _, meta in staged})

        read_cmds: list[tuple[Any, ...]] = []
        for ch in unique_clients:
            read_cmds.append(("GET", f"xg:sess:{ch}"))
        for qid in unique_qids:
            read_cmds.append(("HGET", "xg:q:all", qid))
        for ev, meta in staged:
            read_cmds.append(("SISMEMBER", f"xg:seen:{ev['clientHash']}", meta.id))
            read_cmds.append(("HGET", f"xg:res:{ev['clientHash']}", meta.id))
            read_cmds.append(("HGET", f"xg:vmap:{ev['clientHash']}", meta.id))

        read_res = await self.redis.pipeline(read_cmds)
        idx = 0
        sessions: dict[str, dict[str, Any]] = {}
        for ch in unique_clients:
            raw_s = read_res[idx]
            idx += 1
            sessions[ch] = json.loads(raw_s) if raw_s else {"theta": 0.0, "window": []}

        q_states: dict[str, dict[str, Any]] = {}
        for qid in unique_qids:
            raw_q = read_res[idx]
            idx += 1
            if raw_q:
                q_states[qid] = json.loads(raw_q)
            elif qid in self.mem_questions:
                q_states[qid] = self.mem_questions[qid]
            else:
                q_states[qid] = empty_question_state(self.catalog[qid])

        dirty_qids: set[str] = set()
        dirty_clients: set[str] = set()
        vote_updates: list[tuple[str, str, str, float]] = []

        for ev, meta in staged:
            was_seen = bool(int(read_res[idx] or 0))
            raw_res = read_res[idx + 1]
            raw_prev_v = read_res[idx + 2]
            idx += 3

            answered_correct: bool | None = (
                True if raw_res == "1" else (False if raw_res == "0" else None)
            )
            prev_vote = "none"
            prev_weight = 0.0
            if raw_prev_v:
                try:
                    parsed_pv = json.loads(raw_prev_v)
                    prev_vote = str(parsed_pv.get("v") or "none")
                    prev_weight = float(parsed_pv.get("w") or 0.0)
                except Exception:
                    prev_vote = "none"
                    prev_weight = 0.0

            raw_dur = ev.get("durationMs")
            duration_ms = (
                int(raw_dur)
                if isinstance(raw_dur, (int, float)) and not isinstance(raw_dur, bool)
                else None
            )
            ch = ev["clientHash"]
            qid = meta.id
            sess_state = sessions[ch]
            q_state = q_states[qid]

            decision = evaluate_vote_in_session(
                meta=meta,
                vote=str(ev.get("vote") or ""),
                already_seen=was_seen,
                answered_correct=answered_correct,
                duration_ms=duration_ms,
                prev_vote=prev_vote,
                session_state=sess_state,
            )
            if not decision.accepted:
                rej_deltas[decision.reason] = rej_deltas.get(decision.reason, 0) + 1
                self._record_rejection(decision.reason)
                continue

            apply_vote_to_question(q_state, prev_vote, prev_weight, decision.next_vote, decision.next_weight)
            self.mem_questions[qid] = q_state
            dirty_qids.add(qid)
            self._dirty_qids.add(qid)
            dirty_clients.add(ch)
            vote_updates.append((ch, qid, decision.next_vote, decision.next_weight))

        write_cmds: list[tuple[Any, ...]] = []
        for iph, inc in rate_inc.items():
            rk = f"xg:vrl:{iph}:{minute_bucket}"
            write_cmds.append(("INCRBY", rk, inc))
            write_cmds.append(("EXPIRE", rk, 120))
        for ch, qid, next_v, next_w in vote_updates:
            vk = f"xg:vmap:{ch}"
            if next_v == "none":
                write_cmds.append(("HDEL", vk, qid))
            else:
                write_cmds.append(("HSET", vk, qid, json.dumps({"v": next_v, "w": next_w}, separators=(",", ":"))))
            write_cmds.append(("EXPIRE", vk, 90 * 86400))
        for ch in dirty_clients:
            write_cmds.append(("SET", f"xg:sess:{ch}", json.dumps(sessions[ch], separators=(",", ":")), "EX", 7200))
        for qid in dirty_qids:
            q_json = json.dumps(q_states[qid], separators=(",", ":"))
            write_cmds.append(("HSET", "xg:q:all", qid, q_json))
            write_cmds.append(("SADD", "xg:dirty:q", qid))
        for r, cnt in rej_deltas.items():
            if cnt > 0:
                write_cmds.append(("HINCRBY", "xg:rej:totals", r, cnt))
                write_cmds.append(("HINCRBY", "xg:dirty:rej", r, cnt))
        if write_cmds:
            await self.redis.pipeline(write_cmds)

    async def force_rebuild_snapshot(self) -> None:
        source_map: dict[str, dict[str, Any]] = self.mem_questions
        if self.redis is not None:
            try:
                res = await self.redis.pipeline([("HVALS", "xg:q:all")])
                vals = res[0] or []
                parsed_map: dict[str, dict[str, Any]] = {}
                for item in vals:
                    st = json.loads(item)
                    parsed_map[st["question_id"]] = st
                    self.mem_questions[st["question_id"]] = st
                source_map = parsed_map
            except Exception:
                source_map = self.mem_questions

        published: dict[str, dict[str, Any]] = {}
        for qid, q_state in source_map.items():
            meta = self.catalog.get(qid)
            if meta is None:
                continue
            stat = build_public_question_stat(
                meta,
                q_state,
                self.cfg.min_samples,
                self.cfg.value_min_answers,
                self.cfg.value_min_votes,
            )
            if stat is not None:
                published[qid] = stat
        self._rebuild_snapshot_bytes(published)

    async def flush_mysql_once(self) -> None:
        if self.mysql is None or not self.mysql.available:
            return
        if self.redis is not None:
            try:
                lock_res = await self.redis.pipeline([("SET", "xg:lock:mysql_flush", "1", "NX", "PX", 2800)])
                if lock_res[0] != "OK":
                    return
                dirty_res = await self.redis.pipeline([("SMEMBERS", "xg:dirty:q")])
                dirty_qids = list(dirty_res[0] or [])
                q_states: list[dict[str, Any]] = []
                if dirty_qids:
                    hm = await self.redis.pipeline([("HMGET", "xg:q:all", *dirty_qids)])
                    for raw_q in hm[0] or []:
                        if raw_q:
                            q_states.append(json.loads(raw_q))
                rej_pairs_res = await self.redis.pipeline([("HGETALL", "xg:dirty:rej")])
                raw_rej_pairs = rej_pairs_res[0] or []
                rej_deltas: dict[str, int] = {}
                for i in range(0, len(raw_rej_pairs) - 1, 2):
                    val = int(raw_rej_pairs[i + 1])
                    if val > 0:
                        rej_deltas[str(raw_rej_pairs[i])] = val
                await self.mysql.flush_batch(q_states, rej_deltas)
                cleanup_cmds: list[tuple[Any, ...]] = []
                for k, v in rej_deltas.items():
                    cleanup_cmds.append(("HINCRBY", "xg:dirty:rej", k, -v))
                if dirty_qids:
                    cleanup_cmds.append(("SREM", "xg:dirty:q", *dirty_qids))
                if cleanup_cmds:
                    await self.redis.pipeline(cleanup_cmds)
                self._pending_rej_deltas.clear()
                return
            except Exception as exc:
                sys.stderr.write(f"[telemetry] Redis-MySQL flush warning: {exc}\n")
                sys.stderr.flush()
                return

        if not self._dirty_qids and not self._pending_rej_deltas:
            return
        dirty_qids = list(self._dirty_qids)
        q_states = [self.mem_questions[qid] for qid in dirty_qids if qid in self.mem_questions]
        rej_deltas = dict(self._pending_rej_deltas)
        await self.mysql.flush_batch(q_states, rej_deltas)
        self._dirty_qids.difference_update(dirty_qids)
        self._pending_rej_deltas.clear()

    async def get_summary_bytes(self) -> bytes:
        rejections = dict(self.mem_rejections)
        if self.redis is not None:
            try:
                res = await self.redis.pipeline([("HGETALL", "xg:rej:totals")])
                raw_pairs = res[0] or []
                redis_rej: dict[str, int] = {}
                for i in range(0, len(raw_pairs) - 1, 2):
                    redis_rej[str(raw_pairs[i])] = int(raw_pairs[i + 1])
                if redis_rej:
                    rejections = redis_rej
            except Exception:
                pass

        published_stats: list[tuple[str, dict[str, Any]]] = []
        for qid, st in self.mem_questions.items():
            meta = self.catalog.get(qid)
            if meta is None:
                continue
            pub = build_public_question_stat(
                meta,
                st,
                self.cfg.min_samples,
                self.cfg.value_min_answers,
                self.cfg.value_min_votes,
            )
            if pub is not None:
                published_stats.append((qid, pub))
        hardest = sorted(published_stats, key=lambda x: (x[1]["accuracy"], -x[1]["n"]))[:15]
        value_ready_items = [(qid, s) for qid, s in published_stats if s.get("valueTier") is not None]
        top_gems = sorted(
            [item for item in value_ready_items if item[1].get("valueTier") == "gem"],
            key=lambda x: (-int(x[1].get("valueScore", 0)), -int(x[1].get("gemCount", 0))),
        )[:15]
        top_trash = sorted(
            [item for item in value_ready_items if item[1].get("valueTier") == "low"],
            key=lambda x: (int(x[1].get("valueScore", 100)), -int(x[1].get("trashCount", 0))),
        )[:15]

        payload = {
            "enabled": self.cfg.enabled,
            "mode": "redis+mysql" if (self.redis and self.mysql) else ("redis" if self.redis else ("mysql" if self.mysql else "memory")),
            "queueDepth": len(self.queue),
            "voteQueueDepth": len(self.vote_queue),
            "droppedOverflow": self.dropped_overflow,
            "trackedQuestions": len(self.mem_questions),
            "publishedQuestions": len(published_stats),
            "valueReadyQuestions": len(value_ready_items),
            "gemQuestions": sum(1 for _, s in value_ready_items if s.get("valueTier") == "gem"),
            "lowValueQuestions": sum(1 for _, s in value_ready_items if s.get("valueTier") == "low"),
            "rejections": rejections,
            "hardestTop15": [{"questionId": qid, **stat} for qid, stat in hardest],
            "topGems": [{"questionId": qid, **stat} for qid, stat in top_gems],
            "topTrash": [{"questionId": qid, **stat} for qid, stat in top_trash],
            "redisOk": self.redis.last_ok if self.redis else None,
            "mysqlOk": self.mysql.last_ok if self.mysql else None,
        }
        return json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")

    def health_fields(self) -> dict[str, Any]:
        return {
            "telemetry": self.cfg.enabled,
            "telemetryQueue": len(self.queue),
            "telemetryVoteQueue": len(self.vote_queue),
            "telemetryPublished": self.published_count,
            "redisOk": self.redis.last_ok if self.redis else None,
            "mysqlOk": self.mysql.last_ok if self.mysql else None,
        }


async def run_cli_status_check(
    env_path: Path,
    port: int | None = None,
) -> tuple[int, dict[str, Any]]:
    """Inspect telemetry.env, verify live Redis/MySQL connectivity, and query local service."""
    migrated_from = migrate_legacy_release_env(env_path)
    env_exists = env_path.is_file()
    env_data = parse_env_dict(env_path) if env_exists else {}
    enabled = env_data.get("TELEMETRY_ENABLED", "").lower() in ("1", "true", "yes", "on")
    locked = is_setup_locked(env_path)

    redis_host = env_data.get("REDIS_HOST", "").strip()
    redis_port = int(env_data.get("REDIS_PORT", "6379") or 6379)
    redis_pass = env_data.get("REDIS_PASSWORD", "")
    redis_db = int(env_data.get("REDIS_DB", "0") or 0)

    mysql_host = env_data.get("MYSQL_HOST", "").strip()
    mysql_port = int(env_data.get("MYSQL_PORT", "3306") or 3306)
    mysql_user = env_data.get("MYSQL_USER", "xigai").strip() or "xigai"
    mysql_pass = env_data.get("MYSQL_PASSWORD", "")
    mysql_db = env_data.get("MYSQL_DATABASE", "xigai_telemetry").strip() or "xigai_telemetry"

    redis_res: dict[str, Any] | None = None
    mysql_res: dict[str, Any] | None = None
    exit_code = 0

    if redis_host:
        redis_res = await test_redis_connection(redis_host, redis_port, redis_pass, redis_db)
        if not redis_res["ok"]:
            exit_code = 1

    if mysql_host:
        mysql_res = await test_mysql_connection(
            mysql_host,
            mysql_port,
            mysql_user,
            mysql_pass,
            mysql_db,
            Path(__file__).resolve().parent / "telemetry_schema.sql",
            False,
        )
        if not mysql_res["ok"]:
            exit_code = 1

    service_health: dict[str, Any] | None = None
    service_summary: dict[str, Any] | None = None
    if port is not None and 1 <= port <= 65535:
        import urllib.request

        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=2) as res:
                service_health = json.loads(res.read().decode("utf-8"))
        except Exception as exc:
            service_health = {"ok": False, "error": str(exc)}

        admin_token = env_data.get("TELEMETRY_ADMIN_TOKEN", "").strip()
        try:
            headers = {"Authorization": f"Bearer {admin_token}"} if admin_token else {}
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/telemetry/summary",
                headers=headers,
            )
            with urllib.request.urlopen(req, timeout=2) as res:
                service_summary = json.loads(res.read().decode("utf-8"))
        except Exception:
            service_summary = None

    report: dict[str, Any] = {
        "envFile": str(env_path),
        "envExists": env_exists,
        "migratedFrom": str(migrated_from) if migrated_from else None,
        "enabled": enabled,
        "setupLocked": locked,
        "redis": (
            {"host": f"{redis_host}:{redis_port}/{redis_db}", **redis_res}
            if redis_res is not None
            else {"configured": False}
        ),
        "mysql": (
            {"host": f"{mysql_host}:{mysql_port}/{mysql_db}", "user": mysql_user, **mysql_res}
            if mysql_res is not None
            else {"configured": False}
        ),
        "serviceHealth": service_health,
        "summary": service_summary,
    }
    return exit_code, report


def _cli_main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="XiGai Telemetry Status & Connection Diagnostics")
    parser.add_argument("--check", action="store_true", help="Verify Redis/MySQL connectivity from telemetry.env")
    parser.add_argument("--env-file", type=Path, default=None, help="Path to telemetry.env")
    parser.add_argument("--port", type=int, default=None, help="Local serve.py port for live runtime summary")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Print JSON output")
    args = parser.parse_args(argv)

    env_path = args.env_file or resolve_telemetry_env_path(None)
    code, report = asyncio.run(run_cli_status_check(env_path, args.port))
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return code

    print("==========================================")
    print("  习概备考通 · 遥测数据库连接诊断")
    print("==========================================")
    print(f"配置文件: {report['envFile']} ({'已存在' if report['envExists'] else '未生成'})")
    if report.get("migratedFrom"):
        print(f"自动迁移: {report['migratedFrom']} -> {report['envFile']}")
    print(f"遥测状态: {'已启用' if report['enabled'] else '未启用'} | 向导锁定: {'已锁定' if report['setupLocked'] else '未锁定 (Web可配置)'}")
    r_info = report["redis"]
    if r_info.get("configured", True) and "host" in r_info:
        mark = "OK" if r_info.get("ok") else "FAIL"
        print(f"Redis   : [{mark}] {r_info['host']} — {r_info.get('message')}")
    else:
        print("Redis   : [未配置]")

    m_info = report["mysql"]
    if m_info.get("configured", True) and "host" in m_info:
        mark = "OK" if m_info.get("ok") else "FAIL"
        print(f"MySQL   : [{mark}] {m_info['user']}@{m_info['host']} — {m_info.get('message')}")
    else:
        print("MySQL   : [未配置 / 纯 Redis 模式]")

    sh = report.get("serviceHealth")
    if isinstance(sh, dict):
        if "status" in sh:
            print(
                f"本机服务: OK (version={sh.get('version')}, queue={sh.get('telemetryQueue', 0)}, "
                f"published={sh.get('telemetryPublished', 0)})"
            )
        else:
            print(f"本机服务: 不可达 ({sh.get('error', 'unknown')})")

    sm = report.get("summary")
    if isinstance(sm, dict):
        print(
            f"运行汇总: mode={sm.get('mode')}, 已跟踪={sm.get('trackedQuestions')} 题, "
            f"已发布={sm.get('publishedQuestions')} 题"
        )
    print("==========================================")
    return code


if __name__ == "__main__":
    raise SystemExit(_cli_main())
