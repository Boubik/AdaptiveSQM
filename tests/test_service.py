import argparse
import unittest
from unittest.mock import patch
import supervise


class ServiceTests(unittest.TestCase):
    def args(self, timeout=120):
        return argparse.Namespace(interface='pppoe0', startup_timeout=timeout)

    def test_preflight_ready(self):
        with patch.object(supervise.sqm, 'snapshot', return_value=((10000,10001),(200,41),())), patch.object(supervise.sqm, 'route_identity'), patch.object(supervise.sqm, 'run'), patch.object(supervise.sqm, 'parse_counters'), patch.object(supervise, 'emit') as log:
            self.assertTrue(supervise.wait_for_shaper(self.args(), lambda: False))
            self.assertEqual(log.call_args.kwargs['event'], 'preflight_ready')

    def test_preflight_waits_for_delayed_shaper(self):
        with patch.object(supervise.sqm, 'snapshot', side_effect=[ValueError('not ready'), ((10000,10001),(200,41),())]), patch.object(supervise.sqm, 'route_identity'), patch.object(supervise.sqm, 'run'), patch.object(supervise.sqm, 'parse_counters'), patch.object(supervise.time, 'sleep') as sleep, patch.object(supervise, 'emit'):
            self.assertTrue(supervise.wait_for_shaper(self.args(), lambda: False))
            sleep.assert_called_once()

    def test_preflight_timeout(self):
        with patch.object(supervise.sqm, 'snapshot', side_effect=ValueError('not ready')):
            with self.assertRaisesRegex(RuntimeError, 'readiness timeout'):
                supervise.wait_for_shaper(self.args(0), lambda: False)

    def test_setup_required_requires_persistent_and_runtime_evidence(self):
        persistent=dict(pipes=[],queues=[],rules=[],external_target_references=[])
        live=dict(state='setup_required',empty_verified=True)
        with patch.object(supervise.sqm,'BINDING',None),patch.object(supervise.sqm,'config_bytes',return_value=b'config'),patch.object(supervise.sqm,'persistent_shaper',return_value=persistent),patch.object(supervise.sqm,'collect_inventory',return_value=live):
            self.assertTrue(supervise.verified_setup_missing('auto'))
        with patch.object(supervise.sqm,'BINDING',None),patch.object(supervise.sqm,'config_bytes',return_value=b'config'),patch.object(supervise.sqm,'persistent_shaper',return_value=dict(persistent,pipes=[{}])),patch.object(supervise.sqm,'collect_inventory') as inventory:
            self.assertFalse(supervise.verified_setup_missing('auto'))
            inventory.assert_not_called()
        with patch.object(supervise.sqm,'BINDING',None),patch.object(supervise.sqm,'config_bytes',side_effect=[b'config',b'changed']),patch.object(supervise.sqm,'persistent_shaper',return_value=persistent),patch.object(supervise.sqm,'collect_inventory',return_value=live):
            self.assertFalse(supervise.verified_setup_missing('auto'))

    def test_readiness_timeout_reports_verified_setup_required(self):
        args=self.args(0)
        with patch.object(supervise.sqm,'snapshot',side_effect=ValueError('not ready')),patch.object(supervise,'verified_setup_missing',return_value=True):
            with self.assertRaisesRegex(RuntimeError,'verified empty setup'):
                supervise.wait_for_shaper(args,lambda:False)
        self.assertEqual(args.wait_reason,'setup_required')

    def test_preflight_cancellation(self):
        with patch.object(supervise.sqm, 'snapshot') as snapshot:
            self.assertFalse(supervise.wait_for_shaper(self.args(), lambda: True))
            snapshot.assert_not_called()

    def test_online_requires_two_matching_routes(self):
        with patch.object(supervise.sqm, 'route_identity', side_effect=['a','a','b','b','b','b']), patch.object(supervise.sqm,'ping', return_value=8), patch.object(supervise.time,'sleep') as sleep:
            self.assertTrue(supervise.wait_online(self.args(),lambda:False))
            self.assertEqual(sleep.call_count,2)

    def test_online_timeout_no_quorum(self):
        with patch.object(supervise.sqm,'route_identity',return_value='a'),patch.object(supervise.sqm,'ping',return_value=None):
            with self.assertRaisesRegex(RuntimeError,'quorum timeout'):
                supervise.wait_online(self.args(0),lambda:False)

    def test_only_known_wan_failure_retries(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            j=Path(d)/'recovery.json'
            self.assertTrue(supervise.can_retry(75,False,False,True,j))
            self.assertFalse(supervise.can_retry(1,False,False,True,j))
            self.assertFalse(supervise.can_retry(75,True,False,True,j))
            self.assertFalse(supervise.can_retry(75,False,True,True,j))
            supervise.sqm.atomic_json(j,{'schema':1,'suspended':False,'route':'old','identity':[[1,2],[]],'initial':[200.,41.],'allowed':[[200.,41.]]})
            self.assertFalse(supervise.can_retry(75,False,False,True,j))
            supervise.sqm.atomic_json(j,{'schema':1,'suspended':True,'route':'old','identity':[[1,2],[]],'initial':[200.,41.],'allowed':[[200.,41.]]})
            self.assertTrue(supervise.can_retry(75,False,False,True,j))
