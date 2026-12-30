"""Read-only checks on synthetic FreeBSD process records."""
import unittest
from unittest.mock import patch
from rust.beta import monitor as mon


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.creds='42 asqm-worker 1700 1700 1700 1701 1701 1701 077 C 1701'
        self.files='''42 asqm-worker cwd v r------- - - /
42 asqm-worker 0 s rw------ rd,re UDS 0 0 -
42 asqm-worker 1 s rw------ wr,sd UDS 0 0 -
42 asqm-worker 2 v rw------ wr,sd - /dev/null'''
        self.row=dict(interval_seconds=60,samples=60,samples_per_minute=60,cpu_percent_of_one_core=2,
                      native_light=dict(end_state='active',rounds=60,shaper_fast_reads=9,fallbacks=0),
                      writes=2,confirmed_gains=1,initial_limit_mbps=[120,20],final_limit_mbps=[120,21],
                      resources=dict(controller=dict(open_descriptors=3,rss_kib=2560)))

    def verify(self,creds,files):
        def run(argv,**kwargs):
            self.assertEqual(argv[0],'/usr/bin/procstat')
            self.assertEqual(argv[-1],'42')
            return creds if argv[1]=='-s' else files
        mon.authority(42,1700,1701,run)

    def test_rights(self):
        self.verify(self.creds,self.files)
        for creds in (self.creds.replace(' C ',' - '),self.creds+' 0',self.creds.replace('1700','0')):
            with self.assertRaises(ValueError):
                self.verify(creds,self.files)
        for files in (self.files.replace('rd,re','all'),self.files.replace('cwd','ctty'),
                      self.files+'\n42 asqm-worker 3 v rw------ wr,sd - /dev/null'):
            with self.assertRaises(ValueError):
                self.verify(self.creds,files)

    def test_process_cpu(self):
        self.assertEqual(mon.cpu_seconds(' 0:01.25\n'),1.25)
        self.assertEqual(mon.cpu_seconds('01:05:02.30'),3902.3)
        self.assertIsNone(mon.cpu_seconds('nan'))
        self.assertIsNone(mon.cpu_seconds('0:78.11'))

    def test_summary(self):
        report=mon.summary(self.row)
        self.assertEqual(report['check'],'passed')
        self.assertEqual(report['fast_shaper_reads'],9)
        self.assertEqual(mon.summary(dict(self.row,native_light=None))['check'],'review')
        slow=dict(self.row,samples_per_minute=41,cpu_percent_of_one_core=7)
        self.assertEqual(mon.summary(slow)['alerts'],['low_cadence','broker_cpu_budget'])

    def test_rotation(self):
        with patch.object(mon,'load'),patch.object(mon.time,'sleep'),patch.object(
                mon,'endpoint',side_effect=[(None,1,{}),(None,2,{})]):
            with self.assertRaisesRegex(ValueError,'worker_rotated'):
                mon.main()
