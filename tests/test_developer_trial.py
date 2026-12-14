import copy
import sys
import unittest

from .developer_trial import authorize, review, run


class DeveloperTrial(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(sys.platform == "linux", "requires Linux procfs")
    async def test_matched_cycles_and_corrupt_evidence(self):
        samples = await run()
        summary = review(samples)
        self.assertEqual(summary["wake_count"], 2)
        self.assertEqual(summary["jobs_verified"], 4)
        self.assertEqual(summary["failed_requests"], 0)
        for index, quantile in enumerate(("p50", "p95")):
            self.assertEqual(
                summary["click_to_ready_ms"][quantile],
                sorted(s["click_to_ready_ms"] for s in samples)[index],
            )

        for name, corrupt in [
            ("proxy", lambda p: p["windows"][1]["samples"][1].pop("proxy")),
            ("workload", lambda p: p["workload"].append("extra")),
            ("lost job", lambda p: p["verified"].pop()),
            ("short window", lambda p: p["windows"][0]["samples"].pop()),
            ("delay", lambda p: p["windows"][0]["samples"][2].update(seconds=1)),
            ("request", lambda p: p["request_statuses"].append(500)),
            ("missing peak", lambda p: p.pop("peak_combined_rss_bytes")),
        ]:
            with self.subTest(name=name):
                damaged = copy.deepcopy(samples)
                corrupt(damaged[1])
                with self.assertRaises((ValueError, KeyError)):
                    review(damaged)

    def test_approval_required(self):
        plan = dict(service_selected=True, routing_approved=True, rollback_rehearsed=True,
                    checks_during_work=True, workload_agreed=True, triggers_agreed=True,
                    max_p95_ms=2000, min_savings_bytes=1048576, cycles=20)
        authorize(plan)
        plan["routing_approved"] = False
        with self.assertRaisesRegex(ValueError, "routing_approved"):
            authorize(plan)
