"""Paired laboratory epoch ownership, without privileged I/O."""
from contextlib import contextmanager
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'contrib/experimental'))
import native_measurement_epoch as epoch
import native_library as lib
import native_counter_source as counters
import native_echo as echo

NAMES=('192.0.2.1','192.0.2.2','192.0.2.3')
LOCAL=b'\xc0\x00\x02\x0a'
NEXT=b'\xc0\x00\x02\x0b'


class PairedEpochTests(unittest.TestCase):
    def test_sequential_pairs_pin_fresh_address_and_release_all_callbacks(self):
        owner=lib.CounterEpochOwner(Mock(),Mock(),2)
        active=[]
        rounds=[]
        @contextmanager
        def transport(local,targets):
            self.assertFalse(active)
            active.append(local)
            try:
                yield Mock()
            finally:
                active.pop()
        def new_round(local,targets):
            r=Mock()
            r.collect.return_value=(10.,11.,12.)
            rounds.append((local,r))
            return r
        reader=Mock()
        reader.collect.return_value=dict(schema=1,ifindex=7,counters=[100,200])
        with patch.object(counters,'CounterReader',return_value=reader), \
             patch.object(echo,'freebsd_echo_transport',side_effect=transport), \
             patch.object(echo,'EchoRounds',side_effect=new_round):
            for local in (LOCAL,NEXT):
                observe=Mock(return_value=local)
                with epoch.measurement_epoch(owner,'pppoe0',NAMES,local,observe,
                        Mock(return_value=(100,200)),Mock()) as pair:
                    stale=(pair.counters,pair.probes,pair.counter_bracketed)
                    self.assertEqual(active,[local])
                    self.assertEqual(pair.counters(),(100,200))
                    self.assertIs(pair.counter_bracketed(),True)
                    self.assertEqual(pair.probes(),(10.,11.,12.))
                    with self.assertRaises(ValueError):
                        with epoch.measurement_epoch(owner,'pppoe0',NAMES,local,observe,
                                Mock(),Mock()):
                            self.fail('overlapping sources')
                self.assertFalse(active)
                self.assertTrue(pair.closed)
                self.assertIsNone(owner.active)
                for callback in stale:
                    with self.assertRaises(ValueError):
                        callback()
            self.assertEqual([local for local,_ in rounds],[LOCAL,NEXT])
            self.assertTrue(all(r.collect.call_count==1 for _,r in rounds))
            self.assertEqual(owner.epochs,2)
            self.assertEqual(reader.collect.call_count,2)
        owner.retire()

    def test_fault_in_one_source_invalidates_both_before_context_exit(self):
        for fault in ('counter','echo','scope','guard','owner'):
            with self.subTest(fault=fault):
                owner=lib.CounterEpochOwner(Mock(),Mock(),2)
                reader=Mock()
                reader.collect.return_value=dict(schema=1,ifindex=7,counters=[100,200])
                rounds=Mock()
                rounds.collect.return_value=(10.,11.,12.)
                observe=Mock(return_value=LOCAL)
                guard=Mock()
                with patch.object(counters,'CounterReader',return_value=reader), \
                     patch.object(echo,'freebsd_echo_transport') as transport, \
                     patch.object(echo,'EchoRounds',return_value=rounds):
                    with epoch.measurement_epoch(owner,'pppoe0',NAMES,LOCAL,observe,
                            Mock(return_value=(100,200)),guard) as pair:
                        counter=owner.active
                        if fault=='counter':
                            reader.collect.side_effect=OSError('fixture')
                        elif fault=='echo':
                            rounds.collect.side_effect=OSError('fixture')
                        elif fault=='scope':
                            observe.return_value=NEXT
                        elif fault=='guard':
                            guard.side_effect=ValueError('fixture')
                        else:
                            owner.retire()
                        action=pair.counters if fault=='counter' else pair.probes
                        with self.assertRaises(ValueError):
                            action()
                        self.assertTrue(pair.closed)
                        self.assertTrue(counter.closed)
                        self.assertIsNone(counter.reader)
                        for action in (pair.counters,pair.probes,pair.counter_bracketed):
                            with self.assertRaises(ValueError):
                                action()
                        # Reset only the test guard for orderly context cleanup.
                        guard.side_effect=None
                    self.assertIsNone(owner.active)
                    transport.return_value.__exit__.assert_called_once()
                owner.retire()

    def test_partial_echo_setup_retires_counter_before_next_epoch(self):
        owner=lib.CounterEpochOwner(Mock(),Mock(),2)
        reader=Mock()
        with patch.object(counters,'CounterReader',return_value=reader), \
             patch.object(echo,'freebsd_echo_transport',side_effect=OSError('fixture')):
            with self.assertRaises(ValueError):
                with epoch.measurement_epoch(owner,'pppoe0',NAMES,LOCAL,
                        Mock(return_value=LOCAL),Mock(),Mock()):
                    self.fail('unexpected pair')
        self.assertIsNone(owner.active)
        self.assertFalse(owner.busy)
        self.assertEqual(owner.epochs,1)
        reader.collect.assert_not_called()
        owner.retire()


    def test_provenance_after_owner_or_scope_revocation_retires_pair(self):
        for fault in ('owner','guard'):
            owner=lib.CounterEpochOwner(Mock(),Mock(),2)
            reader=Mock()
            reader.collect.return_value=dict(schema=1,ifindex=7,counters=[100,200])
            guard=Mock()
            with patch.object(counters,'CounterReader',return_value=reader), \
                 patch.object(echo,'freebsd_echo_transport'), \
                 patch.object(echo,'EchoRounds'):
                with epoch.measurement_epoch(owner,'pppoe0',NAMES,LOCAL,
                        Mock(return_value=LOCAL),Mock(return_value=(100,200)),guard) as pair:
                    self.assertEqual(pair.counters(),(100,200))
                    self.assertIs(pair.counter_bracketed(),True)
                    if fault=='owner':
                        owner.retire()
                    else:
                        guard.side_effect=ValueError('scope changed')
                    with self.assertRaises(ValueError):
                        pair.counter_bracketed()
                    self.assertTrue(pair.closed)
                    for callback in (pair.counters,pair.probes,pair.counter_bracketed):
                        with self.assertRaises(ValueError):
                            callback()
                    guard.side_effect=None
            self.assertIsNone(owner.active)
            owner.retire()


    def test_failed_transport_teardown_retires_owner_but_body_fault_does_not(self):
        for fault in ('teardown','body','none'):
            with self.subTest(fault=fault):
                owner=lib.CounterEpochOwner(Mock(),Mock(),2)
                reader=Mock()
                reader.collect.return_value=dict(schema=1,ifindex=7,counters=[100,200])
                events=[]
                @contextmanager
                def transport(*args):
                    events.append('open')
                    try:
                        yield Mock()
                    finally:
                        events.append('close')
                        if fault=='teardown':
                            raise OSError('fixture teardown')
                def use():
                    with epoch.measurement_epoch(owner,'pppoe0',NAMES,LOCAL,
                            Mock(return_value=LOCAL),Mock(return_value=(100,200)),Mock()) as pair:
                        self.assertEqual(pair.counters(),(100,200))
                        if fault=='body':
                            raise ValueError('fixture body')
                with patch.object(counters,'CounterReader',return_value=reader), \
                     patch.object(echo,'freebsd_echo_transport',side_effect=transport), \
                     patch.object(echo,'EchoRounds'):
                    if fault=='none':
                        use()
                    else:
                        with self.assertRaises((ValueError,OSError)):
                            use()
                    self.assertEqual(owner.closed,fault=='teardown')
                    self.assertIsNone(owner.active)
                    self.assertFalse(owner.busy)
                    self.assertEqual(events,['open','close'])
                    if fault=='teardown':
                        with self.assertRaises(ValueError):
                            use()
                        self.assertEqual(events,['open','close'])
                owner.retire()


    def test_finite_pair_factory_pins_current_address_and_consumes_attempt(self):
        for fault in ('none','address','build'):
            with self.subTest(fault=fault):
                owner=lib.CounterEpochOwner(Mock(),Mock(),1)
                events=[]
                observe=Mock(return_value=NEXT)
                if fault=='address':
                    observe.side_effect=ValueError('fixture address')
                @contextmanager
                def owned(*args,**kw):
                    events.append('build')
                    self.assertEqual(kw['max_epochs'],1)
                    if fault=='build':
                        raise ValueError('fixture build')
                    try:
                        yield owner
                    finally:
                        owner.retire()
                pair=Mock()
                @contextmanager
                def measurement(o,interface,names,local,observer,cli,guard):
                    self.assertIs(o,owner)
                    self.assertEqual(local,NEXT)
                    self.assertIs(observer,observe)
                    events.append('pair')
                    yield pair
                guard=Mock()
                with patch.object(epoch,'counter_epoch_owner',side_effect=owned), \
                     patch.object(epoch,'measurement_epoch',side_effect=measurement):
                    factory=epoch.finite_pair_factory(b'fixture','a'*64,observe)
                    if fault=='none':
                        with factory('pppoe0',NAMES,Mock(),guard) as selected:
                            self.assertIs(selected,pair)
                    else:
                        with self.assertRaises(ValueError):
                            with factory('pppoe0',NAMES,Mock(),guard):
                                self.fail('unexpected pair')
                    with self.assertRaisesRegex(ValueError,'already consumed'):
                        with factory('pppoe0',NAMES,Mock(),guard):
                            self.fail('duplicate build')
                observe.assert_called_once_with('pppoe0')
                self.assertEqual(events,[] if fault=='address' else
                                 ['build'] if fault=='build' else ['build','pair'])
