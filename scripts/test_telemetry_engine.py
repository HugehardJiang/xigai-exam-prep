"""Unit & HTTP integration tests for deploy/telemetry_engine.py and serve.py."""

from __future__ import annotations

import asyncio
import gzip
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "deploy"))

import telemetry_engine as te  # noqa: E402
from serve import AsyncHttpServer, load_static_assets  # noqa: E402


def make_meta(
    qid: str = "q-single-1",
    q_type: str = "single",
    answer_keys: tuple[str, ...] = ("B",),
    option_keys: tuple[str, ...] = ("A", "B", "C", "D"),
    rt_floor_ms: int = 1600,
) -> te.QuestionMeta:
    return te.QuestionMeta(
        id=qid,
        q_type=q_type,
        answer_keys=frozenset(answer_keys),
        option_keys=option_keys,
        text_len=45,
        rt_floor_ms=rt_floor_ms,
        expected_normal_rt_ms=5500.0,
    )


class PsychometricFilterTests(unittest.TestCase):
    def test_valid_cold_exposure_accepted_and_regraded(self) -> None:
        meta = make_meta()
        q_state = te.empty_question_state(meta)
        sess = {"theta": 0.0, "window": []}

        d1 = te.evaluate_event_in_session(
            meta=meta,
            selected=["B"],
            duration_ms=4800,
            attempt_number=1,
            source="practice",
            tab_hidden=False,
            already_seen=False,
            q_state=q_state,
            session_state=sess,
        )
        self.assertTrue(d1.accepted)
        self.assertTrue(d1.is_correct)
        self.assertAlmostEqual(d1.weight, 1.0)
        self.assertEqual(d1.winsorized_rt_ms, 4800)

        # Tab hidden still counts accuracy but winsorizes RT out of avgSec
        d2 = te.evaluate_event_in_session(
            meta=meta,
            selected=["C"],
            duration_ms=190000,
            attempt_number=1,
            source="exam",
            tab_hidden=True,
            already_seen=False,
            q_state=q_state,
            session_state=sess,
        )
        self.assertTrue(d2.accepted)
        self.assertFalse(d2.is_correct)
        self.assertIsNone(d2.winsorized_rt_ms)

    def test_rejects_rapid_guess_rapid_memorize_and_repeat_exposure(self) -> None:
        meta = make_meta(rt_floor_ms=1800)
        q_state = te.empty_question_state(meta)
        sess = {"theta": 0.0, "window": []}

        # Rapid guess (wrong + fast)
        d_guess = te.evaluate_event_in_session(
            meta, ["A"], 500, 1, "practice", False, False, q_state, sess
        )
        self.assertFalse(d_guess.accepted)
        self.assertEqual(d_guess.reason, "rapid_guess")

        # Rapid memorize (right + fast)
        d_mem = te.evaluate_event_in_session(
            meta, ["B"], 600, 1, "practice", False, False, q_state, sess
        )
        self.assertFalse(d_mem.accepted)
        self.assertEqual(d_mem.reason, "rapid_memorize")

        # Non-first attempt / wrong_book source
        d_wb = te.evaluate_event_in_session(
            meta, ["B"], 5000, 1, "wrong_book", False, False, q_state, sess
        )
        self.assertEqual(d_wb.reason, "non_first_attempt")

        d_repeat = te.evaluate_event_in_session(
            meta, ["B"], 5000, 1, "practice", False, True, q_state, sess
        )
        self.assertEqual(d_repeat.reason, "repeat_exposure")

    def test_rejects_straightlining_all_wrong_careless_and_rote_memorizer(self) -> None:
        # 1. Straightlining (6 consecutive 'A' answers at normal duration)
        sess_sl: dict = {"theta": 0.0, "window": []}
        for i in range(6):
            m = make_meta(qid=f"q-{i}", answer_keys=("C",))
            q_st = te.empty_question_state(m)
            dec = te.evaluate_event_in_session(
                m, ["A"], 4500, 1, "practice", False, False, q_st, sess_sl
            )
            if i < 5:
                self.assertTrue(dec.accepted)
            else:
                self.assertFalse(dec.accepted)
                self.assertEqual(dec.reason, "straightlining")

        # 2. All-wrong outlier (>=8 diverse wrong answers)
        sess_aw: dict = {"theta": 0.0, "window": []}
        opts = ["A", "B", "C", "D"]
        for i in range(8):
            wrong_pick = opts[i % 4]
            correct_key = opts[(i + 1) % 4]
            m = make_meta(qid=f"q-aw-{i}", answer_keys=(correct_key,))
            q_st = te.empty_question_state(m)
            dec = te.evaluate_event_in_session(
                m, [wrong_pick], 4200, 1, "practice", False, False, q_st, sess_aw
            )
            if i == 7:
                self.assertFalse(dec.accepted)
                self.assertEqual(dec.reason, "all_wrong_outlier")

        # 3. Rote memorizer (>=12 answers, >=96% accuracy, mean rt_ratio < 0.55)
        sess_rm: dict = {"theta": 0.0, "window": []}
        for i in range(12):
            m = make_meta(qid=f"q-rm-{i}", answer_keys=(opts[i % 4],), rt_floor_ms=1600)
            q_st = te.empty_question_state(m)
            # 1850ms passes 1600ms floor, but ratio = 1850 / 5500 = 0.336 < 0.55
            dec = te.evaluate_event_in_session(
                m, [opts[i % 4]], 1850, 1, "practice", False, False, q_st, sess_rm
            )
            if i == 11:
                self.assertFalse(dec.accepted)
                self.assertEqual(dec.reason, "rote_memorizer")

    def test_elo_weighting_and_bayesian_shrinkage_with_multiple_trap(self) -> None:
        # Extreme outlier ability theta=3.2 gets heavily down-weighted (exp(-1.7^2/2.88) ~ 0.367)
        w32 = te.compute_elo_ability_weight(3.2)
        self.assertGreater(w32, 0.3)
        self.assertLess(w32, 0.4)
        self.assertEqual(te.compute_elo_ability_weight(1.1), 1.0)

        m_multi = make_meta(
            qid="q-multi-1",
            q_type="multiple",
            answer_keys=("A", "B", "D"),
            option_keys=("A", "B", "C", "D"),
            rt_floor_ms=2200,
        )
        q_st = te.empty_question_state(m_multi)

        # Before min_samples=5, returns None
        for i in range(4):
            dec = te.evaluate_event_in_session(
                m_multi, ["A", "B"], 6000, 1, "practice", False, False, q_st, {"theta": 0.0, "window": []}
            )
            self.assertTrue(dec.accepted)
            te.apply_accepted_to_question(m_multi, ["A", "B"], dec, q_st)
        self.assertIsNone(te.build_public_question_stat(m_multi, q_st, min_samples=5))

        # 5th valid response misses D again -> published with topTrap kind='missed', key='D'
        dec5 = te.evaluate_event_in_session(
            m_multi, ["A", "B"], 6200, 1, "practice", False, False, q_st, {"theta": 0.0, "window": []}
        )
        te.apply_accepted_to_question(m_multi, ["A", "B"], dec5, q_st)
        pub = te.build_public_question_stat(m_multi, q_st, min_samples=5)
        self.assertIsNotNone(pub)
        assert pub is not None
        self.assertEqual(pub["topTrap"]["kind"], "missed")
        self.assertEqual(pub["topTrap"]["key"], "D")
        self.assertEqual(pub["topTrap"]["pct"], 100)
        # Bayesian smoothed accuracy for 0/5 with prior (0.52, m=4) -> round(2.08/9*100) = 23
        self.assertEqual(pub["accuracy"], 23)


class Resp2ProtocolTests(unittest.TestCase):
    def test_resp2_encode_decode_roundtrip(self) -> None:
        encoded = te.encode_resp2("HSET", "xg:q:all", "q1", '{"n":1}')
        self.assertIn(b"*4\r\n$4\r\nHSET\r\n", encoded)

        async def parse() -> list[str]:
            reader = asyncio.StreamReader()
            reader.feed_data(b"*2\r\n$3\r\nfoo\r\n$-1\r\n")
            reader.feed_eof()
            return await te.read_resp2(reader)

        res = asyncio.run(parse())
        self.assertEqual(res, ["foo", None])


class TelemetryHttpEndToEndTests(unittest.TestCase):
    def test_http_ingest_regrade_snapshot_and_admin_summary(self) -> None:
        catalog = te.load_question_catalog(ROOT / "src" / "data" / "questions.json")
        sample_qid = next(iter(catalog.keys()))
        meta = catalog[sample_qid]
        correct_key = next(iter(meta.answer_keys))
        wrong_key = next(k for k in meta.option_keys if k not in meta.answer_keys)

        async def run_test() -> None:
            cfg = te.TelemetryConfig(
                enabled=True,
                admin_token="secret-test-token",
                allowed_origins=("https://my.buugoo.com",),
                min_samples=3,
            )
            svc = te.TelemetryService(cfg, catalog)
            await svc.start()
            try:
                assets, health_entry = load_static_assets(ROOT / "dist", "v2.1.0-test")
                srv = AsyncHttpServer(assets, health_entry, telemetry=svc, app_version="v2.1.0-test")
                server = await asyncio.start_server(srv.handle_client, host="127.0.0.1", port=0)
                port = server.sockets[0].getsockname()[1]

                async def http_req(
                    method: str,
                    path: str,
                    body: bytes = b"",
                    headers: dict[str, str] | None = None,
                ) -> tuple[int, dict[str, str], bytes]:
                    reader, writer = await asyncio.open_connection("127.0.0.1", port)
                    hdrs = {"Host": f"127.0.0.1:{port}", "Connection": "close"}
                    if headers:
                        hdrs.update(headers)
                    if body:
                        hdrs["Content-Length"] = str(len(body))
                    raw_req = (
                        f"{method} {path} HTTP/1.1\r\n"
                        + "".join(f"{k}: {v}\r\n" for k, v in hdrs.items())
                        + "\r\n"
                    ).encode("ascii") + body
                    writer.write(raw_req)
                    await writer.drain()
                    raw_res = await reader.read()
                    writer.close()
                    await writer.wait_closed()
                    head_b, resp_body = raw_res.split(b"\r\n\r\n", 1)
                    lines = head_b.decode("latin-1").split("\r\n")
                    status = int(lines[0].split(" ")[1])
                    resp_hdrs = {}
                    for ln in lines[1:]:
                        if ":" in ln:
                            k, v = ln.split(":", 1)
                            resp_hdrs[k.strip().lower()] = v.strip()
                    return status, resp_hdrs, resp_body

                # Send 4 distinct users: 2 wrong, 2 right, plus 1 rapid bot that should be rejected
                for idx, (cid, key, dur) in enumerate([
                    ("user-alpha-001", correct_key, 5200),
                    ("user-bravo-002", wrong_key, 6100),
                    ("user-charlie-03", wrong_key, 5900),
                    ("user-delta-004", correct_key, 7200),
                    ("user-bot-00005", wrong_key, 250),
                ]):
                    payload = json.dumps({
                        "clientId": cid,
                        "events": [{
                            "questionId": sample_qid,
                            "selected": [key],
                            "durationMs": dur,
                            "attemptNumber": 1,
                            "source": "practice",
                        }],
                    }).encode("utf-8")
                    st, _, _ = await http_req(
                        "POST",
                        "/api/telemetry/events",
                        body=payload,
                        headers={"Content-Type": "application/json", "Origin": "https://my.buugoo.com"},
                    )
                    self.assertEqual(st, 202)

                # Reject disallowed CORS origin
                st_bad_cors, _, _ = await http_req(
                    "GET",
                    "/api/telemetry/stats",
                    headers={"Origin": "https://evil.example.com"},
                )
                self.assertEqual(st_bad_cors, 403)

                await svc.flush_ingest_once()
                await svc.force_rebuild_snapshot()

                st_stats, hdr_stats, body_stats = await http_req(
                    "GET",
                    "/api/telemetry/stats",
                    headers={"Accept-Encoding": "gzip"},
                )
                self.assertEqual(st_stats, 200)
                if hdr_stats.get("content-encoding") == "gzip":
                    body_stats = gzip.decompress(body_stats)
                stats_json = json.loads(body_stats.decode("utf-8"))
                self.assertIn(sample_qid, stats_json["questions"])
                qstat = stats_json["questions"][sample_qid]
                self.assertEqual(qstat["n"], 4)
                self.assertEqual(qstat["topTrap"]["key"], wrong_key)
                self.assertEqual(qstat["topTrap"]["pct"], 50)

                # ETag 304
                st_304, _, _ = await http_req(
                    "GET",
                    "/api/telemetry/stats",
                    headers={"If-None-Match": hdr_stats["etag"]},
                )
                self.assertEqual(st_304, 304)

                # Admin summary token check
                st_unauth, _, _ = await http_req("GET", "/api/telemetry/summary")
                self.assertEqual(st_unauth, 403)
                st_auth, _, body_sum = await http_req(
                    "GET",
                    "/api/telemetry/summary",
                    headers={"Authorization": "Bearer secret-test-token"},
                )
                self.assertEqual(st_auth, 200)
                sum_json = json.loads(body_sum.decode("utf-8"))
                self.assertEqual(sum_json["rejections"].get("rapid_guess"), 1)

                server.close()
                await server.wait_closed()
            finally:
                await svc.stop()

        asyncio.run(run_test())


class TelemetrySetupAndCliTests(unittest.TestCase):
    def test_setup_wizard_hard_lock_and_ssh_cli_checker(self) -> None:
        async def start_mock_redis() -> tuple[asyncio.base_events.Server, int]:
            async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
                try:
                    while not reader.at_eof():
                        cmd = await te.read_resp2(reader)
                        if not isinstance(cmd, list) or not cmd:
                            break
                        op = str(cmd[0]).upper()
                        if op == "PING":
                            writer.write(b"+PONG\r\n")
                        elif op in ("AUTH", "SELECT", "SET"):
                            writer.write(b"+OK\r\n")
                        elif op in ("HVALS", "SMEMBERS", "HGETALL"):
                            writer.write(b"*0\r\n")
                        elif op in ("GET", "HGET"):
                            writer.write(b"$-1\r\n")
                        else:
                            writer.write(b":1\r\n")
                        await writer.drain()
                except Exception:
                    pass
                finally:
                    writer.close()

            srv = await asyncio.start_server(handle, host="127.0.0.1", port=0)
            return srv, srv.sockets[0].getsockname()[1]

        async def run_flow() -> None:
            mock_redis, redis_port = await start_mock_redis()
            with tempfile.TemporaryDirectory() as td:
                td_path = Path(td)
                env_file = td_path / "telemetry.env"
                assets, health_entry = load_static_assets(ROOT / "dist", "2.1.0-test")
                srv = AsyncHttpServer(
                    assets,
                    health_entry,
                    telemetry=None,
                    app_version="2.1.0-test",
                    env_path=env_file,
                    serve_dir=ROOT / "dist",
                    questions_file=ROOT / "src" / "data" / "questions.json",
                )
                http_srv = await asyncio.start_server(srv.handle_client, host="127.0.0.1", port=0)
                port = http_srv.sockets[0].getsockname()[1]

                async def http_req(
                    method: str,
                    path: str,
                    body: bytes = b"",
                    headers: dict[str, str] | None = None,
                ) -> tuple[int, dict[str, str], bytes]:
                    r, w = await asyncio.open_connection("127.0.0.1", port)
                    hdrs = {"Host": f"127.0.0.1:{port}", "Connection": "close"}
                    if headers:
                        hdrs.update(headers)
                    if body:
                        hdrs["Content-Length"] = str(len(body))
                    raw_req = (
                        f"{method} {path} HTTP/1.1\r\n"
                        + "".join(f"{k}: {v}\r\n" for k, v in hdrs.items())
                        + "\r\n"
                    ).encode("ascii") + body
                    w.write(raw_req)
                    await w.drain()
                    raw_res = await r.read()
                    w.close()
                    await w.wait_closed()
                    head_b, resp_b = raw_res.split(b"\r\n\r\n", 1)
                    lines = head_b.decode("latin-1").split("\r\n")
                    st = int(lines[0].split(" ")[1])
                    rh = {
                        ln.split(":", 1)[0].strip().lower(): ln.split(":", 1)[1].strip()
                        for ln in lines[1:]
                        if ":" in ln
                    }
                    return st, rh, resp_b

                try:
                    # 1. Unlocked /stats indicates needsSetup=True and no-store
                    st, rh, b = await http_req("GET", "/api/telemetry/stats")
                    self.assertEqual(st, 200)
                    self.assertEqual(rh.get("cache-control"), "no-store")
                    self.assertTrue(json.loads(b.decode("utf-8")).get("needsSetup"))

                    # 2. Setup test with bad Redis port fails cleanly
                    bad_cfg = json.dumps({
                        "redisHost": "127.0.0.1",
                        "redisPort": 1,
                        "redisPassword": "",
                        "redisDb": 0,
                        "mysqlEnabled": False,
                    }).encode("utf-8")
                    st_t, _, b_t = await http_req("POST", "/api/telemetry/setup/test", bad_cfg)
                    self.assertEqual(st_t, 200)
                    self.assertFalse(json.loads(b_t.decode("utf-8"))["ok"])

                    # 3. Setup apply against mock Redis succeeds, writes locked 0600 file, and locks endpoint
                    good_cfg = json.dumps({
                        "redisHost": "127.0.0.1",
                        "redisPort": redis_port,
                        "redisPassword": "super-secret-redis-pw",
                        "redisDb": 0,
                        "mysqlEnabled": False,
                        "allowedOrigins": "https://my.buugoo.com",
                        "minSamples": 5,
                        "workers": 4,
                    }).encode("utf-8")
                    st_a, _, b_a = await http_req("POST", "/api/telemetry/setup/apply", good_cfg)
                    self.assertEqual(st_a, 200)
                    res_a = json.loads(b_a.decode("utf-8"))
                    self.assertTrue(res_a["ok"])
                    self.assertTrue(res_a["locked"])
                    self.assertEqual(len(res_a["adminToken"]), 32)
                    self.assertTrue(env_file.is_file())
                    if os.name != "nt":
                        mode = stat.S_IMODE(env_file.stat().st_mode)
                        self.assertEqual(mode, 0o600)

                    # 4. Subsequent setup calls MUST be 404 (permanently locked from web)
                    st_locked_test, _, _ = await http_req("POST", "/api/telemetry/setup/test", good_cfg)
                    self.assertEqual(st_locked_test, 404)
                    st_locked_apply, _, _ = await http_req("POST", "/api/telemetry/setup/apply", good_cfg)
                    self.assertEqual(st_locked_apply, 404)

                    # 5. /stats now returns cacheable active stats without needsSetup
                    st_after, rh_after, b_after = await http_req("GET", "/api/telemetry/stats")
                    self.assertEqual(st_after, 200)
                    self.assertIn("max-age=15", rh_after.get("cache-control", ""))
                    self.assertNotIn("needsSetup", json.loads(b_after.decode("utf-8")))

                    # 6. SSH CLI checker passes cleanly against mock Redis and never prints raw password
                    code, rep = await te.run_cli_status_check(env_file, port)
                    self.assertEqual(code, 0)
                    self.assertTrue(rep["redis"]["ok"])
                    self.assertNotIn("super-secret-redis-pw", json.dumps(rep))

                    # 7. SSH CLI checker fails with exit code 1 when Redis port is unreachable
                    bad_env = td_path / "bad.env"
                    bad_env.write_text("TELEMETRY_ENABLED=1\nTELEMETRY_SETUP_LOCKED=1\nREDIS_HOST=127.0.0.1\nREDIS_PORT=1\n", encoding="utf-8")
                    bad_code, _ = await te.run_cli_status_check(bad_env, None)
                    self.assertEqual(bad_code, 1)
                finally:
                    http_srv.close()
                    await http_srv.wait_closed()
                    if srv.telemetry is not None:
                        await srv.telemetry.stop()
                    mock_redis.close()
                    await mock_redis.wait_closed()
                    for k in (
                        "TELEMETRY_ENABLED",
                        "TELEMETRY_SETUP_LOCKED",
                        "REDIS_HOST",
                        "REDIS_PORT",
                        "REDIS_PASSWORD",
                        "MYSQL_HOST",
                        "TELEMETRY_ADMIN_TOKEN",
                        "TELEMETRY_SALT",
                    ):
                        os.environ.pop(k, None)

        asyncio.run(run_flow())

    def test_resolve_path_and_migrate_legacy_release_env(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            install_dir = Path(td) / "xigai-exam-prep"
            release_dist = install_dir / "releases" / "v2.1.0" / "dist"
            release_dist.mkdir(parents=True, exist_ok=True)
            legacy_env = install_dir / "releases" / "v2.1.0" / "telemetry.env"
            legacy_env.write_text(
                "TELEMETRY_ENABLED=1\nTELEMETRY_SETUP_LOCKED=1\nREDIS_HOST=127.0.0.1\nREDIS_PORT=1\n",
                encoding="utf-8",
            )

            resolved = te.resolve_telemetry_env_path(release_dist)
            self.assertEqual(resolved.resolve(), (install_dir / "telemetry.env").resolve())

            migrated_from = te.migrate_legacy_release_env(resolved)
            self.assertIsNotNone(migrated_from)
            self.assertTrue(resolved.is_file())
            self.assertFalse(legacy_env.exists())
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(resolved.stat().st_mode), 0o600)

            # Second call is a safe no-op
            self.assertIsNone(te.migrate_legacy_release_env(resolved))

            # Verify explicit TELEMETRY_ENV_FILE overrides default resolution
            custom = Path(td) / "custom.env"
            os.environ["TELEMETRY_ENV_FILE"] = str(custom)
            try:
                self.assertEqual(te.resolve_telemetry_env_path(release_dist), custom)
            finally:
                os.environ.pop("TELEMETRY_ENV_FILE", None)

    def test_loads_vault_telemetry_catalog_and_tracks_stats(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            data_dir = Path(td)
            q_file = data_dir / "questions.json"
            q_file.write_text(
                json.dumps(
                    {
                        "questions": [
                            {
                                "id": "q-base-1",
                                "type": "single",
                                "stem": "Base stem",
                                "options": [
                                    {"key": "A", "text": "a"},
                                    {"key": "B", "text": "b"},
                                ],
                                "answer": ["A"],
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            v_file = data_dir / "vault_telemetry_catalog.json"
            v_file.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "questions": [
                            {
                                "id": "vault-pred-001",
                                "type": "multiple",
                                "optionKeys": ["A", "B", "C", "D"],
                                "answer": ["A", "B"],
                                "textLen": 52,
                            },
                            {
                                "id": "vault-sprint-001",
                                "type": "single",
                                "optionKeys": ["A", "B", "C", "D"],
                                "answer": ["C"],
                                "textLen": 60,
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )

            catalog = te.load_question_catalog(q_file)
            self.assertIn("q-base-1", catalog)
            self.assertIn("vault-pred-001", catalog)
            self.assertIn("vault-sprint-001", catalog)

            cfg = te.TelemetryConfig(
                enabled=True,
                salt="test-salt",
                min_samples=1,
                redis_host="",
                mysql_host="",
            )
            svc = te.TelemetryService(cfg, catalog)
            accepted = svc.enqueue_batch(
                "client-vault-1",
                [
                    {
                        "questionId": "vault-pred-001",
                        "selected": ["A", "B"],
                        "durationMs": 5500,
                        "attemptNumber": 1,
                        "source": "practice",
                    },
                    {
                        "questionId": "vault-sprint-001",
                        "selected": ["A"],
                        "durationMs": 5200,
                        "attemptNumber": 1,
                        "source": "practice",
                    },
                ],
                "127.0.0.1",
            )
            self.assertEqual(accepted, 2)
            asyncio.run(svc.flush_ingest_once())
            asyncio.run(svc.force_rebuild_snapshot())

            stats_payload = json.loads(svc.stats_raw.decode("utf-8"))
            self.assertIn("vault-pred-001", stats_payload["questions"])
            self.assertIn("vault-sprint-001", stats_payload["questions"])
            self.assertEqual(stats_payload["questions"]["vault-pred-001"]["n"], 1)
            self.assertEqual(stats_payload["questions"]["vault-sprint-001"]["topTrap"]["key"], "A")
            self.assertEqual(stats_payload["questions"]["vault-sprint-001"]["topTrap"]["kind"], "wrong")


class QuestionValueAndVoteTests(unittest.TestCase):
    def test_vote_cleaning_unseen_idempotent_rage_debias_and_spammer(self) -> None:
        meta = make_meta(qid="q-v1", rt_floor_ms=1600)
        q_state = te.empty_question_state(meta)

        # Unseen with rapid/no duration -> rejected as vote_unseen
        sess = {"theta": 0.0, "window": []}
        d_unseen = te.evaluate_vote_in_session(meta, "trash", False, None, 400, "none", sess)
        self.assertFalse(d_unseen.accepted)
        self.assertEqual(d_unseen.reason, "vote_unseen")

        # Rage-trashing: wrong answer + average ability vs correct answer + trash
        sess_wrong = {"theta": -0.2, "window": [["A", 0, 0.5, 1]]}
        d_rage = te.evaluate_vote_in_session(meta, "trash", True, False, 3000, "none", sess_wrong)
        self.assertTrue(d_rage.accepted)
        self.assertLess(d_rage.next_weight, 0.4)

        sess_fair = {"theta": 1.2, "window": [["B", 1, 1.0, 1], ["B", 1, 1.0, 1], ["B", 1, 1.0, 1], ["B", 1, 1.0, 1], ["B", 1, 1.0, 1]]}
        d_fair_trash = te.evaluate_vote_in_session(meta, "trash", True, True, 6000, "none", sess_fair)
        self.assertTrue(d_fair_trash.accepted)
        self.assertGreater(d_fair_trash.next_weight, 1.0)

        # Idempotent duplicate vote rejected
        d_dup = te.evaluate_vote_in_session(meta, "trash", True, True, 6000, "trash", sess_fair)
        self.assertFalse(d_dup.accepted)
        self.assertEqual(d_dup.reason, "vote_no_change")

        # Apply vote -> switch -> cancel maintains exact accounting
        te.apply_vote_to_question(q_state, "none", 0.0, "trash", d_fair_trash.next_weight)
        self.assertEqual(q_state["trash_raw"], 1)
        te.apply_vote_to_question(q_state, "trash", d_fair_trash.next_weight, "gem", 0.9)
        self.assertEqual(q_state["trash_raw"], 0)
        self.assertAlmostEqual(q_state["trash_eff"], 0.0, places=3)
        self.assertEqual(q_state["gem_raw"], 1)
        self.assertAlmostEqual(q_state["gem_eff"], 0.9, places=3)
        te.apply_vote_to_question(q_state, "gem", 0.9, "none", 0.0)
        self.assertEqual(q_state["gem_raw"], 0)
        self.assertAlmostEqual(q_state["gem_eff"], 0.0, places=3)

        # Polarity spammer blocked after 12 unanimous trash votes
        spam_sess: dict = {"theta": 0.0, "window": [], "vote_hist": ["t"] * 12}
        d_spam = te.evaluate_vote_in_session(meta, "trash", True, True, 5000, "none", spam_sess)
        self.assertFalse(d_spam.accepted)
        self.assertEqual(d_spam.reason, "vote_low_trust")

    def test_composite_value_cold_start_tiers_and_http_vote_endpoint(self) -> None:
        meta = make_meta(qid="q-gem-1")
        meta_trash = make_meta(qid="q-trash-1")
        catalog = {"q-gem-1": meta, "q-trash-1": meta_trash}

        # Cold-start: 4 answers (>= min_samples=2, < value_min_answers=10) -> stat exists without valueTier
        q_cold = te.empty_question_state(meta)
        q_cold["n_raw"] = 4
        q_cold["n_eff"] = 4.0
        q_cold["correct_eff"] = 3.0
        cold_stat = te.build_public_question_stat(meta, q_cold, min_samples=2, value_min_answers=10, value_min_votes=5)
        self.assertIsNotNone(cold_stat)
        assert cold_stat is not None
        self.assertNotIn("valueTier", cold_stat)
        self.assertNotIn("valueScore", cold_stat)

        # High discrimination + gem consensus -> gem tier
        q_gem = te.empty_question_state(meta)
        q_gem.update(
            {
                "n_raw": 12,
                "n_eff": 12.0,
                "correct_eff": 7.0,
                "theta_c_sum": 9.0,
                "theta_c_n": 7.0,
                "theta_w_sum": -4.5,
                "theta_w_n": 5.0,
                "gem_raw": 5,
                "gem_eff": 4.8,
                "trash_raw": 0,
                "trash_eff": 0.0,
            }
        )
        stat_gem = te.build_public_question_stat(meta, q_gem, min_samples=5, value_min_answers=10, value_min_votes=5)
        assert stat_gem is not None
        self.assertEqual(stat_gem["valueTier"], "gem")
        self.assertGreaterEqual(stat_gem["valueScore"], 76)

        # High discrimination + optimal difficulty + trap -> auto-promoted to 'gem' even with 0 votes
        q_auto_gem = te.empty_question_state(meta)
        q_auto_gem.update(
            {
                "n_raw": 14,
                "n_eff": 14.0,
                "correct_eff": 8.0,
                "theta_c_sum": 11.0,
                "theta_c_n": 8.0,
                "theta_w_sum": -6.0,
                "theta_w_n": 6.0,
                "wrong_counts": {"A": 4.0},
                "gem_raw": 0,
                "gem_eff": 0.0,
                "trash_raw": 0,
                "trash_eff": 0.0,
            }
        )
        stat_auto_gem = te.build_public_question_stat(meta, q_auto_gem, min_samples=5, value_min_answers=10, value_min_votes=5)
        assert stat_auto_gem is not None
        self.assertEqual(stat_auto_gem["valueTier"], "gem")
        self.assertEqual(stat_auto_gem["valueReason"], "high_disc")

        # Anti-negativity-bias: 100 attempts with 4 trash votes (0 gem) must NOT falsely downgrade to 'low'
        q_vocal_minority = te.empty_question_state(meta)
        q_vocal_minority.update(
            {
                "n_raw": 100,
                "n_eff": 100.0,
                "correct_eff": 65.0,
                "theta_c_sum": 32.0,
                "theta_c_n": 65.0,
                "theta_w_sum": -10.0,
                "theta_w_n": 35.0,
                "gem_raw": 0,
                "gem_eff": 0.0,
                "trash_raw": 4,
                "trash_eff": 4.0,
            }
        )
        stat_vm = te.build_public_question_stat(meta, q_vocal_minority, min_samples=5, value_min_answers=10, value_min_votes=5)
        assert stat_vm is not None
        self.assertNotEqual(stat_vm["valueTier"], "low")
        self.assertGreaterEqual(stat_vm["valueScore"], 60)

        # Consensus trash (>=22% exposed users) -> low tier
        q_trash = te.empty_question_state(meta_trash)
        q_trash.update(
            {
                "n_raw": 12,
                "n_eff": 12.0,
                "correct_eff": 4.0,
                "theta_c_sum": -2.0,
                "theta_c_n": 4.0,
                "theta_w_sum": 4.0,
                "theta_w_n": 8.0,
                "gem_raw": 0,
                "gem_eff": 0.0,
                "trash_raw": 5,
                "trash_eff": 4.6,
            }
        )
        stat_trash = te.build_public_question_stat(meta_trash, q_trash, min_samples=5, value_min_answers=10, value_min_votes=5)
        assert stat_trash is not None
        self.assertEqual(stat_trash["valueTier"], "low")
        self.assertEqual(stat_trash["valueReason"], "consensus_trash")
        self.assertLessEqual(stat_trash["valueScore"], 38)

        # Enqueue answer + vote on TelemetryService and verify snapshot valueModel
        cfg = te.TelemetryConfig(
            enabled=True,
            salt="salt-v",
            min_samples=1,
            value_min_answers=1,
            value_min_votes=1,
            redis_host="",
            mysql_host="",
        )
        svc = te.TelemetryService(cfg, catalog)
        svc.enqueue_batch(
            "voter-1",
            [{"questionId": "q-gem-1", "selected": ["B"], "durationMs": 5000, "attemptNumber": 1, "source": "practice"}],
            "127.0.0.1",
        )
        queued_votes = svc.enqueue_vote_batch(
            "voter-1",
            [{"questionId": "q-gem-1", "vote": "gem", "durationMs": 5000}],
            "127.0.0.1",
        )
        self.assertEqual(queued_votes, 1)
        asyncio.run(svc.flush_ingest_once())
        asyncio.run(svc.force_rebuild_snapshot())

        payload = json.loads(svc.stats_raw.decode("utf-8"))
        self.assertIn("valueModel", payload)
        self.assertEqual(payload["valueModel"]["readyQuestions"], 1)
        self.assertIn("valueTier", payload["questions"]["q-gem-1"])


if __name__ == "__main__":
    unittest.main()
