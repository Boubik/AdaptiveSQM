"""Offline WAN transport and post-write epoch regressions."""
import errno
import unittest
from unittest.mock import Mock
from test_beta11 import prime
import virtual_native_load as load


class BetaThirteen(unittest.TestCase):
    def test_denial_recovery(self):
        for enabled,expected in [(False,28),(True,3)]:
            row=load.replay('transport',160,recover=True,sparse=True,permission=True,adaptive=enabled)
            self.assertEqual((row['fallbacks'],row['recoveries'],row['cli_echo_rounds']),(1,1,expected))

    def test_repeated_denial(self):
        a=Mock()
        r=prime.light.Recovery(Mock(),lambda:a,{},clock=lambda:100.)
        r.failed(a,'transport',early=True)
        self.assertEqual(r.until,105)
        r.failed(a,'transport',early=True)
        self.assertEqual(r.until,160)
        r.failed(a,'transport')
        self.assertEqual(r.until,220)

    def test_permission_detail(self):
        for code,name in ((errno.EACCES,'eacces'),(errno.EPERM,'eperm')):
            e=OSError(code,'private')
            wrapper=ValueError()
            wrapper.__cause__=e
            for sent,stage in ((None,'unknown'),(0,'send'),(2,'send'),(3,'after_send')):
                e.echo_sent=sent
                self.assertEqual(prime.light.permission_detail(wrapper),dict(denial=name,progress=stage))

    def test_rebuild_after_write(self):
        for fault in (lambda a,l:setattr(a,'route_reference',-19),lambda a,l:setattr(a.window,'left',0)):
            old,_,traffic=prime.bracket(True,compact=True,fault=fault)
            new,count,current=prime.bracket(True,compact=True,adaptive=True,fault=fault)
            self.assertEqual((sum(old.values()),sum(new.values()),new['ipfw'],new['route']),(41,11,3,6))
            self.assertEqual((current,count),(traffic,1))

    def test_rebuild_drift(self):
        def changed(a,l):
            a.window.left=0
            l.routes.collect_set.return_value=()
        with self.assertRaises(ValueError):
            prime.bracket(True,compact=True,adaptive=True,fault=changed)
