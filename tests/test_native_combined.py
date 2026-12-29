"""Combined shadow cross-reader and lifecycle tests."""
from contextlib import contextmanager
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock,patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import native_combined_shadow as combined
from test_native_fq import TEXT,ROW
from test_native_rules import DOWN,UP,ROWS as RULE_ROWS
from test_native_queue import LIVE as QUEUE_LIVE,ROW as QUEUE_ROW

LIVE=(QUEUE_LIVE[0],QUEUE_LIVE[1],((TEXT,'1000',DOWN,QUEUE_LIVE[2][0][3]),
                                 (TEXT,'2000',UP,QUEUE_LIVE[2][1][3])))

IFACE='pppoe0'
TARGETS=('1.1.1.1','8.8.8.8','9.9.9.9')
ADDRESSES=combined.address.cli_addresses('inet 192.0.2.2 --> 192.0.2.1 netmask 0xffffffff')
ROUTES=((IFACE,'192.0.2.1'),)*3


def cli(rx,tx):
    return dict(snapshot=LIVE,routes=ROUTES,addresses=ADDRESSES,counters=(rx,tx),
                rules=tuple((n,k,t) for n,s,e,k,t in RULE_ROWS if e))


def native(rx,tx):
    return dict(routes=tuple((*r,7) for r in ROUTES),
                addresses=(7,ADDRESSES),
                counters=dict(schema=1,ifindex=7,counters=[rx,tx]),
                rates=dict(schema=1,ids=[10,20],bps=[155000000,30000000],bandwidth_bits=32),
                fq=(ROW,ROW),rules=RULE_ROWS,queues=(QUEUE_ROW,QUEUE_ROW))


class CombinedTests(unittest.TestCase):
    def test_reference_revalidates_binding_without_reparsing_flows(self):
        core=combined.sqm
        persistent=Mock(return_value={})
        with patch.object(core,'_snapshot_listings',return_value=('rules','queues','sched')), \
                patch.object(core,'_check_binding_file') as check, patch.object(core,'binding_rules'), \
                patch.object(core,'_inventory_and_snapshot',return_value=({},LIVE)) as parse, \
                patch.object(core,'setup_plan'),patch.object(core,'verify_binding') as validate:
            live,_,anchor=core._measurement_reference(persistent)
            self.assertEqual(core._revalidate_measurement(anchor,persistent),live)
            validate.side_effect=ValueError('binding drift')
            with self.assertRaisesRegex(ValueError,'binding drift'):
                core._revalidate_measurement(anchor,persistent)
            self.assertEqual((parse.call_count,check.call_count,persistent.call_count),(1,3,3))

    def test_measurement_reference_retains_only_the_two_shaping_lines(self):
        from test_inventory import RULES,QUEUES,SCHED
        core=combined.sqm
        rules='00400 allow ip from any to any // private\n'*5000+RULES
        with (patch.object(core,'_snapshot_listings',return_value=(rules,QUEUES,SCHED)) as listing,
              patch.object(core,'_check_binding_file'),patch.object(core,'binding_rules',return_value=None),
              patch.object(core,'IFACE','igc0'),patch.object(core,'_bound_snapshot',return_value=LIVE),
              patch.object(core,'_shaping_lines',wraps=core._shaping_lines) as scan):
            _,text,reference=core._measurement_reference(None)
            self.assertEqual(text,RULES.rstrip())
            self.assertNotIn('private',repr(reference))
            scan.assert_called_once_with(rules)
            for extra in ('700 pipe 12 ip from any to any','// queue 123','777 queue broken'):
                listing.return_value=(rules+extra,QUEUES,SCHED)
                with self.assertRaisesRegex(ValueError,'Additional shaping rules'):
                    core._measurement_reference(None)

    def test_shaper_quarantine_keeps_wan_and_requires_new_window(self):
        import native_light as light
        stats=dict(rounds=0,reads=0,checks=0,fallbacks=0,rule_wall_us=0)
        cfg=Mock(interface=IFACE,targets=TARGETS)
        host=Mock()
        a=light.Light(Mock(),cfg,'f'*64,stats,log=Mock())
        now=[0.]
        mgr=light.Recovery(host,lambda:a,stats,clock=lambda:now[0])
        a.window=Mock(anchor=None)
        a.window.observe.side_effect=ValueError('drift')
        reader=Mock()
        reader.snapshot.return_value=LIVE
        self.assertIsNone(a.measurement_snapshot(reader))
        reader.snapshot.assert_not_called()
        self.assertFalse(a.closed)
        self.assertFalse(a.sparse)
        self.assertEqual(stats['shaper_cli'],1)
        self.assertEqual(a.measurement_snapshot(reader),LIVE)
        now[0]=31.
        mgr.tick(None,None,False)
        self.assertIsNone(a.window)
        with patch.object(light,'RuleWindow') as factory:
            mgr.tick(None,None,True)
            factory.assert_called_once()
            self.assertEqual(stats['recoveries'],0)
            factory.return_value.observe.return_value=LIVE
            self.assertEqual(a.measurement_snapshot(reader),LIVE)
            self.assertEqual(stats['recoveries'],1)
            self.assertTrue(a.sparse)
        now[0]=332.
        mgr.tick(None,None,True)
        self.assertEqual(mgr.delay,30)
        mgr.close()
        self.assertTrue(a.closed)

    def test_counter_budget_requires_continuity_and_recent_route(self):
        import native_light as light
        for changes,verify in (
                ({},False),({'load_streak':59},True),({'last_load_end':97.49},True),
                ({'force_parity':True},True),({'route_reference':75.},True),
                ({'route_reference':86.,'since_reference':7,'reference_at':91.1},False),
                ({'route_reference':85.,'since_reference':8},True),
                ({'route_reference':86.,'since_reference':8},True),
                ({'route_reference':86.,'reference_at':91.},True),
                ({'since_reference':7},True),({'reference_at':92.},True),
                ({'reference_at':101.},True),({'sparse':False},True)):
            with self.subTest(changes=changes):
                adapter=Mock(sparse=True,native_address=True,force_parity=False,
                    load_streak=60,last_load_end=99.,load_at=99.,load_count=0,
                    route_reference=81.,reference_at=94.,since_reference=5,
                    window=None,entry_count=0,route_index=7)
                adapter.configure_mock(**changes)
                adapter.route_due.return_value=False
                adapter.counter.index=7
                adapter.counter.last_bracketed=verify
                adapter.read.return_value=(100,100)
                self.assertEqual(light.Light.begin_load(adapter,None,100.),(100,100))
                adapter.read.assert_called_once_with(None,verify=verify)

    def test_fifth_read_requires_live_primed_path(self):
        import native_light as light
        for changes,verify in (({},False),({'force_parity':True},True),
                ({'since_reference':4},True),({'reference_at':95.},True),
                ({'reference_at':101.},True),({'route_matches':3},True),
                ({'recovery':Mock(stage='pending')},True),({'window':None},True)):
            with self.subTest(changes=changes):
                a=Mock(sparse=True,native_address=True,force_parity=False,load_streak=0,
                    last_load_end=99.,load_at=99.,load_count=0,route_matches=4,
                    route_reference=99.,reference_at=96.,since_reference=3,recovery=None,
                    window=Mock(primed=True),entry_count=0,route_index=7,stats=None)
                a.configure_mock(**changes)
                a.bounded_routes.side_effect=lambda:light.Light.bounded_routes(a)
                a.route_due.return_value=False
                a.counter.index=7
                a.counter.last_bracketed=verify
                a.read.return_value=(100,100)
                self.assertEqual(light.Light.begin_load(a,None,100.),(100,100))
                a.read.assert_called_once_with(None,verify=verify)

    def test_counter_pair_cannot_truncate_the_minimum(self):
        import native_light as light
        for minimum,values in (((1,2),(2,)),((1,),(2,2)),((1,2),(2,2,2)),((1,2),(2,1))):
            a=Mock(closed=False,load_enabled=True,validate=False,force_parity=False,stats=None)
            a.counter.read.return_value=values
            a.counter.last_bracketed=False
            a.counter.failure=None
            self.assertIsNone(light.Light.read(a,minimum,verify=True))
            a.disable.assert_called_once_with('counter','counter')

    def test_short_burst_counter_spacing_needs_two_rule_reads(self):
        import native_light as light
        class Fused:
            def collect_link(self):
                raise AssertionError
        for left,gap,count,forced,fused,expected in (
                (4,8.99,7,False,True,False),(4,9.,7,False,True,True),
                (4,8.,8,False,True,True),(3,8.,7,False,True,True),
                (4,8.,7,True,True,True),(4,8.,7,False,False,True),
                (2,7.99,6,False,True,False),(1,7,6,False,True,True),
                (2,7,6,False,False,True),(2,8,6,False,True,True),
                (2,7,7,False,True,True),(2,7,6,True,True,True)):
            adapter=Mock(sparse=True,native_address=True,force_parity=forced,
                load_streak=4,last_load_end=99.,load_at=99.,load_count=2,
                route_reference=90.,reference_at=100.-gap,since_reference=count,
                route_matches=4,recovery=None,reader=Fused() if fused else object(),
                fuse_next=None,stats=None,window=Mock(primed=True,left=left),
                entry_count=0,route_index=7)
            adapter.route_due.return_value=False
            adapter.bounded_routes.return_value=True
            adapter.counter.index=7
            adapter.counter.last_bracketed=expected
            adapter.read.return_value=(100,100)
            self.assertEqual(light.Light.begin_load(adapter,None,100.),(100,100))
            adapter.read.assert_called_once_with(None,verify=expected)
            self.assertIsNone(adapter.fuse_next)

    def test_fused_counter_headroom_requires_unbroken_evidence(self):
        import native_light as light
        class Fused:
            def collect_link(self):
                raise AssertionError
        for age,left,elapsed,streak,forced,verify in (
                (13,4,9.49,60,False,False),(13,4,9.5,60,False,True),
                (14,4,9.,60,False,True),(13,3,9.,60,False,True),
                (13,4,9.,59,False,True),(13,4,9.,60,True,True),
                (13,4,8.,20,False,False),(13,4,8.,19,False,True)):
            adapter=Mock(sparse=True,native_address=True,force_parity=forced,
                load_streak=streak,last_load_end=99.,load_at=99.,load_count=1,
                route_reference=100.-age,reference_at=100.-elapsed,since_reference=7,
                route_matches=4,recovery=None,reader=Fused(),stats=None,
                window=Mock(primed=True,left=left),entry_count=0,route_index=7)
            adapter.route_due.return_value=False
            adapter.counter.index=7
            adapter.counter.last_bracketed=verify
            adapter.read.return_value=(100,100)
            light.Light.begin_load(adapter,None,100.)
            adapter.read.assert_called_once_with(None,verify=verify)

    def test_mixed_regression_on_strict_tick_reaches_native_reader(self):
        from virtual_native_load import replay
        r=replay('regression',count=532,sparse=True,mixed=True)
        self.assertGreater(r['regression_at'],266)
        self.assertEqual((r['fallbacks'],r['state']),(1,'counter'))

    def test_mixed_drift_after_warmup(self):
        from virtual_native_load import replay
        for fault in ('gateway','index','quorum','regression'):
            with self.subTest(fault=fault):
                r=replay(fault,count=570,sparse=True,mixed=True)
                self.assertEqual(r['fallbacks'],1)
                self.assertEqual(r['controller_frames']+r['discarded'],570)

    def test_periodic_entry_requires_independent_reference_even_if_warm(self):
        import native_light as light
        rules=Mock(inventory=None)
        rules.collect.return_value=RULE_ROWS
        window=light.RuleWindow(rules,IFACE,None,lambda:0)
        window.shaper=Mock()
        listings=(LIVE,DOWN+chr(10)+UP,({},LIVE))
        with patch.object(light.sqm,'BINDING',{}), patch.object(light.sqm,'IFACE',IFACE), \
                patch.object(light.sqm,'_measurement_reference',return_value=listings) as ref, \
                patch.object(light.sqm,'_revalidate_measurement',return_value=LIVE):
            window.observe(None)
            window.observe(None)
            self.assertEqual(ref.call_count,1)
            self.assertEqual(window.observe(None,force_reference=True),LIVE)
            self.assertEqual(ref.call_count,2)
            ref.side_effect=ValueError('scope changed')
            with self.assertRaisesRegex(ValueError,'scope changed'):
                window.observe(None,force_reference=True)
            self.assertEqual(rules.collect.call_count,3)

    def test_sustained_native_rechecks(self):
        import native_light as light
        from virtual_native_load import replay
        row=replay(count=400,sparse=True)
        self.assertEqual((row['controller_frames'],row['fallbacks'],row['route_sets']),(399,0,738))
        self.assertLess(row['simulated_cli_route_calls'],60)
        self.assertTrue(0<row['netstat_calls']<=65)
        self.assertEqual(row['max_counter_gap'],10)
        self.assertEqual(row['max_cli_route_gap'],30)
        for fault in ('gateway','index','quorum','regression'):
            drift=replay(fault,count=240,sparse=True)
            self.assertEqual((drift['fallbacks'],drift['discarded']),(1,2))
        rules,shaper,fq=Mock(),Mock(),Mock()
        rules.inventory=(shaper,fq)
        rules.collect.return_value=RULE_ROWS
        data=native(0,0)
        shaper.collect.return_value=(data['rates'],data['queues'])
        fq.collect.return_value=data['fq']
        window=light.RuleWindow(rules,IFACE,None,lambda:t)
        listings=(LIVE,DOWN+chr(10)+UP,({},LIVE))
        with patch.object(light.sqm,'BINDING',{}), patch.object(light.sqm,'IFACE',IFACE), patch.object(
                light.sqm,'_measurement_reference',return_value=listings) as ref, patch.object(
                light.sqm,'_revalidate_measurement',return_value=LIVE):
            for t in range(60):
                self.assertEqual(window.observe(None,sustained=t>=10),LIVE)
            self.assertEqual((ref.call_count,rules.collect.call_count,shaper.collect.call_count),(5,60,60))
            t=65
            window.observe(None,sustained=False)
            self.assertEqual(ref.call_count,6)
            t=58
            window.observe(None,sustained=True)
            self.assertEqual(ref.call_count,7)
            for t in range(59,78):
                window.observe(None,sustained=True,extended=True)
            self.assertEqual(ref.call_count,7)
            t=78
            window.observe(None,sustained=True,extended=True)
            self.assertEqual(ref.call_count,8)
            t=94
            window.observe(None,sustained=True)
            self.assertEqual(ref.call_count,9)
            # Even with a stationary clock the 19-read cap is independent.
            for _ in range(20):
                window.observe(None,sustained=True,extended=True)
            self.assertEqual(ref.call_count,10)
            window.left=0
            hot=dict(sustained=True,extended=True,continuous=True)
            for _ in range(30):
                window.observe(None,**hot)
            self.assertEqual(ref.call_count,11)
            window.observe(None,**hot)
            self.assertEqual(ref.call_count,12)
            for _ in range(19):
                window.observe(None,**hot)
            # Downgrade expires the extra count even without a clock tick.
            window.observe(None,sustained=True,extended=True)
            self.assertEqual(ref.call_count,13)
            t+=20
            window.observe(None,**hot)
            self.assertEqual(ref.call_count,14)
            t+=30
            window.observe(None,**hot)
            self.assertEqual(ref.call_count,15)
            self.assertEqual(shaper.collect.call_count,rules.collect.call_count)

            # A compulsory paired entry earns one extra native observation.
            window.observe(None,force_reference=True,**hot)
            self.assertEqual(window.left,30)
            for _ in range(30):
                window.observe(None,**hot)
            self.assertEqual(ref.call_count,16)
            window.observe(None,**hot)
            self.assertEqual((ref.call_count,window.left),(17,29))
            window.observe(None,force_reference=True,**hot)
            window.observe(None,sustained=True,extended=True)
            self.assertEqual((window.left,window.paired_credit),(18,0))
            window.observe(None,force_reference=True,**hot)
            t+=30
            window.observe(None,**hot)
            self.assertEqual(ref.call_count,20)

    def test_third_address_comparison_requires_recent_route(self):
        import native_light as light
        for age,count,route,force,retry,expected in (
                (12.99,11,30.,False,None,0),(13,0,30.,False,None,1),
                (5,12,30.,False,None,1),(-1,0,30.,False,None,1),
                (5,0,29.,False,None,1),(5,0,None,False,None,1),
                (5,0,36.,False,None,1),(5,0,31.,True,None,1),
                (5,0,31.,False,Mock(stage='pending'),1)):
            a=Mock(native_address=True,route_index=7,address_anchor=(7,ADDRESSES,'old'),
                   sparse=True,route_matches=2,address_at=30.,address_count=count,
                   route_reference=route,force_parity=force,window=Mock(primed=True),
                   recovery=retry,stats=None)
            a.counter.clock.return_value=30+age
            with (patch.object(light.sqm,'wan_interface_observation',return_value='new') as cli,
                  patch.object(light,'cli_addresses',return_value=ADDRESSES)):
                result=light.Light.address_observation(a,True,(7,ADDRESSES))
                self.assertEqual(cli.call_count,expected)
                self.assertEqual(result,'new' if expected else 'old')
                if not expected:
                    self.assertEqual((a.address_at,a.address_count),(30.,12))
                    with self.assertRaises(ValueError):
                        light.Light.address_observation(a,True,(7,(bytes(17),)))
                    a.address_count=0
                    with self.assertRaises(ValueError):
                        light.Light.address_observation(a,True,(8,ADDRESSES))

    def test_fourth_address_comparison_has_no_sliding_credit(self):
        import native_light as light
        for age,used,force,route,expected in (
                (19.99,28,False,30.,0),(20,0,False,30.,1),
                (1,29,False,30.,1),(1,0,True,30.,1),(-1,0,False,30.,1),
                (1,0,False,None,1),(1,0,False,29.,1),(1,0,False,32.,1)):
            a=Mock(native_address=True,route_index=7,address_anchor=(7,ADDRESSES,'old'),
                   sparse=True,route_matches=3,address_at=30.,address_count=used,route_reference=route,
                   force_parity=force,window=Mock(primed=True),recovery=None,stats=None)
            a.counter.clock.return_value=30+age
            with patch.object(light.sqm,'wan_interface_observation',return_value='new') as cli, \
                    patch.object(light,'cli_addresses',return_value=ADDRESSES):
                result=light.Light.address_observation(a,True,(7,ADDRESSES))
                self.assertEqual(cli.call_count,expected)
                self.assertEqual(result,'new' if expected else 'old')
                if not expected:
                    self.assertEqual((a.address_at,a.address_count),(30.,29))
                    with self.assertRaises(ValueError):
                        light.Light.address_observation(a,True,(8,ADDRESSES))

    def test_mixed_route_warmup_and_expiry(self):
        import native_light as light
        adapter=Mock(route_reference=10.,entry_count=0,load_streak=0,
                     sparse=True,native_address=True,force_parity=False)
        for matches,limit in ((1,10),(2,15),(3,20),(4,27)):
            adapter.route_matches=matches
            adapter.entry_count=limit-2
            adapter.counter.clock.return_value=10.+limit-.001
            self.assertFalse(light.Light.route_due(adapter))
            adapter.entry_count+=1
            self.assertTrue(light.Light.route_due(adapter))
            adapter.entry_count=0
            adapter.counter.clock.return_value=10.+limit
            self.assertTrue(light.Light.route_due(adapter))
        adapter.counter.clock.return_value=9.
        self.assertTrue(light.Light.route_due(adapter))
        adapter.counter.clock.return_value=20.
        adapter.sparse=False
        self.assertTrue(light.Light.route_due(adapter))

    def test_third_epoch_alignment_requires_verified_load_and_spare_capacity(self):
        import native_light as light
        w=Mock(primed=True,mixed_matches=2,left=14)
        a=Mock(route_reference=1.,entry_count=9,load_streak=2,sparse=True,window=w,
               native_address=True,force_parity=False,recovery=None,route_matches=3)
        a.counter.clock.return_value=21.999
        self.assertFalse(light.Light.route_due(a,loading=True))
        self.assertTrue(light.Light.route_due(a))
        for obj,key,value in ((a,'entry_count',10),(w,'left',13),(w,'primed',False),
                              (w,'mixed_matches',1),(w,'reference',None),(w,'shaper',None),
                              (a,'force_parity',True),(a,'recovery',Mock(stage='wan'))):
            with patch.object(obj,key,value):
                self.assertTrue(light.Light.route_due(a,loading=True),key)
        a.counter.clock.return_value=22.
        self.assertTrue(light.Light.route_due(a,loading=True))
        self.assertEqual(a.route_reference,1.)

    def test_fourth_route_comparison_must_succeed_before_renewal(self):
        import native_light as light
        w=Mock(primed=True)
        a=Mock(window=w,route_matches=3,sparse=True,force_parity=False,recovery=None,
               native_address=True,stats=None,entry_count=10)
        a.route_due.return_value=False
        a.load_route.return_value=False
        self.assertFalse(light.Light.boundary_route(a,True,prior=24))
        a.load_route.assert_called_once_with(True)
        self.assertEqual(a.entry_count,10)
        a.load_route.return_value=True
        for obj,key,value in ((w,'primed',False),(w,'reference',None),(w,'shaper',None),
                              (a,'native_address',False),(a,'route_matches',2),
                              (a,'recovery',Mock(stage='wan'))):
            with patch.object(obj,key,value):
                self.assertTrue(light.Light.boundary_route(a,True,prior=24))
                a.load_route.assert_called_with(False)

    def test_steady_reference_counts_and_sparse_expiry(self):
        from virtual_flow_cost import periodic,references
        self.assertEqual(references(True,3)['cli_triplets'],35)
        self.assertEqual(references(True,1)['cli_triplets'],16)
        p=periodic()
        self.assertLessEqual(p["modeled_netstat"],87)
        self.assertLessEqual(p["adapter_netstat"],69)
        self.assertLessEqual(p["max_counter_gap"],10)
        self.assertEqual((p["route_commands"],p["route_observations"]),(141,1274))
        self.assertEqual((p['paired'],p['frames'],p['observations'],p['cli_triplets'],p['fallbacks']),
                         (20,649,674,44,0))
        self.assertLessEqual(p["modeled_ifconfig"],47)
        strict=periodic(strict_calibration=True)
        for k in ('frames','observations','route_observations','modeled_netstat','fallbacks','discarded'):
            self.assertEqual(p[k],strict[k],k)
        for k,delta in (('modeled_ifconfig',10),('cli_triplets',10),('route_commands',30)):
            self.assertEqual(strict[k]-p[k],delta,k)

    def test_paired_periodic_endpoint_and_one_cycle_dip(self):
        from virtual_flow_cost import periodic
        dip=periodic(450,pulse=5)
        self.assertEqual((dip['frames'],dip['observations'],dip['fallbacks']),(449,538,0))
        self.assertLessEqual(dip['cli_triplets'],55)
        self.assertLessEqual(dip['max_cli_gap'],30)
        for cause,pulse in (('periodic_index',0),('dip_shaper',5)):
            row=periodic(450,pulse=pulse,fault=cause)
            self.assertEqual((row['fallbacks'],row['discarded'],row['frames']),(1,2,448))

    def test_exhausted_dip_parity_preserves_both_boundaries(self):
        from virtual_flow_cost import periodic
        for step,limit in ((1100,70),(1450,77)):
            row=periodic(450,pulse=5,step_ms=step)
            self.assertLessEqual(row['cli_triplets'],limit)
            self.assertEqual((row['frames'],row['fallbacks']),(449,0))
        for fault in ('dip_pair_entry','dip_pair_exit','third_entry','third_exit'):
            row=periodic(450,pulse=5,fault=fault)
            self.assertEqual((row['fallbacks'],row['discarded'],row['frames']),(1,2,448),fault)

    def test_mixed_route_tier_carries_only_verified_identity(self):
        import native_light as light
        adapter=Mock(route_reference=1.,entry_count=0,load_streak=16,route_matches=4,
                     sparse=True,native_address=True,force_parity=False)
        adapter.counter.clock.return_value=27.99
        due=lambda:light.Light.route_due(adapter,sustained=True)
        self.assertFalse(due())
        for field in ('sparse','native_address','force_parity'):
            with patch.object(adapter,field,not getattr(adapter,field)):
                self.assertTrue(due())
        adapter.counter.clock.return_value=28.
        self.assertTrue(due())

    def test_extended_route_poll_requires_primed_window(self):
        import native_light as light
        a=Mock(route_reference=1.,entry_count=0,load_streak=4,route_matches=4,
               sparse=True,native_address=True,force_parity=False,recovery=None,
               window=Mock(primed=True))
        a.bounded_routes.side_effect=lambda:light.Light.bounded_routes(a)
        a.counter.clock.return_value=30.99
        self.assertFalse(light.Light.route_due(a))
        for obj,field,value in ((a,'recovery',Mock(stage='pending')),(a.window,'primed',False),
                                (a.window,'reference',None),(a,'entry_count',29)):
            with patch.object(obj,field,value):
                self.assertTrue(light.Light.route_due(a))
        a.counter.clock.return_value=31.
        self.assertTrue(light.Light.route_due(a))

    def test_calibration_rejects_exit_drift_without_dispatch(self):
        from virtual_flow_cost import periodic
        for cause in ('calibration_shaper','calibration_wan','calibration_reload'):
            with self.subTest(cause=cause):
                row=periodic(150,fault=cause)
                self.assertEqual((row['frames'],row['discarded'],row['fallbacks']),(149,1,1))

    def test_cold_topology_mismatch_discards_before_load(self):
        from virtual_flow_cost import periodic
        row=periodic(150,fault='cold_shaper')
        self.assertEqual((row['references'],row['fallbacks']),(1,1))
        self.assertEqual((row['frames'],row['discarded']),(149,1))

    def test_transition_followup_retains_both_boundaries(self):
        from virtual_flow_cost import periodic
        row=periodic(1000,mixed=True)
        self.assertEqual((row['frames'],row['fallbacks']),(971,0))
        self.assertEqual((row['route_observations'],row['observations']),(830,498))
        self.assertLessEqual(row['max_cli_gap'],30)
        self.assertLessEqual(row['adapter_ifconfig'],44)
        self.assertLessEqual(row['modeled_ifconfig'],58)
        self.assertLessEqual(row['adapter_netstat'],113)
        self.assertLessEqual(row['modeled_netstat'],178)
        self.assertLessEqual(row['max_counter_gap'],12)
        self.assertLessEqual(row['cli_triplets'],62)
        self.assertLessEqual(row['route_commands'],204)
        for cause in ('gateway','index','quorum'):
            with self.subTest(cause=cause):
                self.assertEqual(periodic(400,mixed=True,fault=cause)['fallbacks'],1)

    def test_immediate_transition_requires_current_checked_window(self):
        import native_light as light
        w=Mock(primed=True,left=2,checked_at=10.)
        w.clock.return_value=12.5
        a=Mock(transition_reference=10.,window=w,sparse=True,force_parity=False,recovery=None)
        test=lambda:light.Light.fresh_transition_reference(a,11.)
        self.assertTrue(test())
        for obj,key,bad in ((a,'force_parity',True),(a,'transition_reference',9.),
                            (a,'recovery',Mock(stage='shaper')),(a,'sparse',False),
                            (w,'reference',None),(w,'left',1),(w,'primed',False)):
            with patch.object(obj,key,bad):
                self.assertFalse(test())
        for bad in (10.99,12.501):
            w.clock.return_value=bad
            self.assertFalse(test())

    def test_second_burst_requires_two_matches_and_bounded_age(self):
        import native_light as light
        w=Mock(primed=True,left=2,checked_at=10.,mixed_matches=2)
        w.clock.return_value=19.5
        a=Mock(transition_reference=None,transition_epoch=10.,window=w,
               sparse=True,force_parity=False,recovery=None)
        test=lambda:light.Light.mixed_transition_reference(a,18.)
        self.assertTrue(test())
        for obj,key,bad in ((a,'force_parity',True),(a,'transition_reference',10.),
                            (a,'transition_epoch',9.),(a,'recovery',Mock(stage='shaper')),
                            (a,'sparse',False),(w,'mixed_matches',1),(w,'anchor',None),
                            (w,'shaper',None),(w,'reference',None),(w,'left',1),(w,'primed',False)):
            with patch.object(obj,key,bad):
                self.assertFalse(test())
        for bad in (17.99,19.501):
            w.clock.return_value=bad
            self.assertFalse(test())

    def test_extended_burst_requires_fresh_route_and_mature_pair(self):
        import native_light as light
        w=Mock(primed=True,left=2,checked_at=10.,mixed_matches=3,long_window=False)
        w.clock.return_value=24.5
        a=Mock(transition_reference=None,transition_epoch=10.,window=w,
               sparse=True,force_parity=False,recovery=None,route_matches=4,
               route_reference=8.,native_address=True)
        a.bounded_routes.side_effect=lambda:light.Light.bounded_routes(a)
        a.burst_window.side_effect=lambda now:light.Light.burst_window(a,now)
        test=lambda:light.Light.mixed_transition_reference(a,23.)
        self.assertTrue(test())
        for obj,key,bad in ((a,'force_parity',True),(a,'native_address',False),
                            (a,'route_reference',-5.5),(a,'route_reference',25.),
                            (a,'route_matches',3),(a,'recovery',Mock(stage='wan')),
                            (w,'mixed_matches',2),(w,'long_window',True),(w,'left',1)):
            with patch.object(obj,key,bad):
                self.assertFalse(test())
        w.clock.return_value=24.501
        self.assertFalse(test())
        self.assertTrue(light.Light.anchored_shaper(a))
        w.clock.return_value=25.
        self.assertFalse(light.Light.anchored_shaper(a))

    def test_late_burst_requires_new_route_and_remaining_budget(self):
        import native_light as light
        w=Mock(primed=True,left=4,checked_at=10.,mixed_matches=3,long_window=False)
        a=Mock(transition_reference=None,transition_epoch=10.,window=w,
               sparse=True,force_parity=False,recovery=None,route_matches=4,
               route_reference=11.,entry_count=19,native_address=True)
        for key in ('bounded_routes','burst_window','late_burst','fresh_burst_route'):
            getattr(a,key).side_effect=getattr(light.Light,key).__get__(a)
        w.clock.return_value=29.5
        check=lambda:light.Light.mixed_transition_reference(a,29.)
        self.assertTrue(check())
        for obj,key,bad in ((a,'force_parity',True),(a,'native_address',False),
                            (a,'route_reference',9.99),(a,'route_reference',30.),
                            (a,'entry_count',20),(a,'recovery',Mock(stage='shaper')),
                            (w,'mixed_matches',2),(w,'long_window',True),(w,'left',3)):
            with patch.object(obj,key,bad):
                self.assertFalse(check())
                self.assertFalse(light.Light.anchored_shaper(a))
        w.clock.return_value=29.501
        self.assertFalse(check())
        w.clock.return_value=30.
        self.assertFalse(light.Light.anchored_shaper(a))

        a.entry_count=17
        a.route_reference=22.
        w.left=6
        w.clock.return_value=31.5
        self.assertTrue(check())
        for obj,key,bad in ((a,'entry_count',18),(a,'route_reference',21.5),(w,'left',5)):
            with patch.object(obj,key,bad):
                self.assertFalse(check())
                self.assertFalse(light.Light.anchored_shaper(a))
        w.clock.return_value=31.501
        self.assertFalse(check())
        w.clock.return_value=32.
        self.assertFalse(light.Light.anchored_shaper(a))

    def test_second_burst_preserves_native_coverage(self):
        from virtual_flow_cost import periodic
        row=periodic(650,pulse=20)
        self.assertEqual((row['frames'],row['observations'],row['fallbacks']),(619,249,0))
        self.assertLessEqual(row['cli_triplets'],44)
        self.assertLessEqual(row['max_cli_gap'],30)
        for cause in ('extended_entry','extended_exit'):
            failed=periodic(650,pulse=20,fault=cause)
            self.assertEqual(failed['fallbacks'],1)
            self.assertEqual(failed['frames']+failed['discarded'],650)

    def test_mixed_edges_keep_both_kernel_reads_and_refuse_drift(self):
        from virtual_flow_cost import periodic
        for pulse,ipfw,route,frames,obs in ((7,57,126,389,454),(14,42,129,419,244)):
            row=periodic(450,pulse=pulse)
            self.assertEqual((row['frames'],row['observations'],row['fallbacks']),(frames,obs,0))
            self.assertLessEqual(row['cli_triplets'],ipfw)
            self.assertLessEqual(row['route_commands'],route)
            self.assertLessEqual(row['max_cli_gap'],30)
        for cause in ('edge_entry','edge_exit'):
            failed=periodic(450,pulse=7,fault=cause)
            self.assertEqual(failed['fallbacks'],1,cause)
            self.assertEqual(failed['frames']+failed['discarded'],450)

    def test_mature_transition_renews_before_expensive_followup(self):
        from virtual_flow_cost import periodic
        row=periodic(450,pulse=19)
        self.assertEqual((row['frames'],row['observations'],row['route_observations'],row['fallbacks']),
                         (428,186,254,0))
        self.assertLessEqual(row['cli_triplets'],44)
        self.assertLessEqual(row['route_commands'],123)
        for cause in ('mature_entry','mature_exit','gateway','index','quorum'):
            with self.subTest(cause=cause):
                failed=periodic(450,pulse=19,fault=cause)
                self.assertEqual(failed['fallbacks'],1)
                self.assertEqual(failed['frames']+failed['discarded'],450)

    def test_late_bursts_keep_native_observations_and_reject_drift(self):
        from virtual_flow_cost import periodic
        row=periodic(750,pulse=15)
        self.assertEqual((row['frames'],row['observations'],row['fallbacks']),(701,369,0))
        self.assertLessEqual(row['cli_triplets'],60)
        self.assertLessEqual(row['route_commands'],186)
        self.assertLessEqual(row['max_cli_gap'],30)
        for cause in ('late_entry','late_exit','gateway','index','quorum'):
            with self.subTest(cause=cause):
                failed=periodic(750,pulse=15,fault=cause)
                self.assertEqual(failed['fallbacks'],1)
                self.assertEqual(failed['frames']+failed['discarded'],750)

    def test_crossing_counter_parity_keeps_both_boundaries(self):
        from virtual_flow_cost import periodic
        row=periodic(600,pulse=12)
        self.assertEqual((row['observations'],row['frames'],row['discarded']),(363,552,48))
        self.assertEqual(row['fallbacks'],0)
        for key,budget in dict(cli_triplets=70,modeled_ifconfig=63,adapter_netstat=97,modeled_netstat=165,
                               route_commands=189,max_cli_gap=30,max_counter_gap=11).items():
            self.assertLessEqual(row[key],budget,key)
        for fault in ('cross_gateway','cross_shaper','cross_index'):
            with self.subTest(fault=fault):
                failed=periodic(250,pulse=12,fault=fault)
                self.assertEqual(failed['fallbacks'],1)
                self.assertEqual(failed['frames']+failed['discarded'],250)

    def test_irregular_load_keeps_independent_checks(self):
        from virtual_flow_cost import periodic
        row=periodic(1000,pulse=(11,16,12,17,20,13))
        self.assertEqual((row['frames'],row['discarded'],row['fallbacks']),(935,65,0))
        self.assertEqual((row['observations'],row['route_observations']),(487,684))
        self.assertLessEqual(row['cli_triplets'],68)
        self.assertLessEqual(row['route_commands'],210)
        self.assertLessEqual(row['max_cli_gap'],30)

    def test_repeated_short_bursts_keep_frames_and_detect_drift(self):
        from virtual_flow_cost import periodic
        row=periodic(550,pulse=11)
        self.assertEqual((row['frames'],row['discarded'],row['fallbacks']),(502,48,0))
        self.assertLessEqual(row['cli_triplets'],64)
        self.assertLessEqual(row['route_commands'],180)
        self.assertLessEqual(row['max_cli_gap'],30)
        for cause in ('burst_entry','burst_exit'):
            with self.subTest(cause=cause):
                row=periodic(550,pulse=11,fault=cause)
                self.assertEqual(row['fallbacks'],1)
                self.assertEqual(row['frames']+row['discarded'],550)

    def test_second_burst_rejects_drift_at_either_boundary(self):
        from virtual_flow_cost import periodic
        for cause in ('mixed_entry','mixed_exit'):
            with self.subTest(cause=cause):
                result=periodic(400,mixed=True,fault=cause)
                self.assertEqual(result['fallbacks'],1)
                self.assertEqual(result['frames']+result['discarded'],400)
                self.assertGreaterEqual(result['discarded'],3)

    def test_followup_drift_never_dispatches_affected_round(self):
        from virtual_flow_cost import periodic
        row=periodic(200,mixed=True,fault='follow_shaper')
        self.assertEqual(row['fallbacks'],1)
        self.assertEqual(row['frames']+row['discarded'],200)
        self.assertGreaterEqual(row['discarded'],3)

    def test_hot_routes_expire_on_time_count_or_streak_loss(self):
        import native_light as light
        adapter=Mock(route_reference=1.,entry_count=18,load_streak=16)
        adapter.counter.clock.return_value=20.99
        due=lambda:light.Light.route_due(adapter,sustained=True)
        self.assertFalse(due())
        adapter.entry_count=19
        self.assertTrue(due())
        adapter.entry_count=1
        adapter.counter.clock.return_value=21.
        self.assertTrue(due())
        adapter.counter.clock.return_value=16.
        adapter.load_streak=60
        adapter.entry_count=28
        adapter.counter.clock.return_value=30.99
        self.assertFalse(due())
        adapter.entry_count=29
        self.assertTrue(due())
        adapter.entry_count=1
        adapter.counter.clock.return_value=31.
        self.assertTrue(due())
        adapter.counter.clock.return_value=16.
        adapter.load_streak=15
        self.assertTrue(due())
        adapter.counter.clock.return_value=0.
        self.assertTrue(due())

    def test_reference_projection_accepts_warm_series_only(self):
        import native_light as light
        row=dict(rounds=10,reads=20,checks=10,fallbacks=0,state='active',load_rounds=0,
                 route_sets=0,light_route_sets=8,light_cli_sets=2,address_reads=10,address_references=2)
        def project(**diff):
            return light.sqm.project_native_light(dict(native_light=dict(row,**diff)))
        self.assertIsNotNone(project())
        self.assertIsNone(project(light_route_sets=9))
        self.assertIsNone(project(light_cli_sets=1,light_route_sets=4))

    def test_quiet_route_alignment_keeps_real_deadline_and_failure_path(self):
        import native_light as light
        def check(at,*,entries=5,remaining=8,matched=3,reject=False):
            a=Mock(sparse=True,native_address=True,light_verified=2,route_matches=4,
                   light_reference_at=1.,route_reference=1.,entry_count=entries,
                   light_since_reference=1,force_parity=False,recovery=None,stats=None)
            a.window=Mock(mixed_matches=matched,left=remaining,primed=True)
            a.bounded_routes.side_effect=lambda:light.Light.bounded_routes(a)
            a.counter.last_bracketed=True
            a.counter.last_read_at=at
            a.load_route.return_value=not reject
            self.assertEqual(light.Light.verify_light_path(a),not reject)
            self.assertTrue(a.load_route.call_args.kwargs['telemetry'])
            if reject or not a.load_route.call_args.args[0]:
                self.assertEqual(a.light_reference_at,1.)
            return a.load_route.call_args.args[0]
        self.assertFalse(check(30.999))
        self.assertTrue(check(31.))
        self.assertTrue(check(.5))
        self.assertTrue(check(30.,remaining=1))
        self.assertTrue(check(30.,matched=2))
        self.assertTrue(check(30.,entries=8))
        self.assertFalse(check(30.,reject=True))

    def test_telemetry_cli_latency_cannot_create_newer_load_evidence(self):
        import native_light as light
        a=Mock(closed=False,load_enabled=True,interface=IFACE,hosts=TARGETS,
               ip=None,path_key=None,parsed_address=None,route='verified',
               route_matches=3,route_index=7,stats=None)
        a.address_observation.return_value='inet 192.0.2.2'
        a.routes.collect_set.return_value=native(100,200)['routes']
        a.counter.index=7
        a.counter.last_read_at=2.
        a.counter.clock.return_value=2.1
        with patch.object(light.sqm,'IFACE',IFACE),patch.object(light.sqm,'TARGETS',TARGETS), \
                patch.object(light.hashlib,'sha256') as digest, \
                patch.object(light.sqm,'route_from_observation',return_value='verified'):
            digest.return_value.hexdigest.return_value='verified'
            self.assertTrue(light.Light._load_route(a,True,telemetry=True))
            self.assertEqual(a.route_reference,2.)
            self.assertTrue(light.Light._load_route(a,True))
            self.assertEqual(a.route_reference,2.1)
            self.assertEqual(a.routes.collect_set.call_count,2)

    def test_newer_load_route_covers_one_mature_telemetry_check(self):
        import native_light as light
        for age,left,matched,entries,expected in (
                (26.99,4,3,11,False),(27.,4,3,11,True),(26.,3,3,11,True),
                (26.,4,2,11,True),(26.,4,3,12,True)):
            a=Mock(sparse=True,native_address=True,light_verified=2,route_matches=4,
                   light_reference_at=1.,route_reference=5.,entry_count=entries,
                   light_since_reference=4,force_parity=False,recovery=None,stats={})
            a.window=Mock(mixed_matches=matched,left=left,primed=True,checked_at=4.)
            a.bounded_routes.side_effect=lambda:light.Light.bounded_routes(a)
            a.counter.last_bracketed=True
            a.counter.last_read_at=5.+age
            a.load_route.return_value=True
            self.assertTrue(light.Light.verify_light_path(a))
            a.load_route.assert_called_once_with(expected,telemetry=True)
            if not expected:
                self.assertEqual(a.light_reference_at,5.)
                self.assertEqual(a.stats['light_shared_sets'],1)
                a.light_since_reference=4
                self.assertTrue(light.Light.verify_light_path(a))
                a.load_route.assert_called_with(True,telemetry=True)

    def test_quiet_burst_cost_and_index_fault(self):
        from virtual_flow_cost import periodic
        for pulse,routes,counters,frames in ((20,129,113,524),(40,141,104,525)):
            r=periodic(550,pulse=pulse)
            self.assertEqual((r['frames'],r['fallbacks']),(frames,0))
            self.assertLessEqual(r['route_commands'],routes)
            self.assertLessEqual(r['modeled_netstat'],counters)
            self.assertLessEqual(r['max_cli_gap'],30.)
        for fault in ('first_index','first_exit'):
            r=periodic(160,pulse=40,fault=fault)
            self.assertEqual((r['fallbacks'],r['discarded'],r['frames']),(1,3,157))
        for fault in ('second_index','second_exit'):
            r=periodic(160,pulse=20,fault=fault)
            self.assertEqual(r['fallbacks'],1)
            self.assertEqual(r['frames']+r['discarded'],160)

    def test_light_reference_limits_and_clock_reset(self):
        import native_light as light
        adapter=Mock(sparse=True,native_address=True,light_verified=0,light_reference_at=None,
                     route_reference=None,light_since_reference=0,stats=None)
        adapter.counter.last_bracketed=True
        adapter.load_route.return_value=True
        checks=[]
        for t in [*range(14),43,42]:
            adapter.counter.last_read_at=t
            self.assertTrue(light.Light.verify_light_path(adapter))
            if adapter.load_route.call_args.args[0]:
                checks.append(t)
        self.assertEqual(checks,[0,3,8,13,43,42])
        self.assertEqual(adapter.load_route.call_count,16)
        adapter.counter.last_bracketed=False
        self.assertFalse(light.Light.verify_light_path(adapter))
        adapter.disable.assert_called_once_with('wan','bracket')

    def test_native_window_exact_inventory_and_drift(self):
        import native_light as light
        rules,shaper,fq=Mock(),Mock(),Mock()
        rules.inventory=(shaper,fq)
        rules.collect.return_value=RULE_ROWS
        row=native(0,0)
        shaper.collect.return_value=(row['rates'],row['queues'])
        fq.collect.return_value=row['fq']
        stats=dict(rule_checks=0,rule_reads=0,shaper_fast_reads=0)
        window=light.RuleWindow(rules,IFACE,stats,lambda:0)
        listings=(LIVE,DOWN+chr(10)+UP,({},LIVE))
        with patch.object(light.sqm,'BINDING',{}), patch.object(light.sqm,'IFACE',IFACE), \
                patch.object(light.sqm,'_measurement_reference',return_value=listings) as ref, \
                patch.object(light.sqm,'_revalidate_measurement',return_value=LIVE) as verify, \
                patch.object(light.sqm,'run') as cli_run:
            for _ in range(11):
                self.assertEqual(window.observe(None),LIVE)
            self.assertEqual((ref.call_count,verify.call_count,shaper.collect.call_count,fq.collect.call_count),(2,9,11,11))
            self.assertEqual(stats['shaper_fast_reads'],9)
            for _ in range(19):
                self.assertEqual(window.observe(None),LIVE)
            self.assertEqual((ref.call_count,verify.call_count,rules.collect.call_count),(2,28,30))
            window.observe(None)
            self.assertEqual(ref.call_count,3)
            for instant in (10.,14.99,15.,19.99):
                window.clock=lambda:instant
                window.observe(None)
                self.assertEqual(ref.call_count,3)
            window.clock=lambda:20.
            window.observe(None)
            self.assertEqual(ref.call_count,4)
            window.clock=lambda:0.
            window.observe(None)
            self.assertEqual(ref.call_count,5)
            cli_run.assert_not_called()
            for field in ('rate','weight','flags','fq'):
                bad=native(0,0)
                if field=='rate':
                    bad['rates']['bps'][0]+=1
                elif field=='fq':
                    bad['fq']=((5001,*ROW[1:]),ROW)
                else:
                    q=list(QUEUE_ROW)
                    q[3 if field=='weight' else 6]+=2
                    bad['queues']=(tuple(q),QUEUE_ROW)
                shaper.collect.return_value=(bad['rates'],bad['queues'])
                fq.collect.return_value=bad['fq']
                with self.assertRaises(ValueError):
                    window.observe(None)
            self.assertEqual(verify.call_count,32)
            adapter=Mock(window=window)
            self.assertTrue(light.Light.anchored_shaper(adapter))
            window.clock=lambda:11.
            self.assertTrue(light.Light.renewable_shaper(adapter))
            window.clock=lambda:-1.
            self.assertFalse(light.Light.renewable_shaper(adapter))
            for t in (10.,-1.):
                window.clock=lambda:t
                self.assertFalse(light.Light.anchored_shaper(adapter))
            window.clock=lambda:0.
            window.left=0
            self.assertFalse(light.Light.anchored_shaper(adapter))


    def test_core_snapshot_with_rules_preserves_verification_and_single_triplet(self):
        core=combined.sqm
        stats=[]
        persistent=Mock()
        with patch.object(core,'run',side_effect=['rules','queues','schedulers']) as run, \
                patch.object(core,'_verify_snapshot_text',return_value=LIVE) as verify:
            self.assertEqual(core.snapshot_with_rules(stats,persistent_reader=persistent),(LIVE,'rules'))
            verify.assert_called_once_with('rules','queues','schedulers',stats,persistent)
            self.assertEqual([c.args for c in run.call_args_list],
                [('/sbin/ipfw','list'),('/sbin/ipfw','queue','show'),('/sbin/ipfw','sched','show')])
        with patch.object(core,'run',side_effect=['rules','queues','schedulers']), \
                patch.object(core,'_verify_snapshot_text',side_effect=ValueError('unsafe binding')):
            with self.assertRaisesRegex(ValueError,'unsafe binding'):
                core.snapshot_with_rules()
        with patch.object(core,'snapshot_with_rules',return_value=(LIVE,'rules')) as read:
            self.assertEqual(core.snapshot(stats,persistent_reader=persistent),LIVE)
            read.assert_called_once_with(stats,persistent_reader=persistent)

    def test_cli_reuses_verified_rule_listing_without_extra_ipfw_call(self):
        with patch.object(combined.sqm,'snapshot_with_rules',return_value=(LIVE,DOWN+'\n'+UP)) as snapshot, \
                patch.object(combined.route,'cli_route',side_effect=ROUTES), \
                patch.object(combined.sqm,'wan_interface_observation',
                    return_value='inet 192.0.2.2 --> 192.0.2.1 netmask 0xffffffff'), \
                patch.object(combined.sqm,'parse_counters',return_value=(100,200)), \
                patch.object(combined.sqm,'run',return_value='counter fixture') as run:
            self.assertEqual(combined.cli(IFACE,TARGETS),cli(100,200))
            snapshot.assert_called_once_with()
            run.assert_called_once_with('/usr/bin/netstat','-ibn','-I',IFACE)

    def test_fused_shaper_one_read_per_batch_and_no_fallback(self):
        lib=Mock()
        lib.asqm_shaper_abi.return_value=1
        def read(d,u,dq,uq,rates,params):
            self.assertEqual((d,u,dq,uq),(10,20,1000,2000))
            rates[:]=[155000000,30000000]
            params[:]=QUEUE_ROW+QUEUE_ROW
            return 0
        lib.asqm_read_shaper.side_effect=read
        readers={k:Mock() for k in ('route','address','counter','fq','rules')}
        readers['shaper']=combined.ShaperReader(lib)
        readers['route'].collect_set.return_value=native(110,210)['routes']
        for name,field in (('address','addresses'),('counter','counters'),('fq','fq'),('rules','rules')):
            readers[name].collect.return_value=native(110,210)[field]
        readers['counter'].collect_link.return_value=(native(110,210)['counters'],(7,ADDRESSES))
        self.assertEqual(combined.native(readers,IFACE,TARGETS,LIVE),native(110,210))
        readers['rules'].collect.assert_called_once_with(LIVE,IFACE)
        lib.asqm_read_shaper.assert_called_once()
        lib.asqm_read_shaper.side_effect=None
        lib.asqm_read_shaper.return_value=-1
        with self.assertRaises(ValueError):
            combined.native(readers,IFACE,TARGETS,LIVE)
        self.assertEqual(lib.asqm_read_shaper.call_count,2)
        self.assertEqual(readers['counter'].collect_link.call_count,1)
        self.assertNotIn('queues',dict((name,wrapper) for name,_,wrapper in combined.READERS))

    def test_burst_rejects_transient_drift_and_regression(self):
        def run(rows):
            return combined.verified_burst(rows,cli(100,200),cli(150,250),LIVE,IFACE)
        self.assertEqual(run([native(110,210),native(130,230)])[0][0],7)
        for middle in (native(109,220),native(120,209),
                       dict(native(120,220),rules=((100,1,1,1,1000),RULE_ROWS[1]))):
            with self.assertRaises(ValueError):
                run([native(110,210),middle,native(130,230)])
        with self.assertRaises(ValueError):
            run([])

    def test_all_readers_agree_on_one_interface(self):
        first,last=cli(100,200),cli(120,220)
        observed=native(110,210)
        key,check=combined.compare(first,observed,last,LIVE,IFACE)
        self.assertEqual(key[0],7)
        self.assertEqual(key[3],(155000000,30000000))
        self.assertTrue(check['cli_exact'])
        for field,value in (
            ('routes',((*ROUTES[0],8),(*ROUTES[1],7),(*ROUTES[2],7))),
            ('addresses',(8,ADDRESSES)),
            ('counters',dict(schema=1,ifindex=7,counters=[121,210])),
            ('fq',((5001,*ROW[1:]),ROW)),
            ('rules',(*RULE_ROWS,(300,2,0,1,1000))),
            ('queues',((51,*QUEUE_ROW[1:]),QUEUE_ROW)),
            ('rates',dict(schema=1,ids=[10,20],bps=[156000000,30000000],bandwidth_bits=32))):
            with self.subTest(field=field),self.assertRaises(ValueError):
                combined.compare(first,dict(observed,**{field:value}),last,LIVE,IFACE)

    def test_combined_lease_and_exact_epoch(self):
        for kind in ('ok','rate','index','regression','route','state','lease','rule_set','queue_flags'):
            with self.subTest(kind=kind):
                held=[]
                @contextmanager
                def lease():
                    if kind=='lease':
                        raise BlockingIOError('fixture')
                    held.append(True)
                    try:
                        yield lambda:self.assertTrue(held)
                    finally:
                        held.pop()
                state=dict(ok=True,fingerprint='a'*64)
                cli_rows=[cli(100,200),cli(120,220),cli(130,230),cli(150,250)]
                observations=[native(110,210),native(140,240)]
                if kind=='rate':
                    observations[-1]['rates']['bps'][0]+=1
                if kind=='index':
                    observations[-1]['addresses']=(8,ADDRESSES)
                    observations[-1]['counters']['ifindex']=8
                    observations[-1]['routes']=tuple((*r,8) for r in ROUTES)
                if kind=='rule_set':
                    observations[-1]['rules']=((100,1,1,1,1000),RULE_ROWS[1])
                if kind=='queue_flags':
                    observations[-1]['queues']=((*QUEUE_ROW[:6],2),QUEUE_ROW)
                if kind=='regression':
                    cli_rows[-2]=cli(119,219)
                routes=['b'*64]*5
                if kind=='route':
                    routes[-1]='c'*64
                def read_cli(*args):
                    self.assertTrue(held)
                    return cli_rows.pop(0)
                def read_native(*args):
                    self.assertTrue(held)
                    return observations.pop(0)
                with patch.object(combined.acceptance,'stopped_lease',side_effect=lease), \
                        patch.object(combined.acceptance,'stopped_observation',side_effect=[state,dict(state,ok=False) if kind=='state' else state]), \
                        patch.object(combined,'build',return_value={}) as build, \
                        patch.object(combined,'cli',side_effect=read_cli), \
                        patch.object(combined,'native',side_effect=read_native), \
                        patch.object(combined.sqm,'snapshot',return_value=LIVE), \
                        patch.object(combined.sqm,'IFACE',IFACE), \
                        patch.object(combined.sqm,'TARGETS',TARGETS), \
                        patch.object(combined.sqm,'route_identity',side_effect=routes):
                    result=combined.collect(2)
                self.assertEqual(result['ok'],kind=='ok',result)
                self.assertFalse(result['production_authorization'])
                self.assertFalse(held)
                if kind=='lease':
                    build.assert_not_called()
                else:
                    build.assert_called_once()
                if kind=='ok':
                    self.assertEqual(result['subprocesses_per_native_read'],0)
                    self.assertTrue(result['fast_pair_only'])
                    self.assertEqual(result['samples'],2)
                    self.assertNotIn('192.0.2.',str(result))

    def test_compile_exact_verified_source_bytes_and_fixed_flags(self):
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            wrapper=Mock(return_value='reader')
            specs=(('counter',Path('/fixture/counter.c'),wrapper),)
            def compile(argv,**kwargs):
                self.assertEqual(Path(argv[-3]).read_bytes(),b'checked source')
                self.assertEqual(argv[0],'/usr/bin/cc')
                self.assertTrue(kwargs['close_fds'])
                self.assertIn('-Werror',argv)
            with patch.object(combined,'READERS',specs), \
                    patch.object(combined.shadow,'read_source',return_value=b'checked source'), \
                    patch.object(combined.subprocess,'run',side_effect=compile), \
                    patch.object(combined.ctypes,'CDLL',return_value='library'):
                self.assertEqual(combined.build(root),{'counter':'reader'})
                wrapper.assert_called_once_with('library')


class WarmLoadTests(unittest.TestCase):
    def test_slower_first_expiry_pairs_real_checks_on_both_edges(self):
        from virtual_flow_cost import periodic
        for step,triplets,netstat in ((1250,37,61),(1300,37,63),(1350,38,65)):
            with self.subTest(step=step):
                row=periodic(330,step_ms=step)
                self.assertEqual((row['frames'],row['observations'],row['route_observations'],
                                  row['fallbacks']),(329,346,634,0))
                self.assertLessEqual(row['cli_triplets'],triplets)
                self.assertLessEqual(row['route_commands'],117)
                self.assertLessEqual(row['modeled_netstat'],netstat)
                self.assertLessEqual(row['max_cli_gap'],30+step/1000)
                self.assertLessEqual(row['max_counter_gap'],9*step/1000+.001)
        for cause in ('early_entry','early_exit'):
            row=periodic(150,step_ms=1250,fault=cause)
            self.assertEqual((row['frames'],row['discarded'],row['fallbacks']),(148,2,1))

    def test_warm_load_pair_verifies_both_edges_and_counter(self):
        from virtual_flow_cost import periodic
        for cause in ('warm_entry','warm_exit','warm_index'):
            with self.subTest(fault=cause):
                row=periodic(130,step_ms=1800,fault=cause)
                self.assertEqual((row['frames'],row['discarded'],row['fallbacks']),(128,2,1))
                self.assertEqual(row['paired'],1)

    def test_third_route_interval_checks_live_index(self):
        from virtual_flow_cost import periodic
        row=periodic(110,step_ms=1000,fault='third_index')
        self.assertEqual((row['frames'],row['discarded'],row['fallbacks']),(108,2,1))

    def test_slow_gateway_change_rejects_poll_before_dispatch(self):
        from virtual_flow_cost import periodic
        row=periodic(230,step_ms=1600,fault='slow_gateway')
        self.assertEqual((row['frames'],row['discarded'],row['fallbacks']),(228,2,1))

    def test_slow_paired_renewal_discards_mismatches(self):
        from virtual_flow_cost import periodic
        for fault in ('warm_entry','warm_exit','warm_index'):
            row=periodic(130,step_ms=1900,fault=fault)
            self.assertEqual((row['frames'],row['discarded'],row['fallbacks']),(128,2,1))
            self.assertEqual(row['paired'],1)

    def test_first_expiry_keeps_both_checks(self):
        from virtual_flow_cost import periodic
        row=periodic(260,step_ms=1100)
        self.assertEqual((row['frames'],row['observations'],row['fallbacks']),(259,272,0))
        self.assertEqual((row['cli_triplets'],row['modeled_netstat']),(32,47))
        self.assertLessEqual(row['max_cli_gap'],31)
        self.assertLessEqual(row['max_counter_gap'],11.01)
        for fault in ('early_entry','early_exit'):
            row=periodic(260,step_ms=1100,fault=fault)
            self.assertEqual((row['frames'],row['discarded'],row['fallbacks']),(258,2,1))

    def test_last_supported_cadence_renews_on_both_edges(self):
        from virtual_flow_cost import periodic
        row=periodic(300,step_ms=2500)
        self.assertEqual((row['frames'],row['discarded'],row['fallbacks']),(298,2,0))
        self.assertEqual((row['paired'],row['observations']),(22,330))
        self.assertLessEqual(row['cli_triplets'],48)
        self.assertLessEqual(row['modeled_netstat'],115)
        self.assertLessEqual(row['max_cli_gap'],30)
        for cause in ('slow_entry','slow_exit','slow_index'):
            with self.subTest(fault=cause):
                failed=periodic(120,step_ms=2500,fault=cause)
                self.assertEqual((failed['frames'],failed['discarded'],failed['fallbacks']),(117,3,1))
                self.assertEqual(failed['paired'],1)

    def test_slow_load_and_both_reference_edges(self):
        from virtual_flow_cost import periodic
        row=periodic(450,step_ms=2000)
        self.assertEqual((row['frames'],row['discarded'],row['fallbacks']),(449,1,0))
        self.assertEqual((row['paired'],row['cli_triplets'],row['modeled_netstat']),(26,54,110))
        self.assertEqual((row['observations'],row['route_observations']),(482,876))
        self.assertLessEqual(row['max_cli_gap'],30)
        self.assertLessEqual(row['max_counter_gap'],12)
        for fault in ('slow_entry','slow_exit','slow_index'):
            with self.subTest(fault=fault):
                row=periodic(200,step_ms=2000,fault=fault)
                self.assertEqual((row['frames'],row['discarded'],row['fallbacks']),(198,2,1))
                self.assertEqual(row['paired'],1)

    def test_sustained_and_burst_costs(self):
        from virtual_flow_cost import warm_cost
        for row,frames,observations,triplets,counters,routes in (
                (warm_cost(),480,497,17,51,51),(warm_cost(1000,6),400,560,32,176,48)):
            self.assertEqual(row['fallbacks'],0)
            self.assertEqual(row['frames'],frames)
            self.assertEqual(row['discarded'],480-frames)
            self.assertEqual(row['observations'],observations)
            self.assertEqual(row['route_observations'],2*frames)
            self.assertEqual(row['cli_triplets'],triplets)
            self.assertEqual(row['modeled_netstat'],counters)
            self.assertEqual(row['route_commands'],routes)

    def test_route_only_transition_keeps_both_checks(self):
        from virtual_flow_cost import periodic
        row=periodic(450,pulse=40)
        self.assertEqual((row['frames'],row['route_observations'],row['cli_triplets']),(429,184,34))
        self.assertEqual((row['route_commands'],row['modeled_ifconfig']),(120,39))
        self.assertEqual(row['fallbacks'],0)
        self.assertLessEqual(row['max_cli_gap'],30)
        for edge in ('entry','exit'):
            drift=periodic(100,pulse=40,fault='rearm_'+edge)
            self.assertEqual(drift['fallbacks'],1)
            self.assertGreater(drift['discarded'],periodic(100,pulse=40)['discarded'])
            failed=periodic(450,pulse=40,fault='route_only_'+edge)
            self.assertEqual(failed['fallbacks'],1)
            self.assertEqual(failed['frames']+failed['discarded'],450)

    def test_five_cycle_burst_reference_cost(self):
        from virtual_flow_cost import periodic
        row=periodic(450,pulse=5)
        self.assertEqual(row['fallbacks'],0)
        self.assertLessEqual(row['modeled_netstat'],111)
        self.assertLessEqual(row['max_cli_gap'],30)

    def test_final_pair_checks_counter_and_both_topology_edges(self):
        from virtual_flow_cost import periodic
        for reason in ('last_index','last_entry','last_exit'):
            with self.subTest(reason=reason):
                row=periodic(450,pulse=5,fault=reason)
                self.assertEqual((row['fallbacks'],row['discarded'],row['frames']),(1,2,448))

    def test_seven_cycle_bursts_and_counter_handoff(self):
        from virtual_flow_cost import periodic,warm_cost
        row=warm_cost(1000,7)
        self.assertEqual(row,dict(frames=412,discarded=68,observations=478,route_observations=684,
            cli_triplets=34,modeled_netstat=143,modeled_ifconfig=16,route_commands=48,fallbacks=0))
        for fault in ('follow_index','follow_exit'):
            with self.subTest(fault=fault):
                failed=periodic(250,pulse=7,fault=fault)
                self.assertEqual(failed['fallbacks'],1)
                self.assertEqual(failed['frames']+failed['discarded'],250)

    def test_delayed_polls_keep_route_and_controller_coverage(self):
        from virtual_flow_cost import warm_cost
        for step,netstat,ifconfig,triplets in ((1200,60,19,20),(1050,50,16,17)):
            row=warm_cost(step)
            self.assertEqual((row['frames'],row['route_observations'],row['fallbacks']),(480,960,0))
            self.assertEqual((row['modeled_netstat'],row['modeled_ifconfig'],row['cli_triplets']),
                             (netstat,ifconfig,triplets))
            self.assertEqual(row['observations'],480+triplets)

    def test_renewal_refuses_counter_or_shaper_drift(self):
        from virtual_flow_cost import periodic
        for count,row in ((350,periodic(350,step_ms=1100,fault='periodic_index')),
                          (450,periodic(450,pulse=6,fault='dip_shaper'))):
            self.assertEqual(row['fallbacks'],1)
            self.assertGreater(row['discarded'],1)
            self.assertEqual(row['frames']+row['discarded'],count)


class BatchTests(unittest.TestCase):
    def test_reused_call_rebinds_ids_and_never_reuses_a_result(self):
        lib=Mock()
        lib.asqm_batch_abi.return_value=2
        seen=[]
        def read(a,b,c,d,r,q,f,*rest):
            seen.append((a,b,c,d))
            r[:]=[155000000,30000000]
            q[:]=QUEUE_ROW*2
            f[:]=ROW*2
            return int(len(seen)==4)
        lib.asqm_read_batch=read
        reader=combined.BatchReader(lib)
        for ids,queues in [((10,20),(100,200)),((10,20),(101,200)),((20,10),(101,200))]:
            reader.collect(ids,queues)
            self.assertEqual(seen[-1],ids+queues)
            class Alias(tuple):
                pass
            for pair in ((float(ids[0]),ids[1]),Alias(ids),list(ids)):
                with self.assertRaises(ValueError):
                    reader.collect(pair,queues)
            with self.assertRaises(ValueError):
                reader.collect(ids,(queues[0],float(queues[1])))
        with self.assertRaises(ValueError):
            reader.collect(ids,queues)
        with self.assertRaises(ValueError):
            reader.collect((True,20),queues)
        self.assertEqual(len(seen),4)

    def test_pair_only_projection_reused_only_after_all_fields_match(self):
        lib=Mock()
        lib.asqm_batch_abi.return_value=2
        rates=[155000000,30000000]
        fq=list(ROW*2)
        queues=list(QUEUE_ROW*2)
        def read(a,b,c,d,r,q,f,*rest):
            r[:]=rates
            q[:]=queues
            f[:]=fq
            return 0
        lib.asqm_read_batch=read
        reader=combined.BatchReader(lib)
        def poll():
            return reader.collect((10,20),(100,200),_pair_only=True)
        pair=poll()
        self.assertIs(pair[1][0],pair[1][1])
        self.assertIs(poll(),pair)
        for i in (0,1):
            rates[i]+=1
            self.assertEqual(poll()[0],tuple(rates))
            self.assertEqual(pair[0],(155000000,30000000))
        fq[6]+=1
        changed=poll()
        self.assertEqual(changed[2][1][0],5001)
        self.assertIs(changed[1],pair[1])
        self.assertIsNot(changed[2],pair[2])
        queues[7]+=1
        next_pair=poll()
        self.assertIs(next_pair[2],changed[2])
        self.assertEqual(next_pair[1][1][0],queues[7])
        self.assertEqual(pair[1][1][0],QUEUE_ROW[0])
        rates[0]=0
        with self.assertRaises(ValueError):
            poll()

    def test_partial_success_cannot_replay_any_of_the_28_previous_words(self):
        lib=Mock()
        lib.asqm_batch_abi.return_value=2
        missing=None
        def read(a,b,c,d,r,q,f,*rest):
            for start,buf,values in ((0,q,QUEUE_ROW*2),(14,f,ROW*2),(26,r,(155000000,30000000))):
                for i,v in enumerate(values):
                    if start+i!=missing:
                        buf[i]=v
            return 0
        lib.asqm_read_batch=read
        reader=combined.BatchReader(lib)
        def poll():
            return reader.collect((10,20),(100,200),_pair_only=True)
        pair=poll()
        for index in range(28):
            missing=index
            with self.subTest(index=index),self.assertRaises(ValueError):
                poll()
            missing=None
            self.assertEqual(poll(),pair)

    def test_batch_guard_checks_each_fresh_result(self):
        from native_counter_source import ShaperGuard
        lib=Mock()
        lib.asqm_batch_abi.return_value=2
        rates=[155000000,30000000]
        params=list(QUEUE_ROW*2)
        fq_values=list(ROW*2)
        def read(a,b,c,d,r,q,f,*rest):
            r[:]=rates
            q[:]=params
            f[:]=fq_values
            return 0
        lib.asqm_read_batch=read
        reader=combined.BatchReader(lib)
        guard=ShaperGuard(reader,None)
        with patch('native_counter_source.mmap.mmap',side_effect=OSError('unavailable')):
            with self.assertRaises(OSError):
                guard.check(LIVE,True)
        self.assertIsNone(guard.anchor)
        self.assertFalse(hasattr(reader.local,'scratch'))
        import native_counter_source as source
        with patch.object(source,'fq_parameters',wraps=source.fq_parameters) as parse:
            guard.check(LIVE,True)
            self.assertEqual(guard.selected_pair,(1000,2000))
            mutable=list(LIVE[1])
            guard.check((LIVE[0],mutable,LIVE[2]),False)
            mutable[1]+=1
            with self.assertRaisesRegex(ValueError,'bandwidth'):
                guard.check((LIVE[0],mutable,LIVE[2]),False)
            changed=(LIVE[2][0],(TEXT,'2001',UP,LIVE[2][1][3]))
            with self.assertRaisesRegex(ValueError,'drift'):
                guard.check((*LIVE[:2],changed),False)
            self.assertEqual(guard.selected_pair,(1000,2000))
            saved=reader.local.decoded
            guard.check(LIVE,True)
            self.assertIs(saved,reader.local.decoded)
            self.assertIs(type(saved[0]),bytes)
            self.assertEqual(len(saved[0]),28*8)
            for values in (params,fq_values):
                for i in range(len(values)):
                    values[i]^=1
                    with self.assertRaises(ValueError):
                        guard.check(LIVE,False)
                    values[i]^=1
                    guard.check(LIVE,False)
            parse.assert_called_once_with(LIVE)
            with self.assertRaises(ValueError):
                guard.check((*LIVE[:2],list(LIVE[2])),True)
            fq_values[2]^=1
            with self.assertRaises(ValueError):
                guard.check(LIVE,True)
            fq_values[2]^=1
        guard.check(LIVE,False)
        bound=ShaperGuard(reader,None)
        for token in ('a','a'):
            bound.check((*LIVE[:2],tuple(sig+(token*64,) for sig in LIVE[2])),True)
        with self.assertRaises(ValueError):
            bound.check((*LIVE[:2],tuple(sig+('b'*64,) for sig in LIVE[2])),True)
        rates[0]+=1
        with self.assertRaisesRegex(ValueError,'bandwidth'):
            guard.check(LIVE,False)
        rates[0]-=1
        params[0]+=1
        with self.assertRaises(ValueError):
            guard.check(LIVE,False)
        params[0]-=1
        guard.check(LIVE,False)
        fq_values[-1]+=1
        with self.assertRaises(ValueError):
            guard.check(LIVE,False)
        fq_values[-1]-=1
        guard.check(LIVE,False)
        with self.assertRaises(ValueError):
            guard.check((LIVE[0],LIVE[1],LIVE[2][:1]),False)

    def test_one_socket_four_queries_no_partial_results(self):
        import ctypes as c
        import re, shutil, subprocess, tempfile
        from test_native_topology import dump,group,fs
        cc=shutil.which('cc')
        if not cc:
            self.skipTest('requires C compiler')
        assets=ROOT/'contrib/experimental'
        source=combined.batch_source(*(assets.joinpath('native_'+name+'_api.c').read_bytes()
                                       for name in ('topology','fq'))).decode()
        source=re.sub(r'^#include <(?:sys|net|netinet)/.*$','',source,flags=re.M)
        prefix="""
#include "native_topology_fixture.h"
#include <sys/socket.h>
#include <netinet/in.h>
#include <unistd.h>
#include <string.h>
#define DN_API_VERSION 12500000u
#define DN_SCH_PARAMS 139
#ifndef IP_DUMMYNET3
#define IP_DUMMYNET3 123
#endif
struct dn_extra_parms { struct dn_id oid; char name[16]; uint32_t nr; int64_t par[10]; };
"""
        for name,data in [('sched',dump(3,group(10,100)+group(20,200,30000000))),
                          ('flows',dump(2,[fs(100,10),fs(200,20)]))]:
            prefix+='static const unsigned char '+name+'[]={'+','.join(map(str,data))+'};\n'
        prefix+="""
int opens,closes,reads,fail_at;
#define socket(a,b,c) (opens++,reads=0,42)
#define close(fd) ((fd)==42 ? (closes++, fail_at==17 ? -1 : 0) : -1)
#define getsockopt(a,b,c,d,e) query(a,d,e)
static int query(int fd,void *data,socklen_t *len) {
    struct dn_id *req=data;
    ++reads;
    if(reads<=2 && reads==fail_at && *len==1048576) memset(data,0xa5,*len);
    if(fd!=42 || reads==fail_at || req->type!=DN_CMD_GET ||
       req->subtype!=(reads==1?DN_SCH:reads==2?DN_FS:DN_SCH_PARAMS)) return -1;
    if(reads<=2) {
        *len=reads==1?sizeof(sched):sizeof(flows);
        memcpy(data,reads==1?sched:flows,*len);
        /* Append a large flow tail to both dumps. Never alias kernel
         * bytes through an unaligned flow pointer. */
        if (fail_at>=8) {
            struct dn_flow flow={.oid={.len=sizeof(flow),.type=DN_FLOW}};
            for (unsigned j=0;j<32767;j++) {
                if (j==32766 && fail_at==8+reads) flow.oid.len--;
                memcpy((unsigned char *)data+*len,&flow,sizeof(flow));
                *len+=sizeof(flow);
            }
            req->id=*len;
        }
    } else {
        struct dn_extra_parms *ep=data;
        if(ep->nr!=(reads==3?10u:20u)) return -1;
        strcpy(ep->name,"FQ_CODEL");
        int64_t params[]={5000,100000,1,1492,1024,1024};
        memcpy(ep->par,params,sizeof(params));
        if(reads==4 && fail_at==5) ep->nr=10;
        if(reads==4 && fail_at==6) ep->par[2]=2;
        if(reads==4 && fail_at==7) ep->par[3]=1500;
        if(reads==4 && fail_at==11) ep->par[5]=65537;
        if(reads==4 && fail_at==12) --*len;
        if(reads==4 && fail_at==13) ep->par[2]=0;
        if(reads==4 && fail_at==14) ep->name[8]='x';
        if(reads==4 && fail_at==15) ep->oid.subtype=0;
        if(reads==4 && fail_at==16) ep->par[0]=INT64_MIN;
    }
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            lib=Path(tmp)/'batch.so'
            subprocess.run([cc,'-std=gnu11','-Wall','-Wextra','-Werror','-shared','-fPIC',
                            '-I',str(ROOT/'tests/fixtures'),'-x','c','-','-o',str(lib)],
                           input=prefix+source,text=True,check=True)
            dll=c.CDLL(str(lib))
            reader=combined.BatchReader(dll)
            def value(key):
                return c.c_int.in_dll(dll,key)
            scratch=(c.c_ubyte*(1<<20))()
            for i in range(1,5):
                value('fail_at').value=i
                buffers=[(t*n)(*([91]*n)) for t,n in ((c.c_uint64,2),(c.c_int64,14),(c.c_uint64,12))]
                self.assertEqual(reader.read(10,20,100,200,*buffers,scratch,len(scratch)),-1)
                self.assertEqual(bytes(scratch),bytes(len(scratch)))
                self.assertTrue(all(set(buf)=={91} for buf in buffers))
                self.assertEqual(value('reads').value,i)
            value('fail_at').value=0
            rates,queues,params=reader.collect((10,20),(100,200))
            self.assertEqual(rates['bps'],[155000000,30000000])
            self.assertEqual(len(queues),2)
            self.assertEqual(params,((5000,100000,1,1492,1024,1024),)*2)
            self.assertEqual([value(k).value for k in ('opens','closes','reads')],[5,5,4])
            self.assertEqual(reader.read(10,20,100,200,*buffers,scratch,len(scratch)-1),-1)
            saved=reader.local.scratch
            self.assertEqual(reader.collect((10,20),(100,200)),(rates,queues,params))
            self.assertIs(saved,reader.local.scratch)
            self.assertIs(reader.local.decoded[1],queues)
            self.assertIs(reader.local.decoded[2],params)
            self.assertEqual(bytes(saved),bytes(len(saved)))
            self.assertEqual([value(k).value for k in ('opens','closes','reads')],[6,6,4])
            value('fail_at').value=4
            with self.assertRaises(ValueError):
                reader.collect((10,20),(100,200))
            self.assertFalse(vars(reader.local))
            self.assertEqual(bytes(saved),bytes(len(saved)))
            value('fail_at').value=0
            rates['bps'][0]=1
            self.assertEqual(reader.collect((10,20),(100,200))[0]['bps'][0],155000000)
            self.assertEqual(reader.collect((10,20),(100,200),_pair_only=True),
                             ((155000000,30000000),queues,params))
            self.assertIsNot(saved,reader.local.scratch)
            # Equal FQ arguments cannot hide a mismatched reply header.
            # A different valid quantum must survive the paired decode.
            for bad in (5,6):
                value('fail_at').value=bad
                with self.assertRaises(ValueError):
                    reader.collect((10,20),(100,200))
                self.assertFalse(vars(reader.local))
            value('fail_at').value=7
            different=reader.collect((10,20),(100,200))[2]
            self.assertEqual((different[0][3],different[1][3]),(1492,1500))
            value('fail_at').value=0
            for fault,queries in ((9,1),(10,2),(11,4),(12,4),(14,4),(15,4),(16,4),(17,4)):
                value('fail_at').value=fault
                self.assertEqual(reader.read(10,20,100,200,*buffers,scratch,len(scratch)),-1)
                self.assertEqual(value('reads').value,queries)
                self.assertEqual(bytes(scratch),bytes(len(scratch)))
                self.assertTrue(all(set(buf)=={91} for buf in buffers))
                self.assertEqual(value('opens').value,value('closes').value)
            for mode,ecn in ((8,1),(13,0),(8,1)):
                value('fail_at').value=mode
                pair=reader.collect((10,20),(100,200),_pair_only=True)
                self.assertEqual((pair[2][0][2],pair[2][1][2]),(1,ecn))
                self.assertEqual(value('reads').value,4)
            value('fail_at').value=0
            original=reader.read
            def corrupt(*args):
                result=original(*args)
                args[6][0]=0
                return result
            reader.read=corrupt
            with self.assertRaises(ValueError):
                reader.collect((10,20),(100,200))
