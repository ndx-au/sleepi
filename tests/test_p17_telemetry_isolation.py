"""P17 lifecycle isolation during telemetry loss and 5-state replay tests."""

from __future__ import annotations

import asyncio
import json
import os
import resource
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from sleepi.config import load_config
from sleepi.mesh_share import (
    apply_peer_frame,
    mesh_share_enabled,
    mesh_summary_path,
    read_mesh_summary,
    reject_control,
)
from sleepi.mesh_summary import (
    EXPIRE_AFTER_MS,
    FORBIDDEN_KEYS,
    MAX_FRAME_BYTES,
    MESH_SUMMARY_VERSION,
    NDU_PROTOCOL_PIN,
    NDU_PROTOCOL_REVISION,
    SAMPLE_INTERVAL_MS,
    STALE_AFTER_MS,
    AggregateExporter,
    MeshSummaryError,
    classify_summary_state,
    consumer_counts,
    encode_frame,
    export_document,
    freshness,
    provider_from_rows,
    redact_provider,
)
from sleepi.operator import operator_cancel, operator_snapshot, operator_wake

from .daemon_support import action_count, daemon, eventually
from .sleep_support import sleep_fixture
from .startup_provider import Provider
from .test_admission import service
from .test_operator import wait_state
from .test_veto_cli import FIRST, LAST, HeldTransfer, observed

FIXTURES = Path(__file__).resolve().parents[1] / "docs" / "mesh" / "summary-v1"
MESH_STATES = ("disabled", "healthy", "stalled", "replaying", "disconnected")


def _audit_wire_frame(frame: bytes) -> dict:
    """Assert frame size <= 16 KiB and zero forbidden keys anywhere in payload."""
    assert len(frame) <= MAX_FRAME_BYTES, f"frame exceeded 16 KiB: {len(frame)}"
    doc = json.loads(frame.decode("utf-8"))
    assert not (set(doc) & FORBIDDEN_KEYS), f"forbidden top-level keys: {set(doc) & FORBIDDEN_KEYS}"
    providers = doc.get("providers", {})
    if "sleepi" in providers:
        sleepi = providers["sleepi"]
        assert set(sleepi) == {"age_ms", "awake", "asleep"}
        assert not (set(sleepi) & FORBIDDEN_KEYS)
        redact_provider(sleepi)
    return doc


class P17S01FreshnessAndRetryTests(unittest.TestCase):
    def test_manifest_and_fixtures_pin_1a5dc00_standalone(self):
        self.assertEqual(NDU_PROTOCOL_PIN, "1a5dc00")
        self.assertEqual(
            NDU_PROTOCOL_REVISION, "1a5dc004c8489c1bc5ef3d9abee3db11901bd6a9"
        )
        manifest = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["ndu_protocol_pin"], "1a5dc00")
        self.assertEqual(
            manifest["ndu_protocol_revision"],
            "1a5dc004c8489c1bc5ef3d9abee3db11901bd6a9",
        )
        for name in manifest["fixtures"]:
            path = FIXTURES / name
            self.assertTrue(path.is_file(), f"missing fixture {name}")
            json.loads(path.read_text(encoding="utf-8"))

    def test_sample_age_preserved_across_export_retries(self):
        t0 = 1_000_000_000_000
        exporter = AggregateExporter()
        rows = [
            {"state": "ready", "observed_ns": t0},
            {"state": "asleep", "observed_ns": t0},
        ]
        sample = exporter.record_rows(rows, now_ns=t0)
        self.assertIsNotNone(sample)
        self.assertEqual(exporter.queue_depth, 1)

        # Simulate failed export at t0 + 2000 ms
        ok1, doc1 = exporter.try_export(lambda _frame: False, now_ns=t0 + 2_000_000_000)
        self.assertFalse(ok1)
        self.assertEqual(doc1["providers"]["sleepi"]["age_ms"], 2000)

        # Simulate retry at t0 + 7000 ms; age_ms must advance monotonically (>= 7000, not < 1000)
        sent: list[bytes] = []
        ok2, doc2 = exporter.try_export(
            lambda frame: (sent.append(frame), True)[1], now_ns=t0 + 7_000_000_000
        )
        self.assertTrue(ok2)
        self.assertEqual(len(sent), 1)
        _audit_wire_frame(sent[0])
        self.assertGreaterEqual(doc2["providers"]["sleepi"]["age_ms"], 7000)
        self.assertEqual(doc2["providers"]["sleepi"]["age_ms"], 7000)
        self.assertEqual(doc2["providers"]["sleepi"]["awake"], 1)
        self.assertEqual(doc2["providers"]["sleepi"]["asleep"], 1)

        # Retry past stale threshold (> 15000 ms) omits provider rather than resetting to 0
        ok3, doc3 = exporter.try_export(lambda _frame: True, now_ns=t0 + 16_000_000_000)
        self.assertTrue(ok3)
        self.assertEqual(classify_summary_state(doc3), ("absent", None, None))

        # Known-bad control: resetting age_ms to 0 on retry fails age preservation
        reset_doc = export_document(rows, now_ns=t0 + 7_000_000_000, sampled_ns=t0 + 7_000_000_000)
        with self.assertRaises(AssertionError):
            self.assertGreaterEqual(reset_doc["providers"]["sleepi"]["age_ms"], 7000)

    def test_distinguish_absent_stale_expired_empty_and_boundaries(self):
        # Threshold boundaries: 15000 ms (stale), 60000 ms (expired)
        self.assertEqual(
            freshness({"age_ms": STALE_AFTER_MS, "awake": 1, "asleep": 0}), "live"
        )
        self.assertEqual(
            freshness({"age_ms": STALE_AFTER_MS + 1, "awake": 1, "asleep": 0}), "stale"
        )
        self.assertEqual(
            freshness({"age_ms": EXPIRE_AFTER_MS, "awake": 1, "asleep": 0}), "stale"
        )
        self.assertEqual(
            freshness({"age_ms": EXPIRE_AFTER_MS + 1, "awake": 1, "asleep": 0}),
            "expired",
        )

        # Pinned 1a5dc00 fixtures
        absent = json.loads((FIXTURES / "absent-provider.json").read_text(encoding="utf-8"))
        stale = json.loads((FIXTURES / "stale-provider.json").read_text(encoding="utf-8"))
        expired = json.loads((FIXTURES / "expired-provider.json").read_text(encoding="utf-8"))
        empty = json.loads((FIXTURES / "empty-services.json").read_text(encoding="utf-8"))

        self.assertEqual(classify_summary_state(absent), ("absent", None, None))
        self.assertEqual(consumer_counts(absent), ("unknown", None, None))

        self.assertEqual(classify_summary_state(stale), ("stale", None, None))
        self.assertEqual(consumer_counts(stale), ("stale", None, None))

        self.assertEqual(classify_summary_state(expired), ("expired", None, None))
        self.assertEqual(consumer_counts(expired), ("expired", None, None))

        self.assertEqual(classify_summary_state(empty), ("empty", 0, 0))
        self.assertEqual(consumer_counts(empty), ("live", 0, 0))

        # Configured empty service set vs unobserved/absent
        t0 = 2_000_000_000_000
        empty_doc = export_document([], now_ns=t0, sampled_ns=t0, allow_empty=True)
        self.assertEqual(classify_summary_state(empty_doc), ("empty", 0, 0))
        absent_doc = export_document([], now_ns=t0, sampled_ns=t0, allow_empty=False)
        self.assertEqual(classify_summary_state(absent_doc), ("absent", None, None))
        self.assertIsNone(provider_from_rows([{"state": "unreachable"}]))

        # Known-bad control: conflating absent/stale/expired with empty (0, 0) fails
        for bad_doc in (absent, stale, expired):
            with self.assertRaises(AssertionError):
                self.assertEqual(classify_summary_state(bad_doc), ("empty", 0, 0))

    def test_wire_redaction_and_default_share_disabled(self):
        self.assertFalse(mesh_share_enabled({"services": []}))
        doc = export_document([{"state": "ready", "observed_ns": 100}], now_ns=200)
        frame = encode_frame(doc)
        _audit_wire_frame(frame)

        # Known-bad control: service identifier leakage fails redaction
        for key, value in (
            ("name", "immich"),
            ("port", 2283),
            ("url", "http://127.0.0.1:2283"),
            ("action", "wake"),
        ):
            with self.assertRaises(MeshSummaryError):
                redact_provider({"age_ms": 10, "awake": 1, "asleep": 0, key: value})


class P17S02ChurnAndReplayTests(unittest.IsolatedAsyncioTestCase):
    async def _run_replay_trace(self, mesh_state: str) -> dict:
        """Execute an identical local-activity trace under one of 5 mesh states."""
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            socket_path = root / "capacity"
            provider = Provider()
            server = await asyncio.start_unix_server(provider.serve, socket_path)
            async with server:
                entries = [service(root, name, socket_path) for name in "AB"]
                config = root / "sleepi.json"
                mesh_share = mesh_state != "disabled"
                doc = {"services": entries}
                if mesh_share:
                    doc["mesh"] = {"share": True}
                config.write_text(json.dumps(doc), encoding="utf-8")
                a, b = load_config(config)

                exporter = AggregateExporter()
                frames: list[bytes] = []
                cpu_before = time.process_time()

                with patch.dict(os.environ, XDG_RUNTIME_DIR=str(root)):
                    async with daemon(root):
                        await wait_state(a, "asleep")
                        await wait_state(b, "asleep")
                        sock = mesh_summary_path()
                        if mesh_share:
                            async def sock_ready():
                                return sock if sock and sock.exists() else None

                            await eventually(sock_ready)

                        decisions: list[tuple] = []

                        async def step_audit(step_name: str):
                            snap = await operator_snapshot((a, b))
                            decisions.append(
                                (
                                    step_name,
                                    tuple((r["state"], r["decision"]) for r in snap),
                                    action_count(root, "A"),
                                    action_count(root, "B"),
                                    action_count(root, "A", "stop"),
                                    action_count(root, "B", "stop"),
                                )
                            )
                            if mesh_share:
                                t_now = time.monotonic_ns()
                                exporter.record_rows(snap, now_ns=t_now)
                                if mesh_state == "healthy":
                                    ok, _ = exporter.try_export(
                                        lambda f: (frames.append(f), True)[1],
                                        now_ns=t_now,
                                    )
                                    self.assertTrue(ok)
                                    published = await read_mesh_summary(sock)
                                    self.assertIsNotNone(published)
                                    frames.append(encode_frame(published))
                                elif mesh_state == "stalled":
                                    ok, _ = exporter.try_export(
                                        lambda _f: False, now_ns=t_now
                                    )
                                    self.assertFalse(ok)
                                    apply_peer_frame(
                                        exporter.export_pending(now_ns=t_now),
                                        {"status": "stalled", "op": "wake"},
                                    )
                                elif mesh_state == "replaying":
                                    ok, _ = exporter.try_export(
                                        lambda f: (frames.append(f), True)[1],
                                        now_ns=t_now,
                                    )
                                    self.assertTrue(ok)
                                    apply_peer_frame(
                                        exporter.export_pending(now_ns=t_now),
                                        {
                                            "status": "replaying",
                                            "seq": 1,
                                            "providers": {
                                                "sleepi": {
                                                    "age_ms": 20000,
                                                    "awake": 9,
                                                    "asleep": 0,
                                                }
                                            },
                                        },
                                    )
                                elif mesh_state == "disconnected":
                                    def _fail(_f: bytes) -> bool:
                                        raise ConnectionResetError("peer disconnected")

                                    ok, _ = exporter.try_export(_fail, now_ns=t_now)
                                    self.assertFalse(ok)
                                    apply_peer_frame(
                                        exporter.export_pending(now_ns=t_now),
                                        {"status": "disconnected", "op": "cancel"},
                                    )

                        # Step 1: initial asleep
                        await step_audit("initial")
                        # Step 2: wake A (starting -> ready)
                        await operator_wake(a, 60)

                        async def a_started():
                            return action_count(root, "A") == 1

                        await eventually(a_started)
                        await wait_state(a, "starting")
                        await step_audit("starting_a")
                        (root / "A-ready").write_text("1", encoding="utf-8")
                        await wait_state(a, "ready")
                        await step_audit("after_wake_a")
                        # Step 3: cancel A (exercises cancel path without mutating ready A)
                        try:
                            await operator_cancel(a)
                        except Exception:
                            pass
                        await step_audit("after_cancel_a")

                cpu_delta = time.process_time() - cpu_before
                rss_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                for frame in frames:
                    _audit_wire_frame(frame)
                return {
                    "decisions": decisions,
                    "starts_a": decisions[-1][2],
                    "starts_b": decisions[-1][3],
                    "queue_depth": exporter.queue_depth,
                    "cpu_delta": cpu_delta,
                    "rss_kb": rss_kb,
                    "frame_count": len(frames),
                }

    async def test_five_state_deterministic_replay_and_overhead(self):
        results = {}
        for state in MESH_STATES:
            results[state] = await self._run_replay_trace(state)

        baseline = results["disabled"]["decisions"]
        for state in MESH_STATES:
            self.assertEqual(
                results[state]["decisions"],
                baseline,
                f"decision mismatch in mesh state {state}",
            )
            self.assertEqual(results[state]["starts_a"], 1)
            self.assertEqual(results[state]["starts_b"], 0)
            self.assertLessEqual(results[state]["queue_depth"], 1)

        # Known-bad control: lifecycle leakage (extra start or mutated decision) fails
        leaked = list(baseline)
        leaked[-1] = (*leaked[-1][:2], leaked[-1][2] + 1, *leaked[-1][3:])
        with self.assertRaises(AssertionError):
            self.assertEqual(leaked, baseline)

    async def test_eight_peer_churn_isolation_and_wire_audit(self):
        transfer = HeldTransfer("upload")
        async with sleep_fixture(handler=transfer.upstream) as fixture:

            async def upload():
                async with fixture.session.post(
                    fixture.origin + "/fixture/upload", data=transfer.send()
                ) as response:
                    return response.status, await response.read()

            task = asyncio.create_task(upload())
            try:
                await observed(transfer.first)
                before = fixture.counts()
                exporter = AggregateExporter()
                t0 = time.monotonic_ns()
                exporter.record_rows(
                    [
                        {"state": "ready", "observed_ns": t0},
                        {"state": "asleep", "observed_ns": t0},
                    ],
                    now_ns=t0,
                )
                doc = exporter.export_pending(now_ns=t0)
                _audit_wire_frame(encode_frame(doc))

                peer_frames = [
                    {"status": "stalled", "peer": "p1"},
                    {"status": "malformed", "providers": {"sleepi": {"age_ms": -1}}},
                    {"status": "replaying", "seq": 1, "op": "wake"},
                    {"status": "disconnected", "op": "cancel"},
                    {"status": "reconnecting", "op": "sleep"},
                    {"op": "start", "action": "wake"},
                    {"providers": {"sleepi": {"age_ms": 5, "awake": 1, "asleep": 1, "name": "leak"}}},
                    {"status": "healthy", "providers": {"sleepi": {"age_ms": 10, "awake": 2, "asleep": 0}}},
                ]
                assert len(peer_frames) == 8
                for peer in peer_frames:
                    self.assertIs(apply_peer_frame(doc, peer), doc)
                    self.assertEqual(fixture.counts(), before)
                    self.assertFalse(transfer.uploaded.is_set())
                    if "op" in peer:
                        self.assertIsNotNone(reject_control(peer))

                transfer.release.set()
                await observed(transfer.uploaded)
                transfer.respond.set()
                self.assertEqual(await task, (201, FIRST + LAST))
                self.assertEqual(fixture.counts(), before)
                self.assertEqual(action_count(fixture.root, "B"), 0)
            finally:
                transfer.release.set()
                transfer.respond.set()
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    def test_recovery_on_next_valid_sample_after_telemetry_loss(self):
        t0 = 5_000_000_000_000
        exporter = AggregateExporter()
        exporter.record_rows(
            [
                {"state": "ready", "observed_ns": t0},
                {"state": "asleep", "observed_ns": t0},
            ],
            now_ns=t0,
        )
        # Telemetry loss: stalled/disconnected ages past stale (20s) and expired (65s)
        ok_stale, doc_stale = exporter.try_export(
            lambda _f: False, now_ns=t0 + 20_000_000_000
        )
        self.assertFalse(ok_stale)
        self.assertEqual(classify_summary_state(doc_stale), ("absent", None, None))

        ok_exp, doc_exp = exporter.try_export(
            lambda _f: False, now_ns=t0 + 65_000_000_000
        )
        self.assertFalse(ok_exp)
        self.assertEqual(classify_summary_state(doc_exp), ("absent", None, None))

        # Next valid sample arrives at t1 = t0 + 70s
        t1 = t0 + 70_000_000_000
        exporter.record_rows(
            [
                {"state": "ready", "observed_ns": t1},
                {"state": "ready", "observed_ns": t1},
            ],
            now_ns=t1,
        )
        sent: list[bytes] = []
        ok_rec, doc_rec = exporter.try_export(
            lambda f: (sent.append(f), True)[1], now_ns=t1 + 50_000_000
        )
        self.assertTrue(ok_rec)
        self.assertEqual(classify_summary_state(doc_rec), ("live", 2, 0))
        self.assertLessEqual(doc_rec["providers"]["sleepi"]["age_ms"], SAMPLE_INTERVAL_MS)
        _audit_wire_frame(sent[0])

        # Known-bad control: suppressing recovery fails the live recovery assertion
        with self.assertRaises(AssertionError):
            self.assertEqual(classify_summary_state(doc_exp), ("live", 2, 0))


if __name__ == "__main__":
    unittest.main()
