import unittest
from dataclasses import replace

from sleepi.config import Command, IdlePolicy
from sleepi.policy import ShutdownObservations, decide_shutdown


class ShutdownPolicy(unittest.TestCase):
    def test_zero_threshold_requires_positive_idle_time(self):
        policy = IdlePolicy(Command(("unused",)), 0, 60, 5, True)
        active = decide_shutdown(policy, ShutdownObservations(0, 0, False))
        self.assertEqual(active.outcome, "defer")
        self.assertEqual(active.reasons, ("Service is active now.",))

        idle = decide_shutdown(policy, ShutdownObservations(1, 0, False))
        self.assertEqual(idle.outcome, "eligible")

    def test_daemon_can_supply_live_observations(self):
        policy = IdlePolicy(Command(("unused",)), 1800, 60, 5, True)
        cases = (
            (None, 0, False, True, "defer", "Idle probe failed."),
            (
                1799,
                0,
                False,
                True,
                "defer",
                "Observed idle time is below the threshold.",
            ),
            (1800, 0.2, False, True, "defer", "Minimum-awake interval remains."),
            (
                1800,
                0,
                True,
                True,
                "defer",
                "An in-flight HTTP request vetoes shutdown.",
            ),
            (
                1800,
                None,
                True,
                True,
                "defer",
                "An in-flight HTTP request vetoes shutdown.",
            ),
            (1800, 0, False, True, "eligible", "All shutdown conditions are met."),
            (1800, 0, True, False, "eligible", "All shutdown conditions are met."),
            (
                1800,
                0,
                None,
                True,
                "conditional",
                "No in-flight HTTP request may veto shutdown.",
            ),
            (
                1800,
                None,
                False,
                True,
                "conditional",
                "Minimum-awake interval must have expired.",
            ),
        )
        for idle, remaining, active, enabled, outcome, reason in cases:
            with self.subTest(
                idle=idle, remaining=remaining, active=active, enabled=enabled
            ):
                decision = decide_shutdown(
                    replace(policy, veto_inflight_requests=enabled),
                    ShutdownObservations(idle, remaining, active),
                )
                self.assertEqual(
                    (decision.outcome, decision.reasons), (outcome, (reason,))
                )
