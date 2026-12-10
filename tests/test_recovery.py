import unittest
from uuid import UUID

from sleepi.recovery import RestartDecision, decide_restart
from sleepi.state import SavedState, StateReadError, WakeHold

from .test_state import ASLEEP, BOOT, READY, STARTING, STOPPING

NEXT_BOOT = UUID("be2d756e-ed28-4604-ba5c-b9ed8585e38a")
NOW = 6_000_000_001


class RestartPolicy(unittest.TestCase):
    def decide(self, saved, on_boot, observed, boot_id=BOOT):
        return decide_restart(
            saved, boot_id=boot_id, on_boot=on_boot, observed=observed, now_ns=NOW
        )

    def test_same_boot_follows_observation_instead_of_boot_policy(self):
        self.assertEqual(
            self.decide(READY, "asleep", "ready"),
            RestartDecision("adopt_ready", "same_boot", READY.wake_hold),
        )
        self.assertEqual(READY.wake_hold.deadline_ns - NOW, 40_000_000_000)
        self.assertEqual(
            self.decide(READY, "awake", "absent"),
            RestartDecision("adopt_asleep", "same_boot"),
        )
        self.assertEqual(
            self.decide(ASLEEP, "asleep", "ready"),
            RestartDecision("adopt_ready", "same_boot"),
        )
        self.assertEqual(
            self.decide(ASLEEP, "awake", "unknown"),
            RestartDecision("wait", "same_boot"),
        )

    def test_changed_boot_matrix_never_transfers_wake_hold(self):
        for old, policy, observed, action in (
            (ASLEEP, "awake", "absent", "start"),
            (READY, "asleep", "ready", "stop"),
            (READY, "restore", "absent", "start"),
            (ASLEEP, "restore", "absent", "adopt_asleep"),
            (ASLEEP, "restore", "ready", "stop"),
            (READY, "restore", "ready", "adopt_ready"),
            (ASLEEP, "awake", "ready", "adopt_ready"),
            (READY, "asleep", "absent", "adopt_asleep"),
            (READY, "awake", "unknown", "wait"),
            (STARTING, "restore", "ready", "stop"),
            (STOPPING, "restore", "absent", "start"),
            (STOPPING, "restore", "ready", "adopt_ready"),
            (SavedState(BOOT, None, "starting"), "restore", "ready", "adopt_ready"),
        ):
            with self.subTest(old=old, policy=policy, observed=observed):
                self.assertEqual(
                    self.decide(old, policy, observed, NEXT_BOOT),
                    RestartDecision(action, "new_boot"),
                )

    def test_missing_history_adopts_for_restore_and_can_apply_explicit_policy(self):
        missing = StateReadError("missing", "no record")
        for policy, observed, action in (
            ("restore", "ready", "adopt_ready"),
            ("restore", "absent", "adopt_asleep"),
            ("restore", "unknown", "wait"),
            ("awake", "absent", "start"),
            ("asleep", "ready", "stop"),
            ("awake", "unknown", "wait"),
            ("asleep", "unknown", "wait"),
        ):
            with self.subTest(policy=policy, observed=observed):
                self.assertEqual(
                    self.decide(missing, policy, observed),
                    RestartDecision(action, "missing"),
                )

    def test_untrusted_history_and_unknown_boot_cannot_authorize_actions(self):
        for saved, boot, reason in (
            (StateReadError("invalid", "bad record"), BOOT, "invalid"),
            (StateReadError("unreadable", "denied"), BOOT, "unreadable"),
            (StateReadError("missing", "no record"), None, "missing"),
            (READY, None, "unknown_boot"),
        ):
            for policy, observed, action in (
                ("asleep", "ready", "adopt_ready"),
                ("awake", "absent", "adopt_asleep"),
                ("awake", "unknown", "wait"),
            ):
                with self.subTest(reason=reason, observed=observed):
                    self.assertEqual(
                        self.decide(saved, policy, observed, boot),
                        RestartDecision(action, reason),
                    )

    def test_interrupted_wake_waits_then_starts_hold_at_confirmed_readiness(self):
        for observed, action, hold in (
            ("unknown", "wait", None),
            ("ready", "adopt_ready", WakeHold(41, NOW)),
            ("absent", "adopt_asleep", None),
        ):
            with self.subTest(observed=observed):
                self.assertEqual(
                    self.decide(STARTING, "awake", observed),
                    RestartDecision(action, "interrupted_start", hold),
                )
        boot_start = SavedState(BOOT, None, "starting")
        self.assertEqual(
            self.decide(boot_start, "awake", "ready"),
            RestartDecision("adopt_ready", "interrupted_start"),
        )

    def test_interrupted_stop_is_never_replayed_on_same_boot(self):
        for observed, action, hold in (
            ("unknown", "wait", None),
            ("absent", "adopt_asleep", None),
            ("ready", "adopt_ready", READY.wake_hold),
        ):
            with self.subTest(observed=observed):
                self.assertEqual(
                    self.decide(STOPPING, "asleep", observed),
                    RestartDecision(action, "interrupted_stop", hold),
                )
