"""Fresh readback, forced burst and WAN continuity. Virtual I/O only."""
import unittest
from unittest.mock import patch
from test_beta11 import prime,sim
import virtual_beta15_cost as cost
from trusted_measurements import ProbeQuorumFault


class Fifteen(unittest.TestCase):
    def test_commit_cost_and_independent_exit(self):
        old=cost.commit(False)
        new=cost.commit(True)
        self.assertEqual(old['total'],51)
        self.assertEqual(new['calls'],dict(ipfw=16,route=12,ping=9,ifconfig=4))
        self.assertEqual(new['stats']['proof_verified'],3)
        self.assertEqual(new['stats']['extra_native'],5)

    def test_cold_and_expired(self):
        for age in (20,32,90):
            self.assertEqual(cost.commit(True,age)['calls'],cost.commit(False,age)['calls'])
        for field,value in [('force_parity',True),('address_count',59),('address_at',-100)]:
            row=cost.commit(True,inject=lambda f:setattr(f.adapter,field,value))
            self.assertGreaterEqual(row['calls']['ipfw'],19)
            self.assertGreaterEqual(row['calls']['route'],15)

    def test_kernel_rate_mismatch_after_write(self):
        def stale(f):
            f.on_pipe=lambda:None
        with self.assertRaisesRegex(ValueError,'Native bandwidth'):
            cost.commit(True,inject=stale)

    def test_post_write_route_drift(self):
        def drift(f):
            def change():
                f.pipe=True
                f.adapter.routes.collect_set.return_value=(('pppoe0','192.0.2.99',7),)*3
            f.on_pipe=change
        with patch.object(sim.sqm,'write_rate',wraps=sim.sqm.write_rate) as writer:
            with self.assertRaises(sim.sqm.WANInterrupted):
                cost.commit(True,inject=drift)
            self.assertEqual(writer.call_count,1)

    def test_pre_dispatch_route_drift(self):
        def drift(f):
            f.adapter.routes.collect_set.side_effect=[f.paths]*3+[()]
        with patch.object(sim.sqm,'write_rate',side_effect=AssertionError):
            with self.assertRaises((ValueError,sim.sqm.WANInterrupted)):
                cost.commit(True,inject=drift)

    def test_credit_limit(self):
        for n in range(5):
            row=cost.commit(True,inject=lambda f:setattr(f.adapter.window,'left',n))
            self.assertGreaterEqual(row['calls']['ipfw'],19)
            self.assertLessEqual(row['stats']['extra_native'],n)

    def test_burst(self):
        self.assertEqual(cost.burst(True),dict(ipfw=12,route=12,ifconfig=4,ping=3,netstat=2))
        self.assertEqual(cost.burst(False),dict(ipfw=18,route=18,ifconfig=6,ping=9,netstat=4))
        # Seventh observation must be fully strict again.
        a,b=cost.burst(True,6),cost.burst(True,7)
        self.assertEqual(a,dict(ipfw=21,route=21,ifconfig=7,ping=6,netstat=3))
        self.assertEqual({k:b[k]-a[k] for k in a},dict(ipfw=6,route=6,ifconfig=2,ping=3,netstat=1))

    def test_third_counter_mismatch(self):
        def inject(i,a,link,c,v):
            if i==2:
                link.index=8
        with self.assertRaisesRegex(ValueError,'Forced counter parity'):
            cost.burst(True,6,inject)

    def test_second_pair_needs_fresh_parity(self):
        def expire(i,a,link,c,v):
            if i==3:
                a.counter.last_parity_at-=3
        row=cost.burst(True,6,expire)
        self.assertEqual((row['ping'],row['netstat']),(12,5))

    def test_second_pair_quorum(self):
        for target in (3,4):
            def inject(i,a,link,c,v):
                if i==target:
                    a.echo.return_value=(None,1.,None)
            with self.assertRaises(ProbeQuorumFault):
                cost.burst(True,6,inject)

    def test_late_wan_change(self):
        for target in (3,4,5):
            def inject(i,a,link,c,v):
                if i==target:
                    link.routes.collect_set.return_value=(('pppoe0','192.0.2.1',8),)*3
            with self.assertRaisesRegex(ValueError,'Post-prime WAN entry'):
                cost.burst(True,6,inject)

    def test_lost_replies(self):
        def inject(i,a,link,c,v):
            if i==1:
                a.echo.return_value=(None,1.,None)
        with self.assertRaises(ProbeQuorumFault):
            cost.burst(True,inject=inject)

    def test_interface_change(self):
        def inject(i,a,link,c,v):
            if i==1:
                link.index=8
        with self.assertRaises(ValueError):
            cost.burst(True,inject=inject)

    def test_expired_pair(self):
        def inject(i,a,link,c,v):
            if i==1:
                a.window.checked_at-=9
        row=cost.burst(True,inject=inject)
        self.assertEqual((row['ipfw'],row['route'],row['ping']),(18,18,6))

    def test_histogram_units(self):
        from test_beta13_monitor import monitor
        row=dict(samples=50,interval_seconds=60,cpu_percent_of_one_core=5.)
        result=monitor.interval_costs(row,{})
        self.assertEqual(result['broker_with_children_ms_per_sample'],60.)
        self.assertIsNone(result['ipfw_route_child_cpu_pct'])
        row['samples']=0
        self.assertIsNone(monitor.interval_costs(row,{})['broker_with_children_ms_per_sample'])

    def test_cold_calibration(self):
        def cold(i,a,link,c,v):
            c.baseline[0].clear()
        row=cost.burst(True,1,cold)
        self.assertEqual((row['ping'],row['netstat']),(3,2))

    def test_after_return_new_address(self):
        def drift(f):
            def change():
                f.pipe=True
                f.adapter.address_reader.collect.return_value=(8,())
            f.on_pipe=change
        with patch.object(sim.sqm,'write_rate',wraps=sim.sqm.write_rate) as writer:
            with self.assertRaises((ValueError,sim.sqm.WANInterrupted)):
                cost.commit(True,inject=drift)
            self.assertEqual(writer.call_count,1)

    def test_strict_exit_route_survives_fast_entry(self):
        def changed(i,a,link,c,v):
            if i==1:
                c.reader.route.return_value='b'*64
        with self.assertRaises(ValueError):
            cost.burst(True,inject=changed)

    def test_missing_probe_never_replayed(self):
        observed=[]
        def missing(i,a,link,c,v):
            observed.append(c.probes)
            a.echo.return_value=(None,None,None)
        with self.assertRaises(ProbeQuorumFault):
            cost.burst(True,inject=missing)
        observed[0].assert_not_called()

    def test_counter_drop(self):
        def dropped(i,a,link,c,v):
            if i==1:
                link.values=(1,1)
        with self.assertRaises(ValueError):
            cost.burst(True,inject=dropped)

    def test_reader_scope_unchanged(self):
        for age in (5,22,32):
            held=[]
            cost.commit(True,age,held.append)
            a=held[0].adapter
            self.assertEqual(a.route_reference,10-age)
            self.assertEqual(a.window.anchor[0][1],(200.,41.))
            self.assertIsNone(a.proof_stamp)

class Confirmation(unittest.TestCase):
    def confirm(self,enabled,inject=None,*,dispatch=False,traffic=199.):
        def run(f):
            c=sim.c
            sqm=sim.sqm
            now=[10.]
            clock=lambda:now[0]
            f.collector.paired_return=enabled
            f.collector.dispatch_pair=dispatch
            f.adapter.address_at=9
            f.adapter.address_count=0
            reader=c.broker_evidence.Reader(lambda:'a'*64,sqm.snapshot,sqm.route_identity,sqm.verify_online,clock=clock)
            first=reader.collect()
            policy=c.Policy('c'*64,first.identity,first.route,first.rates,
                            (40000,8000),(300000,60000),active=True,clock=clock)
            with c.tempfile.TemporaryDirectory() as work:
                path=c.Path(work)/'journal'
                sqm.begin_journal(path,first.route,sqm.snapshot())
                j=sqm.read_recovery(path)
                j['unconfirmed_increase']=dict(direction=0,before=[198.,41.],after=[200.,41.])
                sqm.atomic_json(path,j)
                b=c.native_backend.Backend(policy,reader,path,lambda:None)
                intent=c.native_backend.Intent('down',(198000,41000),first.rates)
                b.gain.begin(intent,196.)
                for _ in range(3):
                    now[0]+=1
                    b.observe_gain(reader.collect(),(traffic,1.),.5,.5,True,True)
                if traffic==196.:
                    self.assertFalse(b.confirm_gain())
                    self.assertEqual(sqm.read_recovery(path),j)
                    return b.gain.probe_state()
                f.calls.clear()
                if inject:
                    inject(f)
                try:
                    with patch.object(sqm,'write_rate',side_effect=AssertionError):
                        with sim.light.gain_checks(reader,f.collector):
                            self.assertTrue(b.confirm_gain())
                except Exception:
                    self.assertEqual(sqm.read_recovery(path),j)
                    raise
                finally:
                    self.assertFalse(hasattr(reader,'commit_edges'))
                    self.assertIs(reader.verify_online,sqm.verify_online)
                self.assertNotIn('unconfirmed_increase',sqm.read_recovery(path))
                return c.Counter(f.calls)
        return sim.transaction(5,compact=True,refresh=True,exercise=run)

    def test_confirm(self):
        old=self.confirm(False)
        self.assertEqual(old,dict(ipfw=9,route=15,ifconfig=5,ping=3))
        new=self.confirm(True)
        self.assertEqual(new,dict(ipfw=6,route=6,ifconfig=2,ping=3))
        self.assertEqual(self.confirm(True,lambda f:setattr(f.adapter,'force_parity',True)),old)

    def test_gateway_change(self):
        def change(f):
            f.adapter.routes.collect_set.return_value=(('pppoe0','192.0.2.99',7),)*3
        with self.assertRaises((ValueError,sim.sqm.WANInterrupted)):
            self.confirm(True,change)
