import importlib.util
from pathlib import Path
import unittest
import adaptive_sqm as sqm
import overview

spec = importlib.util.spec_from_file_location(
    "replay_controller", Path(__file__).resolve().parents[1] / "scripts/replay_controller.py")
replay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(replay)


class ProbeQualityTests(unittest.TestCase):
    def setUp(self):
        self.telemetry = sqm.ProbeTelemetry()

    def add(self, *missing):
        self.telemetry.add({host: None if index in missing else 20.
                            for index, host in enumerate(sqm.TARGETS)})

    def test_warmup_and_single_missing_target(self):
        for _ in range(4):
            self.add(2)
            self.assertFalse(self.telemetry.increase_allowed())
        self.add(2)
        self.assertTrue(self.telemetry.increase_allowed())
        self.assertTrue(self.telemetry.summary()["increase_allowed"])

    def test_rotating_failures_and_recovery(self):
        for i in range(5):
            self.add(i % 3)
        self.assertFalse(self.telemetry.increase_allowed())
        for _ in range(5):
            self.add()
        self.assertTrue(self.telemetry.increase_allowed())

    def test_quorum_failure_ages_out_only_after_five_good_cycles(self):
        for _ in range(5):
            self.add()
        self.add(0, 1)
        for _ in range(4):
            self.add()
            self.assertFalse(self.telemetry.increase_allowed())
        self.add()
        self.assertTrue(self.telemetry.increase_allowed())

    def test_no_increases_when_probes_unstable(self):
        old = replay.replay("rotating_missing", guarded=False)
        new = replay.replay("rotating_missing")
        self.assertTrue(any(a["reason"].startswith("increase_") for a in old["actions"]))
        self.assertEqual(new["actions"], [])
        self.assertGreater(new["blocked_cycles"], 0)

    def test_single_missing_target_retains_increase_behavior(self):
        healthy = replay.replay("healthy")
        single = replay.replay("single_missing")
        self.assertTrue(healthy["actions"])
        self.assertEqual(single["actions"], healthy["actions"])

    def test_outage_never_writes_without_quorum(self):
        result = replay.replay("quorum_outage")
        self.assertEqual(result["missing_quorum_cycles"], 4)
        self.assertFalse(any(6 <= a["cycle"] <= 10 for a in result["actions"]))
        # At startup the outage now precedes a fully qualified increase
        # window. There must be no imaginary pending probe or rollback.
        self.assertFalse(any(a["cycle"]<10 for a in result["actions"]))
        self.assertFalse(any(a["reason"].startswith("rollback_probe_") and a["cycle"]<18
                             for a in result["actions"]))
        # Independently exercise outage after a real applied probe.
        active=replay.replay("quorum_outage_during_probe")
        self.assertEqual(active["missing_quorum_cycles"],4)
        self.assertTrue(any(a["reason"].startswith("increase_") and a["cycle"]<10
                            for a in active["actions"]))
        self.assertFalse(any(10<=a["cycle"]<=14 for a in active["actions"]))
        self.assertTrue(any(a["reason"]=="rollback_probe_unstable_probe_replies"
                            for a in active["actions"]))

    def test_corroborated_congestion_still_allows_decrease(self):
        ctl = sqm.Controller((20., 4.), (200., 40.))
        decision = None
        for now in range(1, 4):
            decision = ctl.step(now, (100., 20.), (2., 19.), 65.,
                                probe_quality_ok=False)
            if decision:
                break
        self.assertIsNotNone(decision)
        self.assertEqual(decision[0], 1)
        self.assertLess(decision[1], 20.)

    def test_replay_mixed_congestion_and_low_rate_bounds(self):
        self.assertEqual(replay.replay("mixed_congestion")["actions"], [])
        result = replay.replay("low_speed")
        for action in result["actions"]:
            i = sqm.NAMES.index(action["direction"])
            self.assertGreaterEqual(action["rate_mbps"], (.1, .02)[i])
            self.assertLessEqual(action["rate_mbps"], (1., .2)[i])

    def test_idle_and_single_spike_do_not_churn(self):
        for name in ("idle", "single_spike"):
            with self.subTest(name=name):
                self.assertEqual(replay.replay(name)["actions"], [])

    def test_capacity_drop_still_triggers_fast_upload_response(self):
        result = replay.replay("capacity_drop")
        first = result["actions"][0]
        self.assertGreaterEqual(first["cycle"], 11)
        self.assertLessEqual(first["cycle"], 13)
        self.assertEqual(first["direction"], "up")
        self.assertEqual(first["reason"], "decrease_up_severe")
        self.assertLess(first["rate_mbps"], 20.)

    def test_overview_preserves_unknown_and_boolean_only(self):
        self.assertIsNone(overview.project({})["probe_increase_allowed"])
        self.assertIsNone(overview.project({"probe_stats": {"increase_allowed": "yes"}})["probe_increase_allowed"])
        self.assertIs(overview.project({"probe_stats": {"increase_allowed": False}})["probe_increase_allowed"], False)


if __name__ == "__main__":
    unittest.main()
