"""Unit tests for ephemeral 6-digit cross-device sync & anti-abuse engine."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "deploy"))

from sync_engine import (  # noqa: E402
    SyncConfig,
    SyncService,
    SyncValidationError,
    generate_candidate_code,
    is_weak_sync_code,
    sanitize_backup_payload,
)


def make_backup_bytes(**overrides: object) -> bytes:
    payload: dict[str, object] = {
        "app": "xigai-exam-prep",
        "version": 1,
        "exportedAt": "2026-12-18T10:30:00.000Z",
        "examDate": "2027-01-05",
        "records": {
            "sizheng-ch0-s1-s-001": {
                "questionId": "sizheng-ch0-s1-s-001",
                "attempts": 2,
                "correctCount": 1,
                "wrongCount": 1,
                "consecutiveCorrect": 1,
                "inWrongBook": True,
                "bookmarked": True,
                "ebbinghausStage": 1,
                "nextReviewAt": 1797600000000,
                "lastAttemptAt": 1797590000000,
                "lastWrongAt": 1797580000000,
                "lastResult": "wrong",
                "lastDurationSec": 8.5,
            }
        },
        "examHistory": [],
        "customNotes": {},
    }
    payload.update(overrides)
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


class FakeClock:
    def __init__(self, start: float = 1_700_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> float:
        self.now += seconds
        return self.now


class SyncEngineTests(unittest.IsolatedAsyncioTestCase):
    def _service(self, clock: FakeClock, **cfg_kw: object) -> SyncService:
        cfg = SyncConfig(
            salt="unit-test-sync-salt",
            miss_delay_range_ms=(0, 0),
            **cfg_kw,  # type: ignore[arg-type]
        )
        return SyncService(cfg, redis=None, clock=clock)

    async def test_upload_download_roundtrip_and_burn_on_read(self) -> None:
        clock = FakeClock()
        svc = self._service(clock)
        raw = make_backup_bytes()

        status, up = await svc.upload(raw, "203.0.113.10")
        self.assertEqual(status, 201)
        self.assertTrue(up["ok"])
        code = up["code"]
        self.assertRegex(code, r"^\d{6}$")
        self.assertFalse(is_weak_sync_code(code))
        self.assertEqual(up["recordCount"], 1)

        dl_body = json.dumps({"code": code}).encode("utf-8")
        st1, dl1 = await svc.download(dl_body, "198.51.100.22")
        self.assertEqual(st1, 200)
        self.assertTrue(dl1["ok"])
        self.assertIn("sizheng-ch0-s1-s-001", dl1["payload"]["records"])

        # Burn-on-read: immediate second download must return 404
        st2, dl2 = await svc.download(dl_body, "198.51.100.23")
        self.assertEqual(st2, 404)
        self.assertFalse(dl2["ok"])

        stats = await svc.get_stats()
        self.assertEqual(stats["activeSlots"], 0)
        self.assertEqual(stats["totalBytes"], 0)

    async def test_ttl_expiration_permanently_deletes_slot_and_frees_budget(self) -> None:
        clock = FakeClock()
        svc = self._service(clock, ttl_sec=60)
        st, up = await svc.upload(make_backup_bytes(), "203.0.113.11")
        self.assertEqual(st, 201)
        code = up["code"]

        stats_before = await svc.get_stats()
        self.assertEqual(stats_before["activeSlots"], 1)
        self.assertGreater(stats_before["totalBytes"], 0)

        clock.advance(60.5)
        purged = await svc.purge_expired()
        self.assertEqual(purged, 1)

        stats_after = await svc.get_stats()
        self.assertEqual(stats_after["activeSlots"], 0)
        self.assertEqual(stats_after["totalBytes"], 0)

        st_dl, dl = await svc.download(json.dumps({"code": code}).encode("utf-8"), "198.51.100.99")
        self.assertEqual(st_dl, 404)
        self.assertFalse(dl["ok"])

    async def test_default_ttl_is_ten_minutes(self) -> None:
        self.assertEqual(SyncConfig().ttl_sec, 600)
        old_env = os.environ.pop("SYNC_TTL_SEC", None)
        try:
            env_cfg = SyncConfig.from_env()
            self.assertEqual(env_cfg.ttl_sec, 600)
        finally:
            if old_env is not None:
                os.environ["SYNC_TTL_SEC"] = old_env

        clock = FakeClock()
        svc = self._service(clock)
        st, up = await svc.upload(make_backup_bytes(), "203.0.113.12")
        self.assertEqual(st, 201)
        self.assertEqual(up["ttlSec"], 600)
        code = up["code"]

        clock.advance(590.0)
        self.assertEqual(await svc.purge_expired(), 0)
        st_ok, dl_ok = await svc.download(json.dumps({"code": code}).encode("utf-8"), "198.51.100.12")
        self.assertEqual(st_ok, 200)
        self.assertTrue(dl_ok["ok"])

        clock.advance(10.0)
        st2, up2 = await svc.upload(make_backup_bytes(), "203.0.113.13")
        self.assertEqual(st2, 201)
        clock.advance(600.5)
        self.assertEqual(await svc.purge_expired(), 1)
        st_exp, _ = await svc.download(json.dumps({"code": up2["code"]}).encode("utf-8"), "198.51.100.13")
        self.assertEqual(st_exp, 404)

    def test_sanitize_whitelist_rejects_bad_and_strips_extra_fields(self) -> None:
        with self.assertRaises(SyncValidationError):
            sanitize_backup_payload(b"{not-json")
        with self.assertRaises(SyncValidationError):
            sanitize_backup_payload(json.dumps({"app": "other", "records": {}}).encode("utf-8"))
        with self.assertRaises(SyncValidationError) as ctx_big:
            sanitize_backup_payload(b"x" * (512 * 1024 + 1))
        self.assertEqual(ctx_big.exception.status_code, 413)

        # Incompressible payload exceeding compressed size limit raises 413
        rnd_blob = os.urandom(3000).hex()
        with self.assertRaises(SyncValidationError) as ctx_comp:
            sanitize_backup_payload(
                make_backup_bytes(
                    customNotes={
                        "ch0-s1": {
                            "sectionId": "ch0-s1",
                            "title": "t",
                            "overview": rnd_blob,
                            "points": [],
                        }
                    }
                ),
                max_compressed_bytes=1024,
            )
        self.assertEqual(ctx_comp.exception.status_code, 413)

        # Valid backup with unknown injected fields should strip unknown keys cleanly
        raw_extra = make_backup_bytes(
            injectedScript="<script>alert(1)</script>",
            records={
                "q1": {
                    "questionId": "q1",
                    "attempts": 1,
                    "correctCount": 1,
                    "wrongCount": 0,
                    "consecutiveCorrect": 1,
                    "inWrongBook": False,
                    "bookmarked": False,
                    "ebbinghausStage": 2,
                    "nextReviewAt": None,
                    "lastAttemptAt": 100,
                    "lastCorrectAt": 100,
                    "lastWrongAt": None,
                    "lastResult": "correct",
                    "evilKey": "should-be-stripped",
                },
                "q2": {
                    "questionId": "q2",
                    "attempts": 1,
                    "correctCount": 0,
                    "wrongCount": 1,
                    "consecutiveCorrect": 0,
                    "inWrongBook": True,
                    "bookmarked": False,
                    "ebbinghausStage": 0,
                    "nextReviewAt": 500,
                    "lastAttemptAt": 200,
                    "lastCorrectAt": None,
                    "lastWrongAt": 200,
                    "lastResult": "wrong",
                },
            },
        )
        import gzip

        gz, _ = sanitize_backup_payload(raw_extra)
        clean = json.loads(gzip.decompress(gz).decode("utf-8"))
        self.assertNotIn("injectedScript", clean)
        self.assertNotIn("evilKey", clean["records"]["q1"])
        self.assertEqual(clean["records"]["q1"]["lastCorrectAt"], 100)
        self.assertIsNone(clean["records"]["q2"]["lastCorrectAt"])

    async def test_unique_codes_and_upload_anti_abuse_limits(self) -> None:
        clock = FakeClock()
        svc = self._service(clock)
        codes: set[str] = set()

        # Upload across distinct IPs produces unique non-weak 6-digit codes
        for i in range(20):
            st, up = await svc.upload(make_backup_bytes(), f"10.0.0.{i + 1}")
            self.assertEqual(st, 201)
            self.assertNotIn(up["code"], codes)
            codes.add(up["code"])

        # Same IP upload anti-abuse: 5s min interval -> max 2 active slots -> 3/min limit
        st1, up1 = await svc.upload(make_backup_bytes(), "192.0.2.50")
        self.assertEqual(st1, 201)

        # Immediate repeat (<5s) rejected with 429
        st_cd, _ = await svc.upload(make_backup_bytes(), "192.0.2.50")
        self.assertEqual(st_cd, 429)

        clock.advance(6.0)
        st2, up2 = await svc.upload(make_backup_bytes(), "192.0.2.50")
        self.assertEqual(st2, 201)

        # 3rd active slot from same IP blocked because max_active_slots_per_ip=2
        clock.advance(6.0)
        st_cap, cap_err = await svc.upload(make_backup_bytes(), "192.0.2.50")
        self.assertEqual(st_cap, 429)
        self.assertEqual(cap_err["error"], "rate_limited")

        # Consume both slots so active slots drops to 0, then verify 3/min still stops 4th upload
        await svc.download(json.dumps({"code": up1["code"]}).encode("utf-8"), "198.51.100.1")
        await svc.download(json.dumps({"code": up2["code"]}).encode("utf-8"), "198.51.100.1")

        clock.advance(6.0)
        st3, _ = await svc.upload(make_backup_bytes(), "192.0.2.50")
        self.assertEqual(st3, 201)

        clock.advance(6.0)
        st4, _ = await svc.upload(make_backup_bytes(), "192.0.2.50")
        self.assertEqual(st4, 429)

    async def test_download_exponential_lockout_and_reset_on_hit(self) -> None:
        clock = FakeClock()
        svc = self._service(clock, download_limit_per_min=50)
        miss_body = json.dumps({"code": "938172"}).encode("utf-8")

        # 3 misses -> 404; 4th miss triggers 30s lockout
        for expected in (404, 404, 404, 429):
            st, res = await svc.download(miss_body, "198.51.100.77")
            self.assertEqual(st, expected)
            if st == 429:
                self.assertEqual(res["retryAfterSec"], 30)

        # During 30s lockout even valid queries are rejected with 429
        st_locked, _ = await svc.download(miss_body, "198.51.100.77")
        self.assertEqual(st_locked, 429)

        # Advance 31s -> fail 5 unlocks only temporarily until fail 6 -> 180s lockout
        clock.advance(31.0)
        st5, _ = await svc.download(miss_body, "198.51.100.77")
        self.assertEqual(st5, 429)  # fails=5 -> 30s lock
        clock.advance(31.0)
        st6, res6 = await svc.download(miss_body, "198.51.100.77")
        self.assertEqual(st6, 429)
        self.assertEqual(res6["retryAfterSec"], 180)

        # A valid hit from that IP after lockout expires resets fail counter
        clock.advance(181.0)
        _, up = await svc.upload(make_backup_bytes(), "203.0.113.88")
        st_hit, _ = await svc.download(json.dumps({"code": up["code"]}).encode("utf-8"), "198.51.100.77")
        self.assertEqual(st_hit, 200)
        # Next miss starts cleanly at 404 (not immediate 900s lockout)
        st_after, _ = await svc.download(miss_body, "198.51.100.77")
        self.assertEqual(st_after, 404)

    async def test_global_spray_shield_and_circuit_breaker(self) -> None:
        clock = FakeClock()
        svc = self._service(
            clock,
            global_spray_warn_misses_per_min=5,
            global_spray_halt_misses_per_min=10,
        )
        miss_body = json.dumps({"code": "719283"}).encode("utf-8")

        # 5 misses from 5 distinct IPs trip strict shield threshold
        for i in range(5):
            st, _ = await svc.download(miss_body, f"198.51.101.{i + 1}")
            self.assertEqual(st, 404)

        # New IP under strict shield gets locked on 2nd miss (instead of 4th)
        st_s1, _ = await svc.download(miss_body, "198.51.102.1")
        self.assertEqual(st_s1, 404)
        st_s2, res_s2 = await svc.download(miss_body, "198.51.102.1")
        self.assertEqual(st_s2, 429)
        self.assertEqual(res_s2["retryAfterSec"], 120)

        # Push global misses past 10 -> circuit breaker 503 for downloads
        for i in range(4):
            await svc.download(miss_body, f"198.51.103.{i + 1}")
        st_halt, res_halt = await svc.download(miss_body, "198.51.104.99")
        self.assertEqual(st_halt, 503)
        self.assertEqual(res_halt["error"], "service_busy")

    async def test_global_slot_and_byte_budget_admission(self) -> None:
        clock = FakeClock()
        svc = self._service(clock, max_active_slots=2)
        st1, _ = await svc.upload(make_backup_bytes(), "10.1.0.1")
        st2, _ = await svc.upload(make_backup_bytes(), "10.1.0.2")
        st3, res3 = await svc.upload(make_backup_bytes(), "10.1.0.3")
        self.assertEqual((st1, st2, st3), (201, 201, 503))
        self.assertEqual(res3["error"], "service_busy")

    def test_weak_code_filter(self) -> None:
        for bad in ("000000", "999999", "123456", "654321", "012345", "345678"):
            self.assertTrue(is_weak_sync_code(bad))
        self.assertFalse(is_weak_sync_code("482915"))
        for _ in range(30):
            self.assertFalse(is_weak_sync_code(generate_candidate_code()))


if __name__ == "__main__":
    unittest.main()
