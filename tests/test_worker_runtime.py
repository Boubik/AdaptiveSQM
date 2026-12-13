from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'contrib/experimental'))
import worker_runtime as runtime

RATES=[120000,25000]
FLOORS=[35000,6000]
CAPS=[180000,35000]


class WorkerRuntimeTests(unittest.TestCase):
    def test_custom_settings_copied_and_validated(self):
        result=runtime.settings(RATES,FLOORS,CAPS,(10,15,30))
        self.assertEqual(result,[RATES,FLOORS,CAPS,[10,15,30]])
        result[0][0]=1
        self.assertEqual(RATES[0],120000)

    def test_invalid_trusted_settings(self):
        for rates,floors,caps,thresholds in (
            ([True,25000],FLOORS,CAPS,(10,15,30)),
            ([200000,25000],FLOORS,CAPS,(10,15,30)),
            (RATES,FLOORS,CAPS,(30,15,10)),
            (RATES,FLOORS,CAPS,(10,15,float('inf')))):
            with self.subTest(thresholds=thresholds),self.assertRaises(ValueError):
                runtime.settings(rates,floors,caps,thresholds)

    def test_launch_rejects_root_identity_and_unbounded_session(self):
        with patch.object(runtime.os,'geteuid',return_value=0), \
                patch.object(runtime.platform,'system',return_value='FreeBSD'), \
                patch.object(runtime.subprocess,'Popen') as popen:
            for uid,gid,count,capsicum in ((0,1,1,True),(1,0,1,True),
                    (1,1,0,True),(1,1,3601,True),(1,1,1,False)):
                with self.assertRaises(ValueError):
                    runtime.start(None,uid,gid,count,capsicum,RATES,FLOORS,CAPS)
            popen.assert_not_called()

    def test_native_session_refuses_non_freebsd(self):
        with patch.object(runtime.platform,'system',return_value='Linux'), \
                patch.object(runtime.socket,'socketpair') as pair:
            with self.assertRaises(ValueError):
                with runtime.session(1,1,10,RATES,FLOORS,CAPS):
                    pass
            pair.assert_not_called()

    def test_fixed_child_source_compiles(self):
        compile(runtime.child_source(),'<worker>','exec')
