"""In-process counter ABI wrapper and stopped-service guard regressions."""
import ctypes
from contextlib import contextmanager
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import native_counter_shadow as shadow


class CounterShadowTests(unittest.TestCase):
    def test_fused_link_reuse_requires_fresh_complete_observation(self):
        from native_counter_source import WanReader
        library=Mock()
        library.asqm_counter_abi.return_value=1
        raw=bytes.fromhex('c0000201 ffffffff 00000000 c0000202 02')
        index=7
        def read(name,idx,rx,tx,buf):
            idx._obj.value=index
            rx._obj.value=library.asqm_read_link.call_count
            buf[:len(raw)]=raw
            return 0
        library.asqm_read_link.side_effect=read
        reader=WanReader(library)
        first,link=reader.collect_link('pppoe0')
        second,same=reader.collect_link('pppoe0')
        self.assertIs(same,link)
        self.assertEqual((first['counters'][0],second['counters'][0]),(1,2))
        with self.assertRaises(ValueError):
            reader.collect_link('pppoe0;')
        self.assertIsNone(reader.local)
        self.assertIsNot(reader.collect_link('pppoe1')[1],link)
        self.assertIsNot(reader.collect_link('pppoe0')[1],link)
        index=8
        self.assertEqual(reader.collect_link('pppoe0')[1][0],8)
        raw=raw[:15]+b'\x03\x02'
        self.assertEqual(reader.collect_link('pppoe0')[1],(8,(raw,)))
        raw=raw[:-1]
        with self.assertRaises(ValueError):
            reader.collect_link('pppoe0')
        self.assertIsNone(reader.local)
        library.asqm_read_link.side_effect=None
        library.asqm_read_link.return_value=-1
        with self.assertRaises(ValueError):
            reader.collect_link('pppoe0')
        self.assertIsNone(reader.local)

    def test_warm_sparse_address_deadlines_and_drift(self):
        import native_light as light
        initial='inet 192.0.2.1 --> 192.0.2.2 netmask 0xffffffff'
        rows=light.cli_addresses(initial)
        a=Mock(native_address=True,route_index=7,address_anchor=None,address_at=None,
               address_count=0,sparse=True,route_matches=4,recovery=None,force_parity=False,stats=None)
        def read(at,verify=True):
            a.counter.clock.return_value=at
            return light.Light.address_observation(a,verify,(7,rows))
        with patch.object(light.sqm,'wan_interface_observation',return_value=initial) as cli:
            self.assertEqual(read(1),initial)
            self.assertEqual(read(30.99),initial)
            self.assertEqual(cli.call_count,1)
            read(31,False)
            read(30,False)
            self.assertEqual(cli.call_count,3)
            for _ in range(59):
                read(30)
            self.assertEqual(cli.call_count,3)
            read(30)
            self.assertEqual(cli.call_count,4)
            with self.assertRaises(ValueError):
                light.Light.address_observation(a,False,(7,light.cli_addresses(initial.replace('.2 ','.3 '))))
            a.force_parity=True
            read(31)
            self.assertEqual(cli.call_count,5)

    def test_native_address_reuse_checks_peer_mask_index_and_cli(self):
        import native_light as light
        hosts=('1.1.1.1','8.8.8.8','9.9.9.9')
        cfg=Mock(interface='pppoe0',targets=hosts)
        initial='inet 192.0.2.1 --> 192.0.2.2 netmask 0xffffffff'
        rows=light.cli_addresses(initial)
        with patch.object(light.sqm,'IFACE',cfg.interface),patch.object(light.sqm,'TARGETS',hosts), \
                patch.object(light.sqm,'wan_interface_observation',return_value=initial) as cli, \
                patch.object(light.sqm,'run',return_value='interface: pppoe0'):
            route=light.sqm.route_identity()
            for index,other in [(8,rows),(7,light.cli_addresses(initial.replace('.2 netmask','.3 netmask'))),
                                (7,light.cli_addresses(initial.replace('ffffffff','ffffff00'))),(7,rows)]:
                reader=Mock(routes=Mock(spec=light.RouteReader),addresses=Mock(spec=light.AddressReader))
                reader.routes.collect_set.return_value=(('pppoe0','',7),)*3
                reader.addresses.collect.return_value=(7,rows)
                stats=dict(fallbacks=0)
                adapter=light.Light(reader,cfg,route,stats,log=Mock())
                cli.reset_mock()
                cli.return_value=initial
                self.assertTrue(adapter.load_route(True))
                self.assertTrue(adapter.load_route())
                self.assertEqual((stats['address_reads'],stats['address_references'],cli.call_count),(2,1,1))
                reader.addresses.collect.return_value=(index,other)
                cli.return_value=initial+' vhid 1'
                self.assertFalse(adapter.load_route(index==7 and other==rows))
                self.assertTrue(adapter.closed)
                self.assertEqual(stats['state'],'wan')

    def test_warm_light_reference_uses_actual_time_and_count(self):
        import native_light as light
        for now,count,share in ((24.99,13,True),(25.,13,False),(24.,14,False)):
            adapter=Mock(sparse=True,native_address=True,route_matches=3,light_verified=2,
                         light_reference_at=1.,route_reference=10.,entry_count=count,
                         light_since_reference=1,stats={})
            adapter.counter.last_bracketed=True
            adapter.counter.last_read_at=now
            self.assertTrue(light.Light.verify_light_path(adapter))
            adapter.load_route.assert_called_once_with(not share,telemetry=True)
            self.assertEqual(adapter.light_reference_at,10. if share else now)
            if share:
                adapter.light_since_reference=4
                self.assertTrue(light.Light.verify_light_path(adapter))
                adapter.load_route.assert_called_with(True,telemetry=True)

    def test_four_matches_require_fresh_independent_evidence(self):
        import native_light as light
        for now,count,share in ((29.99,18,True),(30.,18,False),(29.,19,False)):
            adapter=Mock(sparse=True,native_address=True,route_matches=4,light_verified=2,
                         light_reference_at=1.,route_reference=10.,entry_count=count,
                         light_since_reference=1,stats={})
            adapter.counter.last_bracketed=True
            adapter.counter.last_read_at=now
            self.assertTrue(light.Light.verify_light_path(adapter))
            adapter.load_route.assert_called_once_with(not share,telemetry=True)
            self.assertEqual(adapter.light_reference_at,10. if share else now)

    def test_shared_reference_with_primed_topology_still_expires(self):
        import native_light as light
        for now,count,prime,share in ((34.99,23,True,True),(35.,23,True,False),
                                     (34.,24,True,False),(34.,23,False,False)):
            a=Mock(sparse=True,native_address=True,route_matches=4,light_verified=2,
                   light_reference_at=1.,route_reference=10.,entry_count=count,
                   light_since_reference=4,stats={},force_parity=False,recovery=None,
                   window=Mock(primed=prime))
            a.bounded_routes.side_effect=lambda:light.Light.bounded_routes(a)
            a.counter.last_bracketed=True
            a.counter.last_read_at=now
            self.assertTrue(light.Light.verify_light_path(a))
            a.load_route.assert_called_once_with(not share,telemetry=True)
            self.assertEqual(a.light_reference_at,10. if share else now)

    def test_shared_reference_never_slides_or_skips_native_path(self):
        import native_light as light
        adapter=Mock(light_verified=0,sparse=True,native_address=True,light_reference_at=1.,
                     route_reference=8.,entry_count=1,light_since_reference=2,stats={})
        adapter.counter.last_read_at=9.
        adapter.counter.last_bracketed=True
        self.assertTrue(light.Light.verify_light_path(adapter))
        adapter.load_route.assert_called_once_with(False,telemetry=True)
        self.assertEqual(adapter.light_reference_at,8.)
        self.assertEqual(adapter.stats['light_shared_sets'],1)
        for ref,at,entries in ((8.,10.,1),(9.,19.,1),(25.,24.,1),(26.,27.,9)):
            adapter.route_reference=ref
            adapter.counter.last_read_at=at
            adapter.light_since_reference=4
            adapter.entry_count=entries
            self.assertTrue(light.Light.verify_light_path(adapter))
            adapter.load_route.assert_called_with(True,telemetry=True)
        adapter.counter.last_bracketed=False
        self.assertFalse(light.Light.verify_light_path(adapter))
        adapter.disable.assert_called_once_with('wan','bracket')
        self.assertEqual(adapter.load_route.call_count,5)

    def test_light_routes_recheck_and_refuse_drift_between_references(self):
        import native_light as light
        hosts=('1.1.1.1','8.8.8.8','9.9.9.9')
        cfg=Mock(interface='pppoe0',targets=hosts)
        good=('pppoe0','192.0.2.2',7)
        with patch.object(light.sqm,'IFACE',cfg.interface),patch.object(light.sqm,'TARGETS',hosts), \
                patch.object(light.sqm,'wan_interface_observation',return_value='inet 192.0.2.1'), \
                patch.object(light.sqm,'run',return_value='interface: pppoe0\ngateway: 192.0.2.2') as cli:
            route=light.sqm.route_identity()
            for bad in [('pppoe0','192.0.2.3',7),('pppoe0','192.0.2.2',8),('igc0','192.0.2.2',7)]:
                reader=Mock(routes=Mock(spec=light.RouteReader))
                reader.routes.collect_set.return_value=(good,)*3
                stats=dict(fallbacks=0)
                adapter=light.Light(reader,cfg,route,stats,log=Mock())
                adapter.counter.index=7
                adapter.counter.last_bracketed=True
                cli.reset_mock()
                for at,expected in [(1,3),(10,3),(20,3),(29,6),(59,9)]:
                    adapter.counter.last_read_at=at
                    self.assertTrue(adapter.verify_light_path())
                    self.assertEqual(cli.call_count,expected)
                reader.routes.collect_set.return_value=(good,good,bad)
                adapter.counter.last_read_at=60
                self.assertFalse(adapter.verify_light_path())
                self.assertTrue(adapter.closed)
                self.assertEqual(stats['state'],'wan')
                self.assertEqual((stats['light_route_sets'],stats['light_cli_sets']),(5,3))
                self.assertEqual(cli.call_count,9)

    def test_actual_route_adapter_revalidates_unchanged_then_changed_gateway(self):
        import native_light as light
        hosts=('1.1.1.1','8.8.8.8','9.9.9.9')
        cfg=Mock(interface='pppoe0',targets=hosts)
        lib=Mock()
        lib.asqm_route_abi.return_value=1
        def batch(buf,index,flags,gateways):
            ctypes.cast(index,ctypes.POINTER(ctypes.c_uint32))[0]=7
            flags[:]=[1,1,1]
            gateways[:]=[192,0,2,2]*2+[192,0,2,last]
            return 0
        lib.asqm_route_batch.side_effect=batch
        name=Mock(return_value='pppoe0')
        reader=Mock(routes=light.RouteReader(lib,name))
        with patch.object(light.sqm,'IFACE',cfg.interface),patch.object(light.sqm,'TARGETS',hosts), patch.object(
                light.sqm,'wan_interface_observation',return_value='inet 192.0.2.1'), patch.object(
                light.sqm,'run',return_value='interface: pppoe0\ngateway: 192.0.2.2'):
            adapter=light.Light(reader,cfg,light.sqm.route_identity(),log=Mock())
            last=2
            self.assertTrue(adapter.load_route(True))
            self.assertTrue(adapter.load_route())
            last=3
            self.assertFalse(adapter.load_route())
            self.assertTrue(adapter.closed)
            self.assertEqual(name.call_count,3)
            self.assertEqual(lib.asqm_route_batch.call_count,3)

    def test_fast_boundary_rechecks_by_age_count_and_refuses_exit_drift(self):
        import native_light as light
        hosts=('1.1.1.1','8.8.8.8','9.9.9.9')
        cfg=Mock(interface='pppoe0',targets=hosts)
        good=('pppoe0','192.0.2.2',7)
        with patch.object(light.sqm,'IFACE',cfg.interface),patch.object(light.sqm,'TARGETS',hosts), \
                patch.object(light.sqm,'wan_interface_observation',return_value='inet 192.0.2.1'), \
                patch.object(light.sqm,'run',return_value='interface: pppoe0\ngateway: 192.0.2.2') as cli:
            route=light.sqm.route_identity()
            reader=Mock(routes=Mock(spec=light.RouteReader))
            reader.routes.collect_set.return_value=(good,)*3
            stats=dict(fallbacks=0,route_entries=0,route_entry_checks=0,route_exits=0,route_cpu_us=0)
            adapter=light.Light(reader,cfg,route,stats,log=Mock())
            adapter.counter.clock=Mock(return_value=1.)
            cli.reset_mock()
            for _ in range(10):
                self.assertTrue(adapter.boundary_route(True))
                self.assertTrue(adapter.boundary_route(False))
            self.assertEqual(cli.call_count,6)
            with patch.object(light,'IPv4Address',side_effect=AssertionError('reparsed WAN')):
                self.assertTrue(adapter.load_route())
            adapter.counter.clock.return_value=0.
            self.assertTrue(adapter.route_due())
            adapter.counter.clock.return_value=10.99
            self.assertFalse(adapter.route_due())
            adapter.counter.clock.return_value=11.
            self.assertTrue(adapter.boundary_route(True))
            self.assertEqual(cli.call_count,9)
            reader.routes.collect_set.return_value=(good,good,('igc0','192.0.2.2',7))
            self.assertFalse(adapter.boundary_route(False))
            self.assertTrue(adapter.closed)
            self.assertEqual((stats['route_entries'],stats['route_entry_checks'],stats['route_exits']),(11,3,10))
            self.assertEqual(reader.routes.collect_set.call_count,23)

    def test_transition_loss_and_transport_error_retire_source(self):
        import native_light as light
        hosts=('1.1.1.1','8.8.8.8','9.9.9.9')
        cfg=Mock(interface='pppoe0',targets=hosts)
        with patch.object(light.sqm,'IFACE',cfg.interface),patch.object(light.sqm,'TARGETS',hosts):
            for reason in ('wan','quorum','echo'):
                reader=Mock(routes=Mock(spec=light.RouteReader))
                stats=dict(echo_sent=0,fallbacks=0)
                adapter=light.Light(reader,cfg,'a'*64,stats,log=Mock())
                adapter.local=adapter.ip=bytes([192,0,2,1])
                adapter.validate=reason=='wan'
                adapter.echo=Mock(return_value=(None,None,1.))
                if reason=='echo':
                    adapter.echo.side_effect=OSError()
                result=adapter.transition_probe()
                self.assertEqual(result,(None,None,1.) if reason=='quorum' else None)
                self.assertEqual(stats['state'],reason)
                self.assertEqual(stats['transition_rounds'],0)
                self.assertTrue(adapter.closed)

    def test_stopped_load_uses_real_brackets_and_refuses_bad_gateway(self):
        from contextlib import nullcontext
        import native_light
        names=('1.1.1.1','8.8.8.8','9.9.9.9')
        scope=Mock(interface='pppoe0',names=names)
        scope.bracket.side_effect=lambda:nullcontext()
        reader=Mock(local=bytes([192,0,2,1]))
        reader.routes=Mock(spec=native_light.RouteReader)
        reader.routes.collect_set.return_value=(('pppoe0','192.0.2.2',7),)*3
        reader.collect.return_value=dict(schema=1,ifindex=7,counters=[100,200])
        with patch.object(shadow.time,'sleep'),patch.object(shadow.sqm,'IFACE',scope.interface), \
                patch.object(shadow.sqm,'TARGETS',names),patch.object(shadow.sqm,'emit') as emit, \
                patch.object(shadow.sqm,'run',return_value='interface: pppoe0\ngateway: 192.0.2.2'), \
                patch.object(shadow.sqm,'parse_counter_link',return_value=(7,(100,200))), \
                patch.object(shadow.sqm,'wan_interface_observation',return_value='inet 192.0.2.1'), \
                patch.object(native_light,'freebsd_echo_transport',return_value=nullcontext(Mock())), \
                patch.object(native_light,'EchoSource') as source:
            scope.route=shadow.sqm.route_identity()
            source.return_value.return_value=(1.,2.,3.)
            stats=shadow.wan_trial(reader,scope,12,load=True)['native_light']
            self.assertEqual((stats['load_rounds'],stats['route_sets'],stats['checks']),(12,24,12))
            self.assertEqual(reader.routes.collect_set.call_count,24)
            reader.routes.collect_set.return_value=(('pppoe0','192.0.2.3',7),)*3
            with self.assertRaises(ValueError):
                shadow.wan_trial(reader,scope,12,load=True)
            self.assertEqual(source.return_value.call_count,12)
            emit.assert_not_called()

    def test_stopped_wan_trial_no_output_or_write_on_drift(self):
        from contextlib import nullcontext
        import native_light
        scope=Mock(interface='pppoe0',names=('1.1.1.1','8.8.8.8','9.9.9.9'),route='b'*64)
        scope.bracket.side_effect=lambda:nullcontext()
        reader=Mock(local=bytes([192,0,2,1]))
        reader.collect.return_value=dict(schema=1,ifindex=7,counters=[100,200])
        with patch.object(shadow.time,'sleep'),patch.object(shadow.sqm,'IFACE',scope.interface), \
                patch.object(shadow.sqm,'run'),patch.object(shadow.sqm,'emit') as emit, \
                patch.object(shadow.sqm,'parse_counter_link',return_value=(7,(100,200))), \
                patch.object(shadow.sqm,'wan_interface_observation',return_value='inet 192.0.2.1') as addr, \
                patch.object(shadow.sqm,'route_from_observation',return_value=scope.route), \
                patch.object(native_light,'freebsd_echo_transport',return_value=nullcontext(Mock())), \
                patch.object(native_light,'EchoSource') as source:
            source.return_value.return_value=(1.,2.,None)
            result=shadow.wan_trial(reader,scope,12)
            self.assertEqual(result['replies'],24)
            self.assertEqual(result['native_light'],dict(state='active',rounds=12,reads=14,checks=2,fallbacks=0))
            self.assertEqual(addr.call_count,2)
            def drift(interface):
                reader.local=bytes([192,0,2,2 if reader.collect.call_count%2==0 else 1])
                return reader.collect.return_value
            reader.collect.side_effect=drift
            with self.assertRaises(ValueError):
                shadow.wan_trial(reader,scope,12)
            emit.assert_not_called()
            self.assertEqual(source.return_value.call_count,12)
        for args in (dict(count=11),dict(count=20,sparse=True),dict(count=20,compare=True)):
            with self.assertRaises(ValueError):
                shadow.collect(wan=True,**args)

    def test_sparse_counter_budget_and_epoch_failure(self):
        from contextlib import nullcontext
        scope=Mock(interface='pppoe0')
        scope.bracket.side_effect=lambda:nullcontext()
        reader=Mock()
        reader.collect.return_value=dict(schema=1,ifindex=7,counters=[100,200])
        with patch.object(shadow.time,'sleep'), patch.object(shadow.sqm,'run') as cli, patch.object(
                shadow.sqm,'parse_counter_link',return_value=(7,(100,200))):
            trial=shadow.sparse_trial(reader,scope,20)
            self.assertEqual(cli.call_count,10)
            self.assertEqual(trial['modeled_netstat_calls_saved'],10)
            self.assertEqual(trial['peak_native_only_run'],4)
            self.assertEqual(trial['native_only_samples'],15)
            reader.collect.side_effect=[reader.collect.return_value,dict(schema=1,ifindex=8,counters=[101,201])]
            with self.assertRaises(shadow.CounterEpochFault):
                shadow.sparse_trial(reader,scope,10)
        with self.assertRaises(ValueError):
            shadow.collect(9,sparse=True)

    def test_sparse_serial_readers_require_cli_index_and_monotonic_boundary(self):
        from contextlib import nullcontext
        scope=Mock(interface='pppoe0')
        scope.bracket.side_effect=lambda:nullcontext()
        reader=Mock()
        reader.collect.return_value=dict(schema=1,ifindex=7,counters=[100,200])
        for failure in ('ok','first','last','rotation','regress'):
            endpoints=[(7,(100,200))]*12
            if failure=='regress':
                endpoints[6]=(7,(99,200))
            elif failure!='ok':
                endpoints[{'first':0,'last':11,'rotation':6}[failure]]=(8,(100,200))
            with patch.object(shadow.time,'sleep'),patch.object(shadow.sqm,'run'),patch.object(
                    shadow.sqm,'parse_counter_link',side_effect=endpoints):
                if failure!='ok':
                    with self.assertRaises((ValueError,shadow.CounterEpochFault)):
                        shadow.sparse_trial(reader,scope,20,2)
                    continue
                row=shadow.sparse_trial(reader,scope,20,2)
                self.assertEqual((row['epochs'],row['cli_counter_reads'],row['native_only_samples']),(2,12,14))
                self.assertGreaterEqual(row['native_only_cpu']['median_ms'],0)
        for args in ((20,3),(10,2),(20,False),(99,10)):
            with self.assertRaises(ValueError):
                shadow.collect(args[0],sparse=True,epochs=args[1])

    def library(self,abi=1,code=0,index=7,rx=2**63,tx=123):
        library=Mock()
        library.asqm_counter_abi.return_value=abi
        def read(name,i,r,t):
            ctypes.cast(i,ctypes.POINTER(ctypes.c_uint32))[0]=index
            ctypes.cast(r,ctypes.POINTER(ctypes.c_uint64))[0]=rx
            ctypes.cast(t,ctypes.POINTER(ctypes.c_uint64))[0]=tx
            return code
        library.asqm_read_counters.side_effect=read
        return library

    def test_compiled_c_fixture_refuses_invalid_kernel_rows_without_partial_output(self):
        import shutil
        import subprocess
        import tempfile
        compiler=shutil.which('cc')
        if compiler is None:
            self.skipTest('C compiler unavailable')
        root=Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            lib=Path(tmp)/'fixture.so'
            subprocess.run([compiler,'-std=c11','-Wall','-Wextra','-Werror',
                '-fPIC','-shared','-fvisibility=hidden','-DASQM_COUNTER_FIXTURE',
                '-I',str(root/'tests/fixtures'),str(shadow.SOURCE),'-o',str(lib)],
                capture_output=True,check=True,timeout=30)
            handle=ctypes.CDLL(str(lib))
            handle.fixture_mode.argtypes=[ctypes.c_uint]
            handle.fixture_mode.restype=None
            handle.fixture_frees.argtypes=[]
            handle.fixture_frees.restype=ctypes.c_uint
            reader=shadow.CounterReader(handle)
            handle.fixture_mode(0)
            self.assertEqual(reader.collect('pppoe0'),dict(schema=1,ifindex=7,
                counters=[2**64-1,2**63]))
            self.assertEqual(handle.fixture_frees(),1)
            from native_counter_source import WanReader
            wan=WanReader(handle)
            handle.fixture_mode(10)
            self.assertEqual(wan.collect('pppoe0')['counters'],[2**64-1,2**63])
            self.assertEqual(wan.local,bytes([192,0,2,1]))
            for mode,flag in ((10,1),(15,2),(17,1)):
                handle.fixture_mode(mode)
                sample,(idx,rows)=wan.collect_link('pppoe0')
                self.assertEqual((idx,sample['counters'],handle.fixture_frees()),(7,[2**64-1,2**63],1))
                self.assertEqual(rows[0],bytes([192,0,2,1]+[255]*4+
                    ([192,0,2,2]+[0]*4 if flag==1 else [0]*4+[192,0,2,2])+[flag]))
            for mode in (0,11,12,8,13,14,16):
                handle.fixture_mode(mode)
                with self.assertRaises(ValueError):
                    wan.collect_link('pppoe0')
                self.assertIsNone(wan.local)
                self.assertEqual(handle.fixture_frees(),1)
            for mode in (0,11,12,8):
                handle.fixture_mode(mode)
                with self.assertRaises(ValueError):
                    wan.collect('pppoe0')
                self.assertIsNone(wan.local)
                self.assertEqual(handle.fixture_frees(),1)
            for mode in range(1,10):
                with self.subTest(mode=mode):
                    handle.fixture_mode(mode)
                    index=ctypes.c_uint32(19)
                    rx=ctypes.c_uint64(23)
                    tx=ctypes.c_uint64(29)
                    self.assertNotEqual(reader.read(b'pppoe0',ctypes.byref(index),
                        ctypes.byref(rx),ctypes.byref(tx)),0)
                    self.assertEqual((index.value,rx.value,tx.value),(19,23,29))
                    self.assertEqual(handle.fixture_frees(),0 if mode in (1,2) else 1)

    def test_reused_cells_never_publish_a_previous_index(self):
        lib=self.library()
        reader=shadow.CounterReader(lib)
        for iface in ('pppoe0','pppoe0','pppoe1'):
            self.assertEqual(reader.collect(iface)['ifindex'],7)
            self.assertEqual(lib.asqm_read_counters.call_args.args[0],iface.encode())
        lib.asqm_read_counters.side_effect=None
        lib.asqm_read_counters.return_value=0
        with self.assertRaises(ValueError):
            reader.collect('pppoe1')

    def test_fixed_width_abi_and_unsigned_values(self):
        lib=self.library(rx=2**64-1)
        reader=shadow.CounterReader(lib)
        self.assertEqual(reader.collect('pppoe0'),
                         dict(schema=1,ifindex=7,counters=[2**64-1,123]))
        self.assertEqual(lib.asqm_read_counters.call_args.args[0],b'pppoe0')
        self.assertEqual(lib.asqm_read_counters.restype,ctypes.c_int)
        for bad in ('','x'*16,'pppoe0;','a/b','\x00','é',None):
            with self.assertRaises(ValueError):
                reader.collect(bad)
        lib.asqm_read_counters.assert_called_once()

    def test_abi_mismatch_and_failed_reads_publish_nothing(self):
        with self.assertRaises(ValueError):
            shadow.CounterReader(self.library(abi=2))
        for lib in (self.library(code=-1),self.library(index=0)):
            with self.assertRaises(ValueError):
                shadow.CounterReader(lib).collect('pppoe0')

    def test_unverified_state_never_loads_or_compiles(self):
        with patch.object(shadow.acceptance,'stopped_lease',side_effect=BlockingIOError), \
                patch.object(shadow.native_library,'counter_library') as load:
            result=shadow.collect(5)
        self.assertFalse(result['ok'])
        self.assertEqual(result['failed_stage'],'lease')
        load.assert_not_called()

    def test_native_counter_brackets_and_epoch_refusals(self):
        for kind in ('ok','index','counter','regressed','route','source','generation'):
            with self.subTest(kind=kind):
                held=[]
                @contextmanager
                def lease():
                    held.append(True)
                    try:
                        yield lambda:self.assertTrue(held)
                    finally:
                        held.pop()
                state=dict(ok=True,fingerprint='a'*64)
                after=dict(state,fingerprint='b'*64) if kind=='source' else state
                rows=[dict(schema=1,ifindex=7,counters=[110,210]),
                      dict(schema=1,ifindex=8 if kind=='index' else 7,counters=[130,230])]
                if kind=='counter':
                    rows[1]['counters']=[999,230]
                if kind=='regressed':
                    rows[1]['counters']=[110,210]
                counters=[(100,200),(120,220),(120,220),(140,240)]
                if kind=='regressed':
                    counters[2:]=[(100,200),(115,215)]
                routes=['c'*64]*8
                if kind=='route':
                    routes[4]='d'*64
                reader=Mock()
                reader.collect.side_effect=rows
                @contextmanager
                def library(data,digest,guard):
                    self.assertTrue(held)
                    self.assertEqual(data,b'fixture')
                    self.assertEqual(digest,shadow.native_library.digest(data))
                    guard()
                    guard()
                    yield Mock()
                from contextlib import nullcontext
                gate=Mock()
                def hold(*args):
                    if args and kind=='generation' and reader.collect.call_count:
                        raise ValueError('fixture generation changed')
                    return nullcontext('generation')
                gate.hold.side_effect=hold
                with patch.object(shadow.acceptance,'stopped_lease',side_effect=lease), \
                        patch.object(shadow.acceptance,'stopped_observation',side_effect=[state,after]), \
                        patch.object(shadow.shadow,'read_source',return_value=b'fixture'), \
                        patch.object(shadow.native_library,'counter_library',side_effect=library) as load, \
                        patch.object(shadow.acceptance.native_backend,'FirewallEpoch',return_value=gate), \
                        patch.object(shadow,'CounterReader',return_value=reader), \
                        patch.object(shadow.sqm,'snapshot',return_value=((10,20),(155.,30.),('d','u'))), \
                        patch.object(shadow.sqm,'route_identity',side_effect=routes), \
                        patch.object(shadow.sqm,'run'), \
                        patch.object(shadow.sqm,'parse_counter_link',side_effect=[(7,c) for c in counters]):
                    result=shadow.collect(2)
                self.assertEqual(result['ok'],kind=='ok',result)
                self.assertFalse(result['production_authorization'])
                self.assertFalse(result['native_backend_active'])
                self.assertFalse(held)
                load.assert_called_once()
                self.assertEqual(gate.hold.call_args_list[0].args,())
                self.assertTrue(all(call.args==('generation',) for call in gate.hold.call_args_list[1:]))
                if kind=='regressed':
                    reader.collect.assert_called_once()
                if kind=='ok':
                    self.assertEqual(result['subprocesses_per_native_read'],0)
                    self.assertEqual(result['samples'],2)
                else:
                    self.assertIn(result['failed_stage'],('observation','final_state'))


    def test_pinned_counter_brackets_and_native_only_intermediate_reads(self):
        reader=Mock()
        reader.collect.side_effect=[dict(schema=1,ifindex=7,counters=[110,210]),
            dict(schema=1,ifindex=7,counters=[130,230]),
            dict(schema=1,ifindex=7,counters=[150,250])]
        cli=Mock(side_effect=[(100,200),(120,220),(140,240),(160,260)])
        pinned=shadow.PinnedCounter(reader,'pppoe0',cli)
        self.assertEqual(pinned(),(110,210))
        self.assertEqual(pinned(),(130,230))
        self.assertEqual(pinned.read(verify=True),(150,250))
        self.assertEqual((pinned.native_reads,pinned.parity_checks,cli.call_count),(3,2,4))

    def test_pinned_counter_never_falls_back_or_reopens_failed_epoch(self):
        first=dict(schema=1,ifindex=7,counters=[110,210])
        for invalid in (dict(first,ifindex=8),dict(first,counters=[109,210]),
                        dict(first,counters=[True,220]),dict(first,private='not accepted'),
                        OSError('fixture')):
            reader=Mock()
            reader.collect.side_effect=[first,invalid]
            cli=Mock(side_effect=[(100,200),(120,220)])
            pinned=shadow.PinnedCounter(reader,'pppoe0',cli)
            pinned()
            with self.assertRaises((ValueError,OSError)):
                pinned()
            self.assertTrue(pinned.closed)
            with self.assertRaises(ValueError):
                pinned.read(verify=True)
            self.assertEqual(reader.collect.call_count,2)
            self.assertEqual(cli.call_count,2)

    def test_pinned_counter_refuses_cli_reset_at_parity_boundary(self):
        reader=Mock()
        reader.collect.side_effect=[dict(schema=1,ifindex=7,counters=[110,210]),
                                    dict(schema=1,ifindex=7,counters=[150,250])]
        pinned=shadow.PinnedCounter(reader,'pppoe0',
                    Mock(side_effect=[(100,200),(120,220),(109,240),(160,260)]))
        pinned()
        with self.assertRaises(ValueError):
            pinned.read(verify=True)
        self.assertEqual(pinned.native_reads,1)
        self.assertTrue(pinned.closed)


    def test_pinned_counter_preserves_trailing_cli_high_water_mark(self):
        reader=Mock()
        reader.collect.side_effect=[dict(schema=1,ifindex=7,counters=[110,210]),
                                    dict(schema=1,ifindex=7,counters=[119,230])]
        pinned=shadow.PinnedCounter(reader,'pppoe0',Mock(side_effect=[(100,200),(120,220)]))
        pinned()
        with self.assertRaises(ValueError):
            pinned()
        self.assertTrue(pinned.closed)


    def test_counter_fault_categories_are_terminal_and_do_not_export_values(self):
        first=dict(schema=1,ifindex=7,counters=[110,210])
        for rows,cli_values,reason in (
                ([first,dict(first,ifindex=8)],[(100,200),(120,220)],'native_epoch'),
                ([first,dict(first,counters=[True,220])],[(100,200),(120,220)],'native_schema'),
                ([first,OSError('/private/path')],[(100,200),(120,220)],'native_read'),
                ([first,dict(first,counters=[150,250])],[(100,200),(120,220),(140,240),(149,260)],'cli_parity'),
                ([first],[(100,200),(120,220),OSError('/private/path')],'cli_before'),
                ([first,dict(first,counters=[150,250])],[(100,200),(120,220),(140,240),OSError('/private/path')],'cli_after')):
            reader=Mock()
            reader.collect.side_effect=rows
            pinned=shadow.PinnedCounter(reader,'pppoe0',Mock(side_effect=cli_values))
            pinned()
            with self.assertRaises(shadow.CounterEpochFault) as caught:
                pinned.read(verify=reason.startswith('cli_'))
            self.assertEqual(caught.exception.reason,reason)
            self.assertEqual(str(caught.exception),reason)
            self.assertEqual(pinned.failure,reason)
            self.assertTrue(pinned.closed)
            with self.assertRaises(ValueError):
                pinned.read()


    def test_periodic_parity_is_enforced_by_source_and_retirement_is_terminal(self):
        reader=Mock()
        index=0
        def native(_):
            nonlocal index
            index+=1
            return dict(schema=1,ifindex=7,counters=[index*100,index*100])
        reader.collect.side_effect=native
        cli=Mock(side_effect=lambda:(index*100,index*100))
        pinned=shadow.PinnedCounter(reader,'pppoe0',cli,parity_interval=2)
        self.assertEqual([pinned() for _ in range(5)],[(i*100,i*100) for i in range(1,6)])
        self.assertEqual(pinned.parity_checks,3)
        self.assertEqual(cli.call_count,6)
        pinned.retire()
        pinned.retire()
        with self.assertRaises(ValueError):
            pinned.read(verify=True)
        self.assertEqual(reader.collect.call_count,5)
        for interval in (0,True,61,2.5):
            with self.assertRaises(ValueError):
                shadow.PinnedCounter(reader,'pppoe0',cli,parity_interval=interval)

    def test_reusable_counter_source_has_no_lab_dependencies(self):
        import subprocess
        root=Path(__file__).resolve().parents[1]
        command='import sys; import native_counter_source; assert not any(v in sys.modules for v in ("native_api_shadow","native_rc5_acceptance","adaptive_sqm"))'
        p=subprocess.run([sys.executable,'-E','-s','-B','-c',command],
                         cwd=root/'contrib/experimental',capture_output=True,timeout=10)
        self.assertEqual(p.returncode,0,p.stderr.decode(errors='replace'))


    def test_elapsed_parity_budget_forces_check_even_with_few_reads(self):
        now=[0.]
        reader=Mock(return_value=None)
        reader.collect.return_value=dict(schema=1,ifindex=7,counters=[100,200])
        cli=Mock(return_value=(100,200))
        pinned=shadow.PinnedCounter(reader,'pppoe0',cli,parity_interval=10,
            max_parity_seconds=5,clock=lambda:now[0])
        pinned()
        self.assertTrue(pinned.last_bracketed)
        now[0]=4.9
        pinned()
        self.assertFalse(pinned.last_bracketed)
        now[0]=5.
        pinned()
        self.assertTrue(pinned.last_bracketed)
        self.assertEqual((pinned.native_reads,pinned.parity_checks,cli.call_count),(3,2,4))
        pinned.retire()
        self.assertFalse(pinned.last_bracketed)

    def test_native_only_read_must_finish_before_parity_expiry_or_close(self):
        now=[0.]
        reader=Mock()
        reader.collect.return_value=dict(schema=1,ifindex=7,counters=[100,200])
        cli=Mock(return_value=(100,200))
        pinned=shadow.PinnedCounter(reader,'pppoe0',cli,max_parity_seconds=5,
            clock=lambda:now[0])
        pinned()
        now[0]=4.9
        def slow(_):
            now[0]=5.
            return dict(schema=1,ifindex=7,counters=[100,200])
        reader.collect.side_effect=slow
        with self.assertRaises(shadow.CounterEpochFault) as caught:
            pinned()
        self.assertEqual(caught.exception.reason,'native_epoch')
        self.assertTrue(pinned.closed)
        self.assertFalse(pinned.last_bracketed)
        self.assertEqual(pinned.native_reads,1)
        self.assertEqual(cli.call_count,2)

    def test_parity_clock_regression_and_invalid_limits(self):
        reader=Mock()
        reader.collect.return_value=dict(schema=1,ifindex=7,counters=[100,200])
        for invalid in (0,True,61,float('nan'),float('inf'),'5'):
            with self.assertRaises(ValueError):
                shadow.PinnedCounter(reader,'pppoe0',Mock(),max_parity_seconds=invalid)
        for bad in (None,float('nan'),float('inf'),True,9.):
            clock=Mock(side_effect=(10.,10.,bad))
            pinned=shadow.PinnedCounter(reader,'pppoe0',Mock(return_value=(100,200)),
                max_parity_seconds=5,clock=clock)
            pinned()
            with self.assertRaises(shadow.CounterEpochFault):
                pinned()
            self.assertTrue(pinned.closed)
            self.assertFalse(pinned.last_bracketed)

    def test_explicit_and_time_brackets_renew_the_read_budget(self):
        reader=Mock()
        reader.collect.return_value=dict(schema=1,ifindex=7,counters=[100,200])
        cli=Mock(return_value=(100,200))
        now=[0.]
        pinned=shadow.PinnedCounter(reader,'pppoe0',cli,parity_interval=4,
            max_parity_seconds=10,clock=lambda:now[0])
        brackets=[]
        for i in range(12):
            now[0]=float(i) if i<6 else float(i+10)
            pinned.read(verify=i==3)
            if pinned.last_bracketed:
                brackets.append(i)
        self.assertEqual(brackets,[0,3,6,10])
        self.assertEqual((pinned.native_reads,pinned.parity_checks,cli.call_count),(12,4,8))

    def test_full_brackets_save_redundant_cli_pairs_without_widening_budget(self):
        # Same native endpoints, same explicit checks and time budget.
        # The previous absolute-modulo policy is emulated independently.
        def run(renew):
            reader=Mock()
            reader.collect.return_value=dict(schema=1,ifindex=7,counters=[100,200])
            cli=Mock(return_value=(100,200))
            now=[0.]
            source=shadow.PinnedCounter(reader,'pppoe0',cli,
                parity_interval=10 if renew else None,max_parity_seconds=10,clock=lambda:now[0])
            endpoints=[]
            values=[]
            for i in range(60):
                now[0]=float(i)
                full=i%10 in (7,8,9)
                values.append(source.read(verify=full or (not renew and i%10==0)))
                if source.last_bracketed:
                    endpoints.append(i)
                self.assertLessEqual(i-endpoints[-1],9)
                self.assertTrue(not full or source.last_bracketed)
            return values,endpoints,cli.call_count
        new,brackets,calls=run(True)
        old,old_brackets,old_calls=run(False)
        self.assertEqual(new,old)
        self.assertEqual(brackets,[0]+[i for i in range(60) if i%10 in (7,8,9)])
        self.assertEqual((calls,old_calls),(38,48))
        self.assertEqual(len(old_brackets)-len(brackets),5)

    def test_bad_leading_cli_never_invokes_native_or_trailing_read(self):
        for bad in ([100,200],(True,200),(-1,200),(2**64,200),None):
            reader=Mock()
            cli=Mock(return_value=bad)
            source=shadow.PinnedCounter(reader,'pppoe0',cli)
            with self.assertRaises(shadow.CounterEpochFault) as caught:
                source()
            self.assertEqual(caught.exception.reason,'cli_before')
            self.assertTrue(source.closed)
            self.assertFalse(source.last_bracketed)
            self.assertEqual(source.native_reads,0)
            reader.collect.assert_not_called()
            cli.assert_called_once()

    def test_regressed_cli_and_native_below_leading_cli_stop_early(self):
        for reason,leading,current,native_calls in (
                ('cli_before',(119,240),(150,250),1),
                ('cli_parity',(140,240),(139,250),2)):
            reader=Mock()
            reader.collect.side_effect=[dict(schema=1,ifindex=7,counters=[110,210]),
                dict(schema=1,ifindex=7,counters=list(current))]
            cli=Mock(side_effect=[(100,200),(120,220),leading])
            source=shadow.PinnedCounter(reader,'pppoe0',cli,parity_interval=1)
            source()
            with self.assertRaises(shadow.CounterEpochFault) as caught:
                source()
            self.assertEqual(caught.exception.reason,reason)
            self.assertTrue(source.closed)
            self.assertEqual(source.native_reads,1)
            self.assertEqual(source.parity_checks,1)
            self.assertEqual(reader.collect.call_count,native_calls)
            self.assertEqual(cli.call_count,3)
            self.assertFalse(source.last_bracketed)

    def test_slow_initial_or_forced_bracket_cannot_publish_new_epoch(self):
        for initial in (True,False):
            reader=Mock()
            reader.collect.return_value=dict(schema=1,ifindex=7,counters=[100,200])
            cli=Mock(return_value=(100,200))
            now=[0.]
            source=shadow.PinnedCounter(reader,'pppoe0',cli,max_parity_seconds=5,
                clock=lambda:now[0])
            if not initial:
                source()
                now[0]=1.
            before=(source.native_reads,source.parity_checks,source.last_parity_at)
            def trailing():
                now[0]+=5.
                return (100,200)
            # Advance the clock only on the trailing independent read.
            calls=[0]
            def read_cli():
                calls[0]+=1
                return trailing() if calls[0]==2 else (100,200)
            cli.side_effect=read_cli
            with self.assertRaises(shadow.CounterEpochFault) as caught:
                source.read(verify=True)
            self.assertEqual(caught.exception.reason,'native_epoch')
            self.assertTrue(source.closed)
            self.assertFalse(source.last_bracketed)
            self.assertEqual((source.native_reads,source.parity_checks,source.last_parity_at),before)
            self.assertEqual(calls[0],2)

    def test_retired_counter_drops_reader_and_cli_references(self):
        for fault in (False,True):
            reader=Mock()
            reader.collect.return_value=dict(schema=1,ifindex=7,counters=[100,200])
            cli=Mock(return_value=(100,200))
            source=shadow.PinnedCounter(reader,'pppoe0',cli)
            source()
            if fault:
                reader.collect.side_effect=OSError('fixture')
                with self.assertRaises(shadow.CounterEpochFault):
                    source()
            else:
                source.retire()
            self.assertTrue(source.closed)
            self.assertIsNone(source.reader)
            self.assertIsNone(source.cli)
            self.assertEqual(source.native_reads,1)
            self.assertFalse(source.last_bracketed)
            calls=(reader.collect.call_count,cli.call_count)
            source.retire()
            with self.assertRaises(ValueError):
                source()
            self.assertEqual((reader.collect.call_count,cli.call_count),calls)

    def test_owner_shadow_reuses_library_and_checks_cross_epoch_highwater(self):
        from contextlib import nullcontext
        import native_library
        import native_counter_source
        state=dict(ok=True,fingerprint='a'*64)
        for fault in ('none','index','reset','final'):
            reader=Mock()
            rows=[dict(schema=1,ifindex=7,counters=[100,200]) for _ in range(4)]
            if fault=='index':
                rows[2]['ifindex']=8
            reader.collect.side_effect=rows
            cli=[(100,200)]*8
            if fault=='reset':
                cli[4]=(99,200)
            gate=Mock()
            gate.hold.side_effect=lambda *a,**kw:nullcontext('generation')
            after=dict(state,fingerprint='b'*64) if fault=='final' else state
            lease=Mock()
            library=Mock(return_value=nullcontext(Mock()))
            with patch.object(shadow.acceptance,'stopped_lease',return_value=nullcontext(lease)), \
                    patch.object(shadow.acceptance,'stopped_observation',side_effect=[state,after]), \
                    patch.object(shadow.acceptance.native_backend,'FirewallEpoch',return_value=gate), \
                    patch.object(shadow.shadow,'read_source',return_value=b'fixture'), \
                    patch.object(shadow.sqm,'IFACE','pppoe0'), \
                    patch.object(shadow.sqm,'route_identity',return_value='c'*64), \
                    patch.object(shadow.sqm,'snapshot',return_value=('fixture',)), \
                    patch.object(shadow.sqm,'run',return_value='fixture'), \
                    patch.object(shadow.sqm,'parse_counter_link',side_effect=[(7,c) for c in cli]), \
                    patch.object(native_library,'counter_library',library), \
                    patch.object(native_counter_source,'CounterReader',return_value=reader) as create:
                result=shadow.collect_owner(4,2)
            self.assertEqual(result['ok'],fault=='none')
            library.assert_called_once()
            self.assertEqual(create.call_count,2)
            if fault=='none':
                self.assertEqual((result['samples'],result['epochs'],result['native_reads'],
                    result['cli_parity_checks'],result['cli_counter_reads'],result['library_contexts']),
                    (4,2,4,4,8,1))
                self.assertFalse(result['production_authorization'])
            else:
                self.assertNotIn('samples',result)
                self.assertNotIn('bracket_wall',result)
                self.assertEqual(result['failed_stage'],'final_state' if fault=='final' else 'observation')
            self.assertEqual(gate.hold.call_args_list[0].args,())
            self.assertTrue(all(call.args==('generation',) for call in gate.hold.call_args_list[1:]))

    def test_owner_shadow_refuses_invalid_budget_and_unverified_lease_before_build(self):
        import native_library
        with patch.object(native_library,'counter_epoch_owner') as owner, \
                patch.object(shadow.acceptance,'stopped_lease',side_effect=BlockingIOError):
            for args in ((True,2),(4,True),(4,1),(3,2),(5,2),(101,2)):
                with self.assertRaises(ValueError):
                    shadow.collect_owner(*args)
            result=shadow.collect_owner(4,2)
            self.assertFalse(result['ok'])
            self.assertEqual(result['failed_stage'],'lease')
            owner.assert_not_called()

    def test_shared_counter_scope_pins_generation_and_checks_both_bracket_edges(self):
        from contextlib import nullcontext
        gate=Mock()
        gate.hold.return_value=nullcontext('generation')
        lease=Mock()
        with patch.object(shadow.acceptance.native_backend,'FirewallEpoch',return_value=gate), \
                patch.object(shadow.sqm,'IFACE','pppoe0'), \
                patch.object(shadow.sqm,'route_identity',return_value='route') as route, \
                patch.object(shadow.sqm,'snapshot',return_value='snapshot') as snapshot:
            scope=shadow.CounterScope(lease)
            with scope.bracket():
                pass
            self.assertEqual((route.call_count,snapshot.call_count),(3,3))
            self.assertEqual(lease.call_count,3)
            with self.assertRaises(ValueError):
                with scope.bracket():
                    route.return_value='changed'
            self.assertEqual(gate.hold.call_args_list[0].args,())
            self.assertTrue(all(call.args==('generation',) for call in gate.hold.call_args_list[1:]))

    def test_counter_benchmark_refuses_slow_full_bracket_even_if_each_part_is_fast(self):
        from contextlib import nullcontext
        gate=Mock()
        gate.hold.return_value=nullcontext('generation')
        state=dict(ok=True,fingerprint='a'*64)
        reader=Mock()
        reader.collect.return_value=dict(schema=1,ifindex=7,counters=[100,200])
        for ticks in ((0.,6.,7.,10.),(0.,1.,2.,1.5)):
            with patch.object(shadow.acceptance,'stopped_lease',return_value=nullcontext(Mock())), \
                    patch.object(shadow.acceptance,'stopped_observation',return_value=state), \
                    patch.object(shadow.acceptance.native_backend,'FirewallEpoch',return_value=gate), \
                    patch.object(shadow.shadow,'read_source',return_value=b'fixture'), \
                    patch.object(shadow.native_library,'counter_library',return_value=nullcontext(Mock())), \
                    patch.object(shadow,'CounterReader',return_value=reader), \
                    patch.object(shadow.sqm,'route_identity',return_value='route'), \
                    patch.object(shadow.sqm,'snapshot',return_value='snapshot'), \
                    patch.object(shadow.sqm,'run'), \
                    patch.object(shadow.sqm,'parse_counter_link',return_value=(7,(100,200))), \
                    patch.object(shadow.time,'monotonic',side_effect=ticks):
                result=shadow.collect(1)
            self.assertFalse(result['ok'])
            self.assertEqual(result['failed_stage'],'observation')
            self.assertNotIn('native',result)

class ReferenceEndpointTests(unittest.TestCase):
    def source(self,rows,reference=(15,25),**kw):
        reader=Mock()
        reader.collect.side_effect=[dict(schema=1,ifindex=i,counters=[a,b]) for i,a,b in rows]
        cli=Mock(return_value=reference)
        return shadow.ReferenceEndpoint(reader,'pppoe0',cli,**kw)

    def test_middle_and_trailing_watermark(self):
        src=self.source([(7,10,20),(7,20,30),(7,19,30)])
        self.assertEqual(src.read(),(15,25))
        self.assertEqual(src.minimum,(20,30))
        src.cli.check.assert_called_once_with(7)
        with self.assertRaises(shadow.CounterEpochFault):
            src.read()
        self.assertTrue(src.closed)
        self.assertIsNone(src.reader)
        self.assertIsNone(src.cli)

    def test_reject_drift_and_malformed_boundaries(self):
        for reference,last in [((9,25),(7,20,30)),((15,31),(7,20,30)),
                ((15,25),(8,20,30)),((True,25),(7,20,30)),((15,25),(7,20,2**64))]:
            src=self.source([(7,10,20),last],reference)
            with self.assertRaises(shadow.CounterEpochFault):
                src.read()
            self.assertFalse(src.last_bracketed)
            self.assertEqual(src.parity_checks,0)
        src=self.source([(7,10,20),(7,20,30)])
        src.cli.check.side_effect=ValueError()
        with self.assertRaises(shadow.CounterEpochFault):
            src.read()
        self.assertTrue(src.closed)

    def test_deadlines_and_forced_refresh(self):
        src=self.source([(7,15,25)]*8,clock=Mock(side_effect=[0,1,2,3,12,13,14,24]))
        src.read()
        src.read(verify=True)
        src.read()
        self.assertEqual(src.parity_checks,3)
        with self.assertRaises(shadow.CounterEpochFault):
            src.read()
        self.assertTrue(src.closed)

    def test_epoch_budget(self):
        from contextlib import nullcontext
        scope=Mock(interface='pppoe0')
        scope.bracket.side_effect=lambda:nullcontext()
        reader=Mock()
        reader.collect.return_value=dict(schema=1,ifindex=7,counters=[100,200])
        with patch.object(shadow.time,'sleep'), patch.object(shadow.sqm,'run') as cli, patch.object(
                shadow.sqm,'parse_counter_link',return_value=(7,(100,200))):
            trial=shadow.sparse_trial(reader,scope,20,2,reference_endpoint=True)
            self.assertEqual((cli.call_count,reader.collect.call_count),(6,26))
            self.assertEqual(trial['modeled_netstat_calls_saved'],14)
            self.assertEqual(trial['peak_native_only_run'],4)
            self.assertEqual(trial['native_reads'],26)

    def test_median_all_orders_and_ties(self):
        from itertools import product
        from statistics import median
        from trusted_measurements import median_three
        for values in product((0.,0.125,3.,91.),repeat=3):
            self.assertEqual(median_three(*values),median(values))

    def test_interleaved_cost_and_wrong_link(self):
        from contextlib import nullcontext
        scope=Mock(interface='pppoe0')
        scope.bracket.side_effect=lambda:nullcontext()
        reader=Mock()
        reader.collect.return_value=dict(schema=1,ifindex=7,counters=[100,200])
        with patch.object(shadow.time,'sleep'), patch.object(shadow.sqm,'run') as cli, patch.object(
                shadow.sqm,'parse_counter_link',return_value=(7,(100,200))) as parse:
            trial=shadow.compare_trial(reader,scope,20)
            self.assertEqual((cli.call_count,reader.collect.call_count),(25,25))
            self.assertEqual(trial['candidate_netstat_calls'],5)
            self.assertEqual(trial['control_netstat_calls'],20)
            parse.side_effect=[(8,(100,200)),(7,(100,200))]
            with self.assertRaises(ValueError):
                shadow.compare_trial(reader,scope,20)
