"""Reproduce the old decoder discrepancy without a running service."""
import os
from pathlib import Path
import sys
import tempfile

import manage
sys.path[:0]=[str(manage.ROOT/'tests'),str(manage.ROOT)]
import test_isolated_publication as pub


def check():
    with tempfile.TemporaryDirectory() as work:
        root=Path(work)
        kit=manage.unpack(root,'ASQM-switch.tar.gz',manage.KIT,'ASQM-switch')
        seven=manage.load_seventh(root,True)
        eight=manage.load_eighth(root,True)
        nine=manage.load_ninth(root)
        ten=manage.load_tenth(root)
        eleven=manage.load_eleventh(root)
        twelve=manage.load_twelfth(root)
        thirteen=manage.load_thirteenth(root)
        fourteen=manage.load_fourteenth(root)
        fifteen=manage.load_fifteenth(root)
        f=pub.PublicationTests()
        try:
            f.setUp()
            f.status.update(supervisor_pid=os.getpid(),worker_pid=os.getppid())
            pub.sqm.atomic_json(f.state/'status.json',f.status)
            f.publisher=pub.telemetry.Publisher(f.state,pub.SESSION,os.getppid(),os.getpid(),
                                                'performance',clock=lambda:0.,metrics_interval=2)
            f.publisher.light_stats=dict.fromkeys(pub.sqm._NATIVE_LAYOUTS[7],0)
            f.publisher.light_stats.update(state='active',rounds=1,reads=1,echo_sent=3)
            f.publish()
            old=manage.signed_health(kit/'AdaptiveSQM-Beta',f.state)
            f.assertEqual(old['state'],'waiting_metrics')
            f.assertTrue(manage.signed_health(seven,f.state)['ready'])
            (f.state/'heartbeat').unlink()
            f.assertFalse(manage.signed_health(seven,f.state)['ready'])
            f.publisher=pub.telemetry.Publisher(f.state,pub.SESSION,os.getppid(),os.getpid(),
                                                'performance',clock=lambda:0.,metrics_interval=2)
            f.publisher.light_stats=dict.fromkeys(pub.sqm._NATIVE_LAYOUTS[11],0)
            f.publisher.light_stats.update(state='active',rounds=1,reads=1,echo_sent=3)
            f.publish()
            f.assertTrue(manage.signed_health(eight,f.state)['ready'])
            (f.state/'heartbeat').unlink()
            f.assertFalse(manage.signed_health(eight,f.state)['ready'])
            f.publisher=pub.telemetry.Publisher(f.state,pub.SESSION,os.getppid(),os.getpid(),
                                                'performance',clock=lambda:0.,metrics_interval=2)
            f.publisher.light_stats=dict.fromkeys(pub.sqm._NATIVE_LAYOUTS[15],0)
            f.publisher.light_stats.update(state='active',rounds=1,reads=1,echo_sent=3)
            f.publish()
            f.assertTrue(manage.signed_health(nine,f.state)['ready'])
            f.assertTrue(manage.signed_health(ten,f.state)['ready'])
            f.assertTrue(manage.signed_health(eleven,f.state)['ready'])
            f.assertTrue(manage.signed_health(twelve,f.state)['ready'])
            f.assertTrue(manage.signed_health(thirteen,f.state)['ready'])
            f.assertTrue(manage.signed_health(fourteen,f.state)['ready'])
            f.assertTrue(manage.signed_health(fifteen,f.state)["ready"])
            (f.state/'heartbeat').unlink()
            f.assertFalse(manage.signed_health(nine,f.state)['ready'])
            f.assertFalse(manage.signed_health(ten,f.state)['ready'])
            f.assertFalse(manage.signed_health(eleven,f.state)['ready'])
            f.assertFalse(manage.signed_health(twelve,f.state)['ready'])
            f.assertFalse(manage.signed_health(thirteen,f.state)['ready'])
            f.assertFalse(manage.signed_health(fourteen,f.state)['ready'])
            f.assertFalse(manage.signed_health(fifteen,f.state)["ready"])
        finally:
            f.doCleanups()


if __name__=='__main__':
    check()
