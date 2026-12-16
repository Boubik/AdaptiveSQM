"""Stopped counter epoch fixture: mock platform, guards and native library only."""
from contextlib import contextmanager, nullcontext
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import native_counter_epochs as trial
import native_counter_source as counters


class CounterEpochTests(unittest.TestCase):
    def test_refuses_platform_and_invalid_budget_before_lease(self):
        for system,uid in (('Linux',0),('FreeBSD',1)):
            with patch.object(trial.platform,'system',return_value=system), \
                 patch.object(trial.os,'geteuid',return_value=uid), \
                 patch.object(trial.acceptance,'stopped_lease') as lease:
                self.assertFalse(trial.collect()['ok'])
                lease.assert_not_called()
        for value in (True,1,9,3.5):
            with self.assertRaises(ValueError):
                trial.collect(value)

    def test_stopped_read_only_contract_and_fault_cleanup(self):
        for fault in ('none','index','counter','parity','generation','final_state','cleanup','paired','echo_quorum','echo_scope'):
            with self.subTest(fault=fault):
                paired=fault in ('paired','echo_quorum','echo_scope')
                builds=[]
                sockets=[]
                rounds=Mock()
                rounds.collect.return_value=(None,None,10.) if fault=='echo_quorum' else (10.,11.,12.)
                @contextmanager
                def transport(local,targets):
                    self.assertFalse(sockets)
                    sockets.append(local)
                    try:
                        yield Mock()
                    finally:
                        sockets.pop()
                readers=[]
                held=[]
                state=dict(ok=True,fingerprint='private')
                library=Mock()
                @contextmanager
                def build(*args):
                    builds.append('open')
                    try:
                        yield library
                    finally:
                        builds.append('closed')
                        if fault=='cleanup':
                            raise OSError('private cleanup')
                @contextmanager
                def hold(generation=None):
                    if generation is not None:
                        self.assertEqual(generation,'gen')
                        if fault=='generation' and len(readers)==1:
                            raise ValueError('private generation')
                    held.append(True)
                    try:
                        yield 'gen'
                    finally:
                        held.pop()
                gate=Mock()
                gate.hold.side_effect=hold
                def reader_factory(loaded):
                    self.assertIs(loaded,library)
                    i=len(readers)
                    reader=Mock()
                    reader.collect.return_value=dict(schema=1,
                        ifindex=8 if fault=='index' and i==1 else 7,
                        counters=[99,199] if fault=='counter' and i==1 else
                            [101,201] if fault=='parity' and i==1 else [100,200])
                    readers.append(reader)
                    return reader
                cli_values=iter([(100,200)]*4+(
                    [(99,199)]*4 if fault=='counter' else [(100,200)]*4)+[(100,200)]*4)
                def cli(*args):
                    self.assertTrue(held)
                    self.assertEqual(args,('/usr/bin/netstat','-ibn','-I','pppoe0'))
                    return next(cli_values)
                with patch.object(trial.platform,'system',return_value='FreeBSD'), \
                     patch.object(trial.os,'geteuid',return_value=0), \
                     patch.object(trial.acceptance,'stopped_lease',return_value=nullcontext(Mock())), \
                     patch.object(trial.acceptance,'stopped_observation',side_effect=[
                         state,dict(state,ok=False) if fault=='final_state' else state]), \
                     patch.object(trial.sqm,'IFACE','pppoe0'), \
                     patch.object(trial.sqm,'route_identity',return_value='private'), \
                     patch.object(trial.sqm,'snapshot',return_value=('private snapshot',)), \
                     patch.object(trial.sqm,'run',side_effect=cli) as run, \
                     patch.object(trial.sqm,'parse_counters',side_effect=lambda row:row), \
                     patch.object(trial.shadow,'read_source',return_value=b'fixture'), \
                     patch.object(trial,'FirewallEpoch',return_value=gate), \
                     patch.object(trial.native_library,'counter_library',side_effect=build), \
                     patch.object(counters,'CounterReader',side_effect=reader_factory), \
                     patch.object(trial.sqm,'TARGETS',('192.0.2.1','192.0.2.2','192.0.2.3')), \
                     patch.object(trial.sqm,'wan_interface_observation',return_value='inet 192.0.2.4'), \
                     patch.object(trial.echo,'local_address',side_effect=lambda _:(
                         b'\xc0\x00\x02\x05' if fault=='echo_scope' and readers else b'\xc0\x00\x02\x04')), \
                     patch('native_echo.freebsd_echo_transport',side_effect=transport), \
                     patch('native_echo.EchoRounds',return_value=rounds):
                    row=trial.collect(with_echo=paired)
                self.assertEqual(row['ok'],fault in ('none','paired'),row)
                self.assertFalse(sockets)
                self.assertFalse(row['production_authorization'])
                self.assertFalse(row['native_backend_active'])
                self.assertNotIn('private',str(row))
                self.assertEqual(builds,['open','closed'])
                self.assertFalse(held)
                if fault in ('none','paired'):
                    self.assertEqual(row['echo_enabled'],paired)
                    self.assertEqual(row['probe_rounds'],3 if paired else 0)
                    self.assertEqual(rounds.collect.call_count,3 if paired else 0)
                    self.assertEqual((row['epochs'],row['retired_epochs'],row['native_reads'],
                        row['cli_parity_checks'],row['owner_build_contexts']),(3,3,6,6,1))
                    self.assertEqual(run.call_count,12)
                    self.assertEqual([r.collect.call_count for r in readers],[2,2,2])
                else:
                    self.assertNotIn('native_reads',row)
