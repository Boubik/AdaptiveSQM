"""Selected shaper contract and stopped profile using synthetic readers."""
from contextlib import contextmanager, nullcontext
from pathlib import Path
import copy
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import native_selected_shaper as selected


class SelectedShaperTests(unittest.TestCase):
    def fixture(self):
        sig=tuple(('target 5ms interval 100ms quantum 1492 limit 1024 flows 1024 ECN',
                   str(q),'fixture',
                   f'q{q} 1024 sl. <dynamic> flows (0 buckets) sched {sid} weight 0 lmax 0 pri 0 droptail')
                  for sid,q in ((10000,10002),(10001,10003)))
        live=((10000,10001),(155.,30.),sig)
        rate=dict(schema=1,ids=[10000,10001],bps=[155000000,30000000],bandwidth_bits=32)
        rows=((1024,0,0,0,0,0,0),)*2
        params=((5000,100000,1,1492,1024,1024),)*2
        shaper=Mock()
        shaper.collect.return_value=(rate,rows)
        fq=Mock()
        fq.collect.return_value=params
        return live,shaper,fq

    def test_exact_native_epoch_is_pinned_and_queries_are_fresh(self):
        live,shaper,fq=self.fixture()
        p=selected.PinnedShaper(live,shaper,fq)
        self.assertTrue(p.read(cli=live)['cli_exact'])
        for _ in range(5):
            p.read()
        self.assertEqual(p.reads,6)
        self.assertEqual(shaper.collect.call_count,12)
        self.assertEqual(fq.collect.call_count,6)
        shaper.collect.assert_called_with(live[0],(10002,10003))
        fq.collect.assert_called_with(live[0])
        p.retire()
        p.retire()
        self.assertIsNone(p.shaper)
        self.assertIsNone(p.fq_reader)
        with self.assertRaises(ValueError):
            p.read()
        self.assertEqual(shaper.collect.call_count,12)

    def test_refuses_unpinned_or_changed_cli_anchor(self):
        live,shaper,fq=self.fixture()
        for cli in (None,(live[0],(154.,30.),live[2])):
            p=selected.PinnedShaper(live,shaper,fq)
            with self.assertRaises(ValueError):
                p.read(cli=cli)
            self.assertTrue(p.closed)
        shaper.collect.assert_not_called()

    def test_rejects_native_drift_including_within_cli_rounding(self):
        for fault in ('rate','rounding','queue','flags','fq','mid_read','schema','reader'):
            with self.subTest(fault=fault):
                live,shaper,fq=self.fixture()
                p=selected.PinnedShaper(live,shaper,fq)
                p.read(cli=live)
                rates,rows=copy.deepcopy(shaper.collect.return_value)
                if fault=='rate':
                    rates['bps'][0]+=2000
                elif fault=='rounding':
                    rates['bps'][0]+=1
                elif fault=='queue':
                    rows=((2048,*rows[0][1:]),rows[1])
                elif fault=='flags':
                    rows=((*rows[0][:6],2),rows[1])
                elif fault=='fq':
                    fq.collect.return_value=((6000,*fq.collect.return_value[0][1:]),fq.collect.return_value[1])
                elif fault=='mid_read':
                    shaper.collect.side_effect=[(rates,rows),(dict(rates,bps=[155000001,30000000]),rows)]
                elif fault=='schema':
                    rates['schema']=True
                else:
                    shaper.collect.side_effect=OSError('private')
                shaper.collect.return_value=(rates,rows)
                with self.assertRaises((ValueError,OSError)):
                    p.read()
                self.assertTrue(p.closed)
                self.assertEqual(p.reads,1)
                with self.assertRaises(ValueError):
                    p.read()

    def test_stopped_profile_has_no_inner_cli_shaper_calls(self):
        live,shaper,fq=self.fixture()
        held=[]
        gate=Mock()
        @contextmanager
        def hold(generation=None):
            if generation is not None:
                self.assertEqual(generation,'gen')
            held.append(True)
            try:
                yield 'gen'
            finally:
                held.pop()
        gate.hold.side_effect=hold
        state=dict(ok=True,fingerprint='private')
        def cli():
            self.assertTrue(held)
            selected.sqm.COMMAND_COUNTS['ipfw']+=3
            return live
        with patch.object(selected.platform,'system',return_value='FreeBSD'), \
             patch.object(selected.os,'geteuid',return_value=0), \
             patch.object(selected.acceptance,'stopped_lease',return_value=nullcontext(Mock())), \
             patch.object(selected.acceptance,'stopped_observation',return_value=state), \
             patch.object(selected.sqm,'COMMAND_COUNTS',{'ipfw':0}), \
             patch.object(selected.sqm,'IFACE','pppoe0'), \
             patch.object(selected.sqm,'route_identity',return_value='route'), \
             patch.object(selected.sqm,'snapshot',side_effect=cli) as snapshot, \
             patch.object(selected,'FirewallEpoch',return_value=gate), \
             patch.object(selected.shadow,'read_source',return_value=b'fixture'), \
             patch.object(selected.native_library,'shaper_library',side_effect=lambda *a:nullcontext(Mock())), \
             patch.object(selected.combined,'ShaperReader',return_value=shaper), \
             patch.object(selected.fq,'FqReader',return_value=fq):
            row=selected.collect(5)
        self.assertTrue(row['ok'],row)
        self.assertEqual(snapshot.call_count,2)
        self.assertEqual(row['shaper_native_reads'],7)
        self.assertEqual(row['shaper_inner_ipfw_commands'],0)
        self.assertEqual(row['shaper_cli_anchor_checks'],2)
        self.assertEqual(shaper.collect.call_count,14)
        self.assertEqual(fq.collect.call_count,7)
        self.assertFalse(row['production_authorization'])
        self.assertFalse(row['native_backend_active'])
        self.assertNotIn('private',str(row))
        self.assertFalse(held)
