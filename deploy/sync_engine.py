#!/usr/bin/env python3
"""Ephemeral 6-digit cross-device cloud sync engine with multi-layer anti-abuse.

Provides 10-minute TTL, burn-on-read progress transfer with strict BackupPayload
schema sanitization, Redis multi-worker coordination (plus in-memory fallback),
and adaptive brute-force / spray circuit breaking.
"""

from __future__ import annotations

import asyncio
import base64
import dataclasses
import gzip
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from typing import Any, Callable

try:
    from telemetry_engine import AsyncRedisPool
except ImportError:  # pragma: no cover
    AsyncRedisPool = Any  # type: ignore

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
CODE_RE = re.compile(r"^\d{6}$")
WEAK_CODES = frozenset({"123456", "654321", "012345", "543210"})

LUA_CONSUME_SLOT = (
    "local v = redis.call('GET', KEYS[1]); "
    "if v then redis.call('DEL', KEYS[1]) end; "
    "return v"
)


class SyncValidationError(ValueError):
    """Raised when uploaded backup JSON violates schema or size limits."""

    def __init__(self, code: str, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclasses.dataclass(frozen=True)
class SyncConfig:
    ttl_sec: int = 600
    max_raw_bytes: int = 512 * 1024
    max_compressed_bytes: int = 128 * 1024
    max_active_slots: int = 512
    max_total_bytes: int = 32 * 1024 * 1024
    upload_min_interval_sec: int = 5
    upload_limit_per_min: int = 3
    upload_limit_per_hour: int = 15
    max_active_slots_per_ip: int = 2
    download_limit_per_min: int = 6
    miss_delay_range_ms: tuple[int, int] = (120, 180)
    global_spray_warn_misses_per_min: int = 120
    global_spray_halt_misses_per_min: int = 400
    salt: str = ""

    @classmethod
    def from_env(cls) -> "SyncConfig":
        salt = (
            os.environ.get("SYNC_SALT", "").strip()
            or os.environ.get("TELEMETRY_SALT", "").strip()
            or secrets.token_hex(16)
        )
        return cls(
            ttl_sec=max(10, int(os.environ.get("SYNC_TTL_SEC", "600") or 600)),
            max_active_slots=max(16, int(os.environ.get("SYNC_MAX_SLOTS", "512") or 512)),
            max_total_bytes=max(
                512 * 1024, int(os.environ.get("SYNC_MAX_TOTAL_BYTES", str(32 * 1024 * 1024)) or 32 * 1024 * 1024)
            ),
            salt=salt,
        )


def _as_int(val: Any, default: int = 0, *, minimum: int = 0, maximum: int = 10_000_000_000_000) -> int:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return default
    iv = int(val)
    if iv < minimum:
        return minimum
    if iv > maximum:
        return maximum
    return iv


def _as_float(val: Any, default: float = 0.0, *, minimum: float = 0.0, maximum: float = 1e9) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return default
    fv = float(val)
    if fv < minimum:
        return minimum
    if fv > maximum:
        return maximum
    return round(fv, 3)


def _as_str(val: Any, max_len: int, default: str = "") -> str:
    if not isinstance(val, str):
        return default
    return val[:max_len]


def _sanitize_question_records(raw_records: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(raw_records, dict):
        raise SyncValidationError("invalid_payload", "同步数据缺少有效的做题记录字段 (records)")
    if len(raw_records) > 4000:
        raise SyncValidationError("invalid_payload", "做题记录条数超出单次同步上限 (4000)")

    clean: dict[str, dict[str, Any]] = {}
    for key, rec in raw_records.items():
        if not isinstance(key, str) or not key or len(key) > 64 or not isinstance(rec, dict):
            raise SyncValidationError("invalid_payload", "做题记录条目格式无效")
        last_result = rec.get("lastResult")
        if last_result not in ("correct", "wrong"):
            last_result = "correct"
        next_rev = rec.get("nextReviewAt")
        last_wrong = rec.get("lastWrongAt")
        sanitized: dict[str, Any] = {
            "questionId": _as_str(rec.get("questionId"), 64, key) or key,
            "attempts": _as_int(rec.get("attempts")),
            "correctCount": _as_int(rec.get("correctCount")),
            "wrongCount": _as_int(rec.get("wrongCount")),
            "consecutiveCorrect": _as_int(rec.get("consecutiveCorrect")),
            "inWrongBook": bool(rec.get("inWrongBook", False)),
            "bookmarked": bool(rec.get("bookmarked", False)),
            "ebbinghausStage": _as_int(rec.get("ebbinghausStage"), 0, minimum=0, maximum=12),
            "nextReviewAt": _as_int(next_rev) if isinstance(next_rev, (int, float)) and not isinstance(next_rev, bool) else None,
            "lastAttemptAt": _as_int(rec.get("lastAttemptAt")),
            "lastWrongAt": _as_int(last_wrong) if isinstance(last_wrong, (int, float)) and not isinstance(last_wrong, bool) else None,
            "lastResult": last_result,
        }
        if "lastCorrectAt" in rec:
            lc = rec.get("lastCorrectAt")
            sanitized["lastCorrectAt"] = _as_int(lc) if isinstance(lc, (int, float)) and not isinstance(lc, bool) else None
        if isinstance(rec.get("lastDurationSec"), (int, float)) and not isinstance(rec.get("lastDurationSec"), bool):
            sanitized["lastDurationSec"] = _as_float(rec["lastDurationSec"])
        clean[key] = sanitized
    return clean


def _sanitize_exam_history(raw_history: Any) -> list[dict[str, Any]]:
    if raw_history is None:
        return []
    if not isinstance(raw_history, list):
        raise SyncValidationError("invalid_payload", "模考记录格式无效")
    if len(raw_history) > 100:
        raise SyncValidationError("invalid_payload", "模考记录条数超出上限 (100)")

    clean: list[dict[str, Any]] = []
    for exam in raw_history:
        if not isinstance(exam, dict):
            continue
        raw_ch_stats = exam.get("chapterStats")
        ch_stats: list[dict[str, Any]] = []
        if isinstance(raw_ch_stats, list):
            for cs in raw_ch_stats[:20]:
                if isinstance(cs, dict):
                    ch_stats.append(
                        {
                            "chapterId": _as_str(cs.get("chapterId"), 64),
                            "chapterTitle": _as_str(cs.get("chapterTitle"), 128),
                            "total": _as_int(cs.get("total")),
                            "correct": _as_int(cs.get("correct")),
                            "wrong": _as_int(cs.get("wrong")),
                        }
                    )

        raw_items = exam.get("items")
        items: list[dict[str, Any]] = []
        if isinstance(raw_items, list):
            for item in raw_items[:120]:
                if not isinstance(item, dict):
                    continue
                ua = [str(x)[:8] for x in (item.get("userAnswer") or [])[:8]] if isinstance(item.get("userAnswer"), list) else []
                ca = [str(x)[:8] for x in (item.get("correctAnswer") or [])[:8]] if isinstance(item.get("correctAnswer"), list) else []
                items.append(
                    {
                        "questionId": _as_str(item.get("questionId"), 64),
                        "userAnswer": ua,
                        "correctAnswer": ca,
                        "isCorrect": bool(item.get("isCorrect", False)),
                        "flagged": bool(item.get("flagged", False)),
                        "timeSpentSec": _as_float(item.get("timeSpentSec")),
                    }
                )

        entry: dict[str, Any] = {
            "id": _as_str(exam.get("id"), 64),
            "createdAt": _as_int(exam.get("createdAt")),
            "durationUsedSec": _as_int(exam.get("durationUsedSec")),
            "totalLimitSec": _as_int(exam.get("totalLimitSec")),
            "singleTotal": _as_int(exam.get("singleTotal")),
            "singleCorrect": _as_int(exam.get("singleCorrect")),
            "multipleTotal": _as_int(exam.get("multipleTotal")),
            "multipleCorrect": _as_int(exam.get("multipleCorrect")),
            "score": _as_float(exam.get("score")),
            "maxScore": _as_float(exam.get("maxScore")),
            "avgTimePerQuestionSec": _as_float(exam.get("avgTimePerQuestionSec")),
            "chapterStats": ch_stats,
            "items": items,
        }
        if isinstance(exam.get("sourceLabel"), str):
            entry["sourceLabel"] = _as_str(exam["sourceLabel"], 64)
        clean.append(entry)
    return clean


def _sanitize_custom_notes(raw_notes: Any) -> dict[str, dict[str, Any]]:
    if raw_notes is None:
        return {}
    if not isinstance(raw_notes, dict):
        raise SyncValidationError("invalid_payload", "自定义笔记格式无效")
    if len(raw_notes) > 40:
        raise SyncValidationError("invalid_payload", "自定义笔记节数超出上限 (40)")

    clean: dict[str, dict[str, Any]] = {}
    for sec_id, note in raw_notes.items():
        if not isinstance(sec_id, str) or not sec_id or len(sec_id) > 64 or not isinstance(note, dict):
            continue
        raw_pts = note.get("points")
        points: list[dict[str, Any]] = []
        if isinstance(raw_pts, list):
            for pt in raw_pts[:80]:
                if not isinstance(pt, dict):
                    continue
                pt_obj: dict[str, Any] = {
                    "id": _as_str(pt.get("id"), 64),
                    "heading": _as_str(pt.get("heading"), 256),
                    "content": _as_str(pt.get("content"), 8192),
                }
                if isinstance(pt.get("tags"), list):
                    pt_obj["tags"] = [_as_str(t, 48) for t in pt["tags"][:16] if isinstance(t, str)]
                points.append(pt_obj)

        sec_obj: dict[str, Any] = {
            "sectionId": _as_str(note.get("sectionId"), 64, sec_id) or sec_id,
            "title": _as_str(note.get("title"), 256),
            "overview": _as_str(note.get("overview"), 2048),
            "points": points,
        }
        if isinstance(note.get("mnemonics"), list):
            sec_obj["mnemonics"] = [_as_str(m, 512) for m in note["mnemonics"][:30] if isinstance(m, str)]
        clean[sec_id] = sec_obj

    notes_bytes = len(json.dumps(clean, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    if notes_bytes > 200 * 1024:
        raise SyncValidationError("payload_too_large", "自定义笔记体积超出 200 KiB 上限", status_code=413)
    return clean


def sanitize_backup_payload(
    raw_bytes: bytes,
    max_raw_bytes: int = 512 * 1024,
    max_compressed_bytes: int = 128 * 1024,
) -> tuple[bytes, dict[str, int]]:
    """Validate, whitelist-strip, canonicalize, and gzip-compress an uploaded backup."""
    if len(raw_bytes) > max_raw_bytes:
        raise SyncValidationError("payload_too_large", "进度文件体积超过 512 KiB 限制", status_code=413)

    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except Exception as exc:
        raise SyncValidationError("invalid_payload", "JSON 格式解析失败") from exc

    if not isinstance(parsed, dict) or parsed.get("app") != "xigai-exam-prep":
        raise SyncValidationError("invalid_payload", "无效的备考通同步数据（缺少 app 标识）")

    exported_at = _as_str(parsed.get("exportedAt"), 40)
    exam_date = parsed.get("examDate")
    if not isinstance(exam_date, str) or not DATE_RE.match(exam_date):
        exam_date = "2027-01-01"

    records = _sanitize_question_records(parsed.get("records"))
    exam_history = _sanitize_exam_history(parsed.get("examHistory"))
    custom_notes = _sanitize_custom_notes(parsed.get("customNotes"))

    canonical = {
        "app": "xigai-exam-prep",
        "version": 1,
        "exportedAt": exported_at,
        "examDate": exam_date,
        "records": records,
        "examHistory": exam_history,
        "customNotes": custom_notes,
    }
    raw_canonical = json.dumps(canonical, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    gz_bytes = gzip.compress(raw_canonical, compresslevel=6)
    if len(gz_bytes) > max_compressed_bytes:
        raise SyncValidationError("payload_too_large", "压缩后进度体积仍超过 128 KiB 上限", status_code=413)

    summary = {
        "recordCount": len(records),
        "examCount": len(exam_history),
        "noteCount": len(custom_notes),
        "compressedBytes": len(gz_bytes),
    }
    return gz_bytes, summary


def is_weak_sync_code(code: str) -> bool:
    if len(set(code)) == 1 or code in WEAK_CODES:
        return True
    diffs = [ord(code[i + 1]) - ord(code[i]) for i in range(5)]
    return all(d == 1 for d in diffs) or all(d == -1 for d in diffs)


def generate_candidate_code() -> str:
    for _ in range(32):
        code = f"{secrets.randbelow(1_000_000):06d}"
        if not is_weak_sync_code(code):
            return code
    return f"{secrets.randbelow(1_000_000):06d}"


@dataclasses.dataclass
class _MemorySlot:
    gz_bytes: bytes
    size: int
    ip_hash: str
    expires_at: float


class SyncService:
    """Ephemeral 6-digit cross-device sync service with Redis + memory backends."""

    def __init__(
        self,
        cfg: SyncConfig,
        redis: AsyncRedisPool | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.cfg = cfg
        self.redis = redis
        self._clock = clock or time.time
        self._lock = asyncio.Lock()
        self._sweep_task: asyncio.Task[None] | None = None
        self._stopped = False

        # In-memory fallback structures
        self._slots: dict[str, _MemorySlot] = {}
        self._upload_last_ts: dict[str, float] = {}
        self._upload_min_win: dict[str, tuple[int, int]] = {}
        self._upload_hour_win: dict[str, tuple[int, int]] = {}
        self._dl_min_win: dict[str, tuple[int, int]] = {}
        self._dl_fails: dict[str, tuple[int, float]] = {}
        self._dl_locks: dict[str, float] = {}
        self._global_misses: dict[int, int] = {}

    def attach_redis(self, redis_pool: AsyncRedisPool | None) -> None:
        self.redis = redis_pool

    def health_fields(self) -> dict[str, Any]:
        return {
            "syncEnabled": True,
            "syncBackend": "redis" if self.redis is not None else "memory",
            "syncTtlSec": self.cfg.ttl_sec,
        }

    async def start(self) -> None:
        self._stopped = False
        if self._sweep_task is None:
            self._sweep_task = asyncio.create_task(self._sweeper_loop())

    async def stop(self) -> None:
        self._stopped = True
        if self._sweep_task is not None:
            self._sweep_task.cancel()
            try:
                await self._sweep_task
            except asyncio.CancelledError:
                pass
            self._sweep_task = None

    async def _sweeper_loop(self) -> None:
        while not self._stopped:
            try:
                await asyncio.sleep(5.0)
                await self.purge_expired()
            except asyncio.CancelledError:
                break
            except Exception:
                continue

    def _ip_hash(self, client_ip: str) -> str:
        raw_ip = (client_ip or "unknown").strip() or "unknown"
        return hmac.new(
            self.cfg.salt.encode("utf-8"),
            raw_ip.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()[:24]

    async def _sleep_miss_jitter(self) -> None:
        lo, hi = self.cfg.miss_delay_range_ms
        if hi <= 0:
            return
        delay_ms = lo if lo >= hi else lo + secrets.randbelow(hi - lo + 1)
        if delay_ms > 0:
            await asyncio.sleep(delay_ms / 1000.0)

    def _purge_memory_locked(self, now: float) -> None:
        expired_codes = [c for c, s in self._slots.items() if s.expires_at <= now]
        for c in expired_codes:
            del self._slots[c]

        cur_min = int(now // 60)
        cur_hour = int(now // 3600)
        self._upload_last_ts = {k: v for k, v in self._upload_last_ts.items() if now - v < 120}
        self._upload_min_win = {k: v for k, v in self._upload_min_win.items() if v[0] >= cur_min}
        self._upload_hour_win = {k: v for k, v in self._upload_hour_win.items() if v[0] >= cur_hour}
        self._dl_min_win = {k: v for k, v in self._dl_min_win.items() if v[0] >= cur_min}
        self._dl_fails = {k: v for k, v in self._dl_fails.items() if v[1] > now}
        self._dl_locks = {k: v for k, v in self._dl_locks.items() if v > now}
        self._global_misses = {k: v for k, v in self._global_misses.items() if k >= cur_min - 1}

    async def purge_expired(self) -> int:
        now = self._clock()
        if self.redis is not None:
            try:
                removed = await self.redis.pipeline([("ZREMRANGEBYSCORE", "xigai:sync:active", "-inf", now)])
                return int(removed[0] or 0)
            except Exception:
                return 0
        async with self._lock:
            before = len(self._slots)
            self._purge_memory_locked(now)
            return before - len(self._slots)

    async def get_stats(self) -> dict[str, int]:
        now = self._clock()
        if self.redis is not None:
            try:
                res = await self.redis.pipeline([
                    ("ZREMRANGEBYSCORE", "xigai:sync:active", "-inf", now),
                    ("ZRANGE", "xigai:sync:active", 0, -1),
                ])
                members = res[1] or []
                total_bytes = sum(int(str(m).split(":")[1]) for m in members if ":" in str(m))
                return {"activeSlots": len(members), "totalBytes": total_bytes}
            except Exception:
                pass
        async with self._lock:
            self._purge_memory_locked(now)
            return {
                "activeSlots": len(self._slots),
                "totalBytes": sum(s.size for s in self._slots.values()),
            }

    # ------------------------------------------------------------------
    # Upload flow
    # ------------------------------------------------------------------

    async def upload(self, raw_body: bytes, client_ip: str) -> tuple[int, dict[str, Any]]:
        ip_h = self._ip_hash(client_ip)
        now = self._clock()

        if self.redis is not None:
            gate = await self._upload_gate_redis(ip_h, now)
        else:
            gate = await self._upload_gate_memory(ip_h, now)
        if gate is not None:
            return gate

        try:
            gz_bytes, summary = sanitize_backup_payload(
                raw_body,
                max_raw_bytes=self.cfg.max_raw_bytes,
                max_compressed_bytes=self.cfg.max_compressed_bytes,
            )
        except SyncValidationError as exc:
            return exc.status_code, {"ok": False, "error": exc.code, "message": exc.message}

        if self.redis is not None:
            return await self._store_slot_redis(gz_bytes, summary, ip_h, now)
        return await self._store_slot_memory(gz_bytes, summary, ip_h, now)

    async def _upload_gate_memory(self, ip_h: str, now: float) -> tuple[int, dict[str, Any]] | None:
        async with self._lock:
            self._purge_memory_locked(now)

            if len(self._slots) >= self.cfg.max_active_slots:
                return 503, {"ok": False, "error": "service_busy", "message": "同步队列已满，请稍后再试", "retryAfterSec": 15}
            if sum(s.size for s in self._slots.values()) >= self.cfg.max_total_bytes:
                return 503, {"ok": False, "error": "service_busy", "message": "云端临时缓存接近上限，请稍后再试", "retryAfterSec": 15}

            last_ts = self._upload_last_ts.get(ip_h)
            if last_ts is not None and now - last_ts < self.cfg.upload_min_interval_sec:
                retry = max(1, int(self.cfg.upload_min_interval_sec - (now - last_ts)) + 1)
                return 429, {"ok": False, "error": "rate_limited", "message": f"上传过于频繁，请 {retry} 秒后再试", "retryAfterSec": retry}

            active_ip = [s for s in self._slots.values() if s.ip_hash == ip_h]
            if len(active_ip) >= self.cfg.max_active_slots_per_ip:
                earliest = min(s.expires_at for s in active_ip)
                retry = max(1, int(earliest - now) + 1)
                return 429, {"ok": False, "error": "rate_limited", "message": "同时保留的同步码数量已达上限（最多 2 个）", "retryAfterSec": retry}

            cur_min = int(now // 60)
            m_win, m_cnt = self._upload_min_win.get(ip_h, (cur_min, 0))
            if m_win == cur_min and m_cnt >= self.cfg.upload_limit_per_min:
                retry = max(1, int((cur_min + 1) * 60 - now) + 1)
                return 429, {"ok": False, "error": "rate_limited", "message": f"1 分钟内上传次数已达上限，请 {retry} 秒后再试", "retryAfterSec": retry}

            cur_hour = int(now // 3600)
            h_win, h_cnt = self._upload_hour_win.get(ip_h, (cur_hour, 0))
            if h_win == cur_hour and h_cnt >= self.cfg.upload_limit_per_hour:
                retry = max(1, min(300, int((cur_hour + 1) * 3600 - now) + 1))
                return 429, {"ok": False, "error": "rate_limited", "message": "1 小时内上传次数已达上限，请稍后再试", "retryAfterSec": retry}

            return None

    async def _store_slot_memory(
        self, gz_bytes: bytes, summary: dict[str, int], ip_h: str, now: float
    ) -> tuple[int, dict[str, Any]]:
        async with self._lock:
            self._purge_memory_locked(now)
            if len(self._slots) >= self.cfg.max_active_slots or (
                sum(s.size for s in self._slots.values()) + len(gz_bytes) > self.cfg.max_total_bytes
            ):
                return 503, {"ok": False, "error": "service_busy", "message": "同步队列繁忙，请稍后再试", "retryAfterSec": 15}

            code: str | None = None
            for _ in range(16):
                cand = generate_candidate_code()
                if cand not in self._slots:
                    code = cand
                    break
            if code is None:
                return 503, {"ok": False, "error": "service_busy", "message": "暂无法分配不重复同步码，请稍后再试", "retryAfterSec": 10}

            expires_at = now + self.cfg.ttl_sec
            self._slots[code] = _MemorySlot(
                gz_bytes=gz_bytes,
                size=len(gz_bytes),
                ip_hash=ip_h,
                expires_at=expires_at,
            )
            self._upload_last_ts[ip_h] = now
            cur_min = int(now // 60)
            m_win, m_cnt = self._upload_min_win.get(ip_h, (cur_min, 0))
            self._upload_min_win[ip_h] = (cur_min, (m_cnt + 1) if m_win == cur_min else 1)
            cur_hour = int(now // 3600)
            h_win, h_cnt = self._upload_hour_win.get(ip_h, (cur_hour, 0))
            self._upload_hour_win[ip_h] = (cur_hour, (h_cnt + 1) if h_win == cur_hour else 1)

            return 201, {
                "ok": True,
                "code": code,
                "ttlSec": self.cfg.ttl_sec,
                "expiresAt": int(expires_at * 1000),
                **summary,
            }

    async def _upload_gate_redis(self, ip_h: str, now: float) -> tuple[int, dict[str, Any]] | None:
        assert self.redis is not None
        cur_min = int(now // 60)
        cur_hour = int(now // 3600)
        cd_key = f"xigai:sync:upcd:{ip_h}"
        m_key = f"xigai:sync:upm:{ip_h}:{cur_min}"
        h_key = f"xigai:sync:uph:{ip_h}:{cur_hour}"
        try:
            res = await self.redis.pipeline([
                ("ZREMRANGEBYSCORE", "xigai:sync:active", "-inf", now),
                ("ZRANGE", "xigai:sync:active", 0, -1),
                ("TTL", cd_key),
                ("GET", m_key),
                ("GET", h_key),
            ])
        except Exception:
            return await self._upload_gate_memory(ip_h, now)

        members = res[1] or []
        if len(members) >= self.cfg.max_active_slots:
            return 503, {"ok": False, "error": "service_busy", "message": "同步队列已满，请稍后再试", "retryAfterSec": 15}

        total_bytes = 0
        ip_active = 0
        for raw_m in members:
            parts = str(raw_m).split(":")
            if len(parts) >= 3:
                total_bytes += int(parts[1])
                if parts[2] == ip_h:
                    ip_active += 1

        if total_bytes >= self.cfg.max_total_bytes:
            return 503, {"ok": False, "error": "service_busy", "message": "云端临时缓存接近上限，请稍后再试", "retryAfterSec": 15}

        cd_ttl = int(res[2] or -2)
        if cd_ttl > 0:
            return 429, {"ok": False, "error": "rate_limited", "message": f"上传过于频繁，请 {cd_ttl} 秒后再试", "retryAfterSec": cd_ttl}

        if ip_active >= self.cfg.max_active_slots_per_ip:
            return 429, {"ok": False, "error": "rate_limited", "message": "同时保留的同步码数量已达上限（最多 2 个）", "retryAfterSec": 15}

        if int(res[3] or 0) >= self.cfg.upload_limit_per_min:
            retry = max(1, int((cur_min + 1) * 60 - now) + 1)
            return 429, {"ok": False, "error": "rate_limited", "message": f"1 分钟内上传次数已达上限，请 {retry} 秒后再试", "retryAfterSec": retry}

        if int(res[4] or 0) >= self.cfg.upload_limit_per_hour:
            return 429, {"ok": False, "error": "rate_limited", "message": "1 小时内上传次数已达上限，请稍后再试", "retryAfterSec": 60}

        return None

    async def _store_slot_redis(
        self, gz_bytes: bytes, summary: dict[str, int], ip_h: str, now: float
    ) -> tuple[int, dict[str, Any]]:
        assert self.redis is not None
        b64_payload = base64.b64encode(gz_bytes).decode("ascii")
        ttl = self.cfg.ttl_sec
        expires_at = now + ttl
        code: str | None = None
        try:
            for _ in range(16):
                cand = generate_candidate_code()
                set_res = await self.redis.pipeline([
                    ("SET", f"xigai:sync:slot:{cand}", b64_payload, "NX", "EX", ttl)
                ])
                if set_res[0] == "OK":
                    code = cand
                    break
            if code is None:
                return 503, {"ok": False, "error": "service_busy", "message": "暂无法分配不重复同步码，请稍后再试", "retryAfterSec": 10}

            cur_min = int(now // 60)
            cur_hour = int(now // 3600)
            member = f"{code}:{len(gz_bytes)}:{ip_h}"
            await self.redis.pipeline([
                ("ZADD", "xigai:sync:active", expires_at, member),
                ("EXPIRE", "xigai:sync:active", ttl + 30),
                ("SET", f"xigai:sync:upcd:{ip_h}", "1", "EX", self.cfg.upload_min_interval_sec),
                ("INCR", f"xigai:sync:upm:{ip_h}:{cur_min}"),
                ("EXPIRE", f"xigai:sync:upm:{ip_h}:{cur_min}", 70),
                ("INCR", f"xigai:sync:uph:{ip_h}:{cur_hour}"),
                ("EXPIRE", f"xigai:sync:uph:{ip_h}:{cur_hour}", 3700),
            ])
        except Exception:
            return await self._store_slot_memory(gz_bytes, summary, ip_h, now)

        return 201, {
            "ok": True,
            "code": code,
            "ttlSec": ttl,
            "expiresAt": int(expires_at * 1000),
            **summary,
        }

    # ------------------------------------------------------------------
    # Download flow (burn-on-read + adaptive anti-brute-force)
    # ------------------------------------------------------------------

    async def download(self, raw_body: bytes, client_ip: str) -> tuple[int, dict[str, Any]]:
        ip_h = self._ip_hash(client_ip)
        now = self._clock()

        try:
            body_obj = json.loads(raw_body.decode("utf-8"))
            if not isinstance(body_obj, dict):
                raise ValueError("object expected")
            raw_code = str(body_obj.get("code") or "").strip()
        except Exception:
            return 400, {"ok": False, "error": "invalid_payload", "message": "请求格式无效"}

        if self.redis is not None:
            gate = await self._download_gate_redis(ip_h, now)
        else:
            gate = await self._download_gate_memory(ip_h, now)
        if gate is not None:
            return gate

        if not CODE_RE.match(raw_code):
            if self.redis is not None:
                lock_sec = await self._record_miss_redis(ip_h, now)
            else:
                lock_sec = await self._record_miss_memory(ip_h, now)
            await self._sleep_miss_jitter()
            if lock_sec > 0:
                return 429, {"ok": False, "error": "rate_limited", "message": f"错误次数过多，请 {lock_sec} 秒后再试", "retryAfterSec": lock_sec}
            return 400, {"ok": False, "error": "invalid_code", "message": "请输入 6 位数字同步码"}

        if self.redis is not None:
            gz_bytes = await self._consume_slot_redis(raw_code, ip_h)
        else:
            gz_bytes = await self._consume_slot_memory(raw_code, ip_h, now)

        if gz_bytes is None:
            if self.redis is not None:
                lock_sec = await self._record_miss_redis(ip_h, now)
            else:
                lock_sec = await self._record_miss_memory(ip_h, now)
            await self._sleep_miss_jitter()
            if lock_sec > 0:
                return 429, {"ok": False, "error": "rate_limited", "message": f"尝试次数过多，已触发临时冷却，请 {lock_sec} 秒后再试", "retryAfterSec": lock_sec}
            return 404, {"ok": False, "error": "not_found", "message": "同步码不存在、已被接收或已过期失效"}

        try:
            payload_obj = json.loads(gzip.decompress(gz_bytes).decode("utf-8"))
        except Exception:
            return 500, {"ok": False, "error": "corrupt_payload", "message": "云端同步数据损坏，请发送端重新上传"}

        return 200, {"ok": True, "payload": payload_obj}

    async def _download_gate_memory(self, ip_h: str, now: float) -> tuple[int, dict[str, Any]] | None:
        async with self._lock:
            self._purge_memory_locked(now)
            cur_min = int(now // 60)
            g_misses = self._global_misses.get(cur_min, 0)
            if g_misses >= self.cfg.global_spray_halt_misses_per_min:
                return 503, {"ok": False, "error": "service_busy", "message": "同步校验防护已启动，请 15 秒后再试", "retryAfterSec": 15}

            lock_until = self._dl_locks.get(ip_h)
            if lock_until is not None and lock_until > now:
                retry = max(1, int(lock_until - now) + 1)
                return 429, {"ok": False, "error": "rate_limited", "message": f"操作过于频繁，请 {retry} 秒后再试", "retryAfterSec": retry}

            strict = g_misses >= self.cfg.global_spray_warn_misses_per_min
            limit = 2 if strict else self.cfg.download_limit_per_min
            w_min, cnt = self._dl_min_win.get(ip_h, (cur_min, 0))
            next_cnt = (cnt + 1) if w_min == cur_min else 1
            if next_cnt > limit:
                retry = max(1, int((cur_min + 1) * 60 - now) + 1)
                return 429, {"ok": False, "error": "rate_limited", "message": f"请求过于频繁，请 {retry} 秒后再试", "retryAfterSec": retry}
            self._dl_min_win[ip_h] = (cur_min, next_cnt)
            return None

    async def _consume_slot_memory(self, code: str, ip_h: str, now: float) -> bytes | None:
        async with self._lock:
            self._purge_memory_locked(now)
            slot = self._slots.pop(code, None)
            if slot is None or slot.expires_at <= now:
                return None
            self._dl_fails.pop(ip_h, None)
            return slot.gz_bytes

    def _lock_duration_for_fails(self, fails: int, strict: bool) -> int:
        if strict:
            return 120 if fails >= 2 else 0
        if fails >= 9:
            return 900
        if fails >= 6:
            return 180
        if fails >= 4:
            return 30
        return 0

    async def _record_miss_memory(self, ip_h: str, now: float) -> int:
        async with self._lock:
            cur_min = int(now // 60)
            g_misses = self._global_misses.get(cur_min, 0) + 1
            self._global_misses[cur_min] = g_misses
            strict = g_misses >= self.cfg.global_spray_warn_misses_per_min

            prev_cnt, exp = self._dl_fails.get(ip_h, (0, 0.0))
            fails = (prev_cnt + 1) if exp > now else 1
            self._dl_fails[ip_h] = (fails, now + 600)

            lock_sec = self._lock_duration_for_fails(fails, strict)
            if lock_sec > 0:
                self._dl_locks[ip_h] = now + lock_sec
            return lock_sec

    async def _download_gate_redis(self, ip_h: str, now: float) -> tuple[int, dict[str, Any]] | None:
        assert self.redis is not None
        cur_min = int(now // 60)
        g_key = f"xigai:sync:gmiss:{cur_min}"
        lock_key = f"xigai:sync:lock:{ip_h}"
        att_key = f"xigai:sync:dlm:{ip_h}:{cur_min}"
        try:
            res = await self.redis.pipeline([
                ("GET", g_key),
                ("TTL", lock_key),
                ("INCR", att_key),
                ("EXPIRE", att_key, 70),
            ])
        except Exception:
            return await self._download_gate_memory(ip_h, now)

        g_misses = int(res[0] or 0)
        if g_misses >= self.cfg.global_spray_halt_misses_per_min:
            return 503, {"ok": False, "error": "service_busy", "message": "同步校验防护已启动，请 15 秒后再试", "retryAfterSec": 15}

        lock_ttl = int(res[1] or -2)
        if lock_ttl > 0:
            return 429, {"ok": False, "error": "rate_limited", "message": f"操作过于频繁，请 {lock_ttl} 秒后再试", "retryAfterSec": lock_ttl}

        strict = g_misses >= self.cfg.global_spray_warn_misses_per_min
        limit = 2 if strict else self.cfg.download_limit_per_min
        attempts = int(res[2] or 0)
        if attempts > limit:
            retry = max(1, int((cur_min + 1) * 60 - now) + 1)
            return 429, {"ok": False, "error": "rate_limited", "message": f"请求过于频繁，请 {retry} 秒后再试", "retryAfterSec": retry}
        return None

    async def _consume_slot_redis(self, code: str, ip_h: str) -> bytes | None:
        assert self.redis is not None
        slot_key = f"xigai:sync:slot:{code}"
        try:
            res = await self.redis.pipeline([
                ("EVAL", LUA_CONSUME_SLOT, 1, slot_key),
                ("ZRANGE", "xigai:sync:active", 0, -1),
            ])
            raw_b64 = res[0]
            if not raw_b64:
                return None
            members = res[1] or []
            cleanup_cmds: list[tuple[Any, ...]] = [("DEL", f"xigai:sync:fails:{ip_h}")]
            prefix = f"{code}:"
            for m in members:
                if str(m).startswith(prefix):
                    cleanup_cmds.append(("ZREM", "xigai:sync:active", m))
            await self.redis.pipeline(cleanup_cmds)
            return base64.b64decode(str(raw_b64).encode("ascii"))
        except Exception:
            return await self._consume_slot_memory(code, ip_h, self._clock())

    async def _record_miss_redis(self, ip_h: str, now: float) -> int:
        assert self.redis is not None
        cur_min = int(now // 60)
        g_key = f"xigai:sync:gmiss:{cur_min}"
        fails_key = f"xigai:sync:fails:{ip_h}"
        try:
            res = await self.redis.pipeline([
                ("INCR", g_key),
                ("EXPIRE", g_key, 120),
                ("INCR", fails_key),
                ("EXPIRE", fails_key, 600),
            ])
            g_misses = int(res[0] or 0)
            fails = int(res[2] or 0)
            strict = g_misses >= self.cfg.global_spray_warn_misses_per_min
            lock_sec = self._lock_duration_for_fails(fails, strict)
            if lock_sec > 0:
                await self.redis.pipeline([("SET", f"xigai:sync:lock:{ip_h}", "1", "EX", lock_sec)])
            return lock_sec
        except Exception:
            return await self._record_miss_memory(ip_h, now)
