"""Native scope contract using only synthetic routes and addresses."""
import sys
from pathlib import Path
import unittest
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from native_scope_observation import PinnedScope
from native_address_shadow import cli_addresses


class NativeScopeTests(unittest.TestCase):
    def fixture(self):
        names=('1.1.1.1','8.8.8.8','9.9.9.9')
        rows=cli_addresses('inet 192.0.2.4 --> 192.0.2.1 netmask 0xffffffff')
        routes=(('pppoe0','192.0.2.1',7),)*3
        route=Mock()
        route.collect.side_effect=lambda t:routes[names.index(t)]
        address=Mock()
        address.collect.return_value=(7,rows)
        cli_route=Mock(return_value=tuple(v[:2] for v in routes))
        cli_address=Mock(return_value=rows)
        scope=PinnedScope('pppoe0',names,rows[0][:4],route,address,cli_route,cli_address)
        return scope,route,address,cli_route,cli_address,rows

    def test_native_scope_avoids_cli_between_independent_parity_checks(self):
        scope,route,address,cli_route,cli_address,rows=self.fixture()
        self.assertEqual(scope.read(verify=True),rows[0][:4])
        for _ in range(20):
            self.assertEqual(scope.read(),rows[0][:4])
            self.assertEqual(scope.local_address('pppoe0'),rows[0][:4])
        self.assertEqual(cli_route.call_count,2)
        self.assertEqual(cli_address.call_count,2)
        self.assertEqual(scope.read(verify=True),rows[0][:4])
        self.assertEqual(scope.native_reads,22)
        self.assertEqual(scope.parity_checks,2)
        self.assertEqual(scope.address_checks,20)
        self.assertEqual(route.collect.call_count,66)
        self.assertEqual(address.collect.call_count,64)
        self.assertEqual(cli_route.call_count,4)
        self.assertEqual(cli_address.call_count,4)
        scope.retire()
        scope.retire()
        for key in ('route_reader','address_reader','cli_routes','cli_addresses'):
            self.assertIsNone(getattr(scope,key))
        with self.assertRaises(ValueError):
            scope.addresses()
        self.assertEqual(address.collect.call_count,64)
        with self.assertRaises(ValueError):
            scope.read()
        with self.assertRaises(ValueError):
            scope.local_address('pppoe0')

    def test_scope_refuses_drift_and_permanently_retires(self):
        for fault in ('index','gateway','interface','address','mid_read','cli','bad_index'):
            with self.subTest(fault=fault):
                scope,route,address,cli_route,cli_address,rows=self.fixture()
                scope.read(verify=True)
                if fault=='index':
                    address.collect.return_value=(8,rows)
                elif fault=='gateway':
                    route.collect.side_effect=None
                    route.collect.return_value=('pppoe0','192.0.2.2',7)
                elif fault=='interface':
                    route.collect.side_effect=None
                    route.collect.return_value=('em0','192.0.2.1',7)
                elif fault=='address':
                    address.collect.return_value=(7,cli_addresses('inet 192.0.2.5 netmask 0xffffffff'))
                elif fault=='mid_read':
                    address.collect.side_effect=[(7,rows),(8,rows)]
                elif fault=='bad_index':
                    address.collect.return_value=(True,rows)
                else:
                    cli_route.return_value=(('pppoe0','192.0.2.9'),)*3
                with self.assertRaises(ValueError):
                    scope.read(verify=fault=='cli')
                self.assertTrue(scope.closed)
                self.assertEqual(scope.failure,{'index':'scope_route','gateway':'scope_epoch',
                    'interface':'scope_route','address':'scope_address','mid_read':'scope_address',
                    'cli':'scope_parity','bad_index':'scope_address'}[fault])
                with self.assertRaises(ValueError):
                    scope.local_address('pppoe0')

    def test_unpinned_or_changed_local_scope_never_returns_address(self):
        scope,*_=self.fixture()
        with self.assertRaises(ValueError):
            scope.read()
        self.assertTrue(scope.closed)
        scope,route,address,cli_route,cli_address,rows=self.fixture()
        scope.read(verify=True)
        address.collect.return_value=(9,rows)
        with self.assertRaises(ValueError):
            scope.local_address('pppoe0')
        self.assertTrue(scope.closed)
