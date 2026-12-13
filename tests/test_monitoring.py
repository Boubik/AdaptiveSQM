import argparse
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import adaptive_sqm as sqm

class MonitoringTests(unittest.TestCase):
    def test_targets_validation(self):
        self.assertEqual(sqm.probe_targets('1.1.1.1, 8.8.4.4,9.9.9.9'),('1.1.1.1','8.8.4.4','9.9.9.9'))
        for value in ('1.1.1.1','1.1.1.1,1.1.1.1,9.9.9.9','example.com,1.1.1.1,9.9.9.9','::1,1.1.1.1,9.9.9.9','224.0.0.1,1.1.1.1,9.9.9.9','127.0.0.1,1.1.1.1,9.9.9.9'):
            with self.subTest(value=value),self.assertRaises(argparse.ArgumentTypeError):
                sqm.probe_targets(value)

    def test_measurement_defaults(self):
        p=argparse.ArgumentParser()
        sqm.add_measurement_arguments(p)
        a=p.parse_args([])
        self.assertEqual(a.probe_targets,sqm.DEFAULT_TARGETS)
        self.assertEqual(a.snapshot_interval,1)
        self.assertEqual(p.parse_args(['--snapshot-interval','3']).snapshot_interval,3)

    def test_target_change_blocks_journal(self):
        with tempfile.TemporaryDirectory() as d, patch.object(sqm,'TARGETS',('1.0.0.1','8.8.4.4','149.112.112.112')):
            p=Path(d)/'recovery.json'
            sqm.atomic_json(p,dict(schema=1,suspended=True,route='old',identity=[[1,2],[]],initial=[200.,41.],allowed=[[200.,41.]]))
            with patch.object(sqm,'snapshot') as snap,patch.object(sqm,'write_rate') as write:
                with self.assertRaisesRegex(RuntimeError,'probe targets changed'): sqm.restore_journal(p)
                with self.assertRaisesRegex(RuntimeError,'probe targets changed'): sqm.begin_journal(p,'new',((1,2),(200,41),()),resume=True)
                snap.assert_not_called()
                write.assert_not_called()

    def test_freshness_and_session_identity(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            now=time.time()
            status=dict(phase='running',version=sqm.VERSION,updated_at=now,worker_pid=123,supervisor_pid=456)
            sample=dict(schema=1,version=sqm.VERSION,updated_at=now,worker_pid=123,supervisor_pid=456)
            sqm.atomic_json(p/'status.json',status)
            sqm.atomic_json(p/'metrics.json',sample)
            (p/'heartbeat').touch()
            now=time.time()
            with patch.object(sqm.os,'kill') as kill:
                self.assertEqual(sqm.load_metrics(p,now),sample)
                self.assertEqual(kill.call_count,2)
                self.assertIsNone(sqm.load_metrics(p,now+31))
                sqm.atomic_json(p/'status.json',dict(status,worker_pid=999))
                self.assertIsNone(sqm.load_metrics(p,now))
                sqm.atomic_json(p/'status.json',dict(status,phase='waiting_wan'))
                self.assertIsNone(sqm.load_metrics(p,now))
                sqm.atomic_json(p/'status.json',status)
                kill.side_effect=ProcessLookupError()
                self.assertIsNone(sqm.load_metrics(p,now))

    def test_prometheus_no_fake_values(self):
        sample=dict(limit_mbps=[200,41],traffic_mbps=[0.2,1],probe_targets=sqm.DEFAULT_TARGETS,
            rtt_ms={'1.1.1.1':8,'8.8.8.8':None,'9.9.9.9':22},baseline_ms={},
            baseline_ready=False,subprocess_calls_total={'ipfw':12},samples_total=5,
            writes_total=0,missed_quorum_total=1,worker_cpu_seconds=.5,latency_windows={})
        out=sqm.prometheus_metrics(sample)
        self.assertIn('adaptive_sqm_up 1',out)
        self.assertIn('adaptive_sqm_limit_mbps{direction="down"} 200.0',out)
        self.assertNotIn('rtt_ms{target="8.8.8.8"}',out)
        self.assertIn('adaptive_sqm_subprocess_calls_total{command="ipfw"} 12.0',out)
        self.assertEqual(out.count('# TYPE adaptive_sqm_limit_mbps gauge'),1)
        self.assertEqual(sqm.prometheus_metrics(None),'# TYPE adaptive_sqm_up gauge\nadaptive_sqm_up 0\n')

    def test_command_attempts_counted(self):
        with patch.object(sqm,'COMMAND_COUNTS',{}),patch.object(sqm.subprocess,'check_output',return_value='ok'):
            sqm.run('/sbin/ipfw','list')
            sqm.run('/sbin/ipfw','queue','show')
            sqm.run('/sbin/ping','-n')
            self.assertEqual(sqm.COMMAND_COUNTS,{'ipfw':2,'ping':1})

    def test_influx_local_export(self):
        sample=dict(updated_at=1700000000.25,limit_mbps=[200,41],traffic_mbps=[180,35],
            probe_targets=sqm.DEFAULT_TARGETS,rtt_ms={'1.1.1.1':8,'8.8.8.8':None},
            baseline_ms={},baseline_ready=True,probe_quorum=True,
            worker_cpu_seconds=1.5,probe_stats={'probe_no_reply_pct':0,'rtt_variation_ms':.2},
            latency_windows={'observed_capacity_p90_15m':[180,None]},
            subprocess_calls_total={'ipfw':12},secret='never exported')
        out=sqm.influx_metrics(sample)
        self.assertTrue(out.startswith('adaptive_sqm_health up=1i\n'))
        self.assertIn('adaptive_sqm_direction,direction=down limit_mbps=200.0,traffic_mbps=180.0,observed_capacity_p90_mbps=180.0 1700000000250000000',out)
        self.assertIn('adaptive_sqm_probe,target=1.1.1.1 rtt_ms=8.0',out)
        self.assertNotIn('8.8.8.8',out)
        self.assertNotIn('secret',out)
        self.assertEqual(sqm.influx_metrics(None),'adaptive_sqm_health up=0i\n')
