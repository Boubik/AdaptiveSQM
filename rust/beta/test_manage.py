"""Run only from beta.sh selftest using the verified kit and temporary roots."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch


def idle():
    pass


if __name__ == '__main__':
    kit, second, previous, web_tree, third = map(Path, sys.argv[1:6])
    fifteenth = Path(sys.argv[18]) if len(sys.argv)>18 else None
    fourteenth = Path(sys.argv[17]) if len(sys.argv)>17 else None
    thirteenth = Path(sys.argv[16]) if len(sys.argv)>16 else None
    twelfth = Path(sys.argv[15]) if len(sys.argv)>15 else None
    eleventh = Path(sys.argv[14]) if len(sys.argv)>14 else None
    tenth = Path(sys.argv[13]) if len(sys.argv)>13 else None
    ninth = Path(sys.argv[12]) if len(sys.argv)>12 else None
    eighth = Path(sys.argv[11]) if len(sys.argv)>11 else None
    seventh = Path(sys.argv[10]) if len(sys.argv)>10 else None
    sixth = Path(sys.argv[9]) if len(sys.argv)>9 else None
    fifth = Path(sys.argv[8]) if len(sys.argv)>8 else None
    fourth = Path(sys.argv[7]) if len(sys.argv)>7 else None
    sys.path[:0] = [str(kit), str(Path(__file__).resolve().parent)]
    import manage
    import test_switch
    import switch as s
    import lab

    class Updates(unittest.TestCase):
        def setUp(self):
            self.fixture = test_switch.Tests('test_roundtrip')
            self.addCleanup(self.fixture.doCleanups)
            self.fixture.setUp()
            self.root = self.fixture.root
            self.manager = manage.Manager(s, second, previous, web_tree, self.root,third=third)
            if self._testMethodName != 'test_active_fast_policy':
                self.fixture.apply()

        def apply(self, proof=idle):
            self.manager.change('apply',idle,proof)

        def rollback(self):
            self.manager.change('rollback',idle,None)
            s.match(self.root,self.fixture.initial)
            self.assertEqual(self.manager.status()['installed'],s.RC40)

        def prepare_editors(self, web=True):
            if web:
                self.web()
            self.apply()
            (self.root/'root').mkdir(mode=0o700,exist_ok=True)
            (self.root/'conf').mkdir(exist_ok=True)
            (self.root/'conf/config.xml').write_bytes(b'<opnsense/>')
            self.edit('balanced',browser=True)
            return self.manager.inspect()[2]

        def switch(self,action,proof=idle):
            return self.manager.transition(action,idle,proof)

        def prepare_fourth(self,web=True):
            self.prepare_editors(web)
            self.switch('beta3')
            self.manager=manage.Manager(s,second,previous,web_tree,self.root,third=third,fourth=fourth)
            return self.manager.inspect()[2]

        def prepare_fifth(self,web=True):
            self.prepare_fourth(web)
            self.switch('beta4')
            self.manager=manage.Manager(s,second,previous,web_tree,self.root,
                                        third=third,fourth=fourth,fifth=fifth)
            return self.manager.inspect()[2]

        def prepare_fifteenth(self,web=True):
            self.prepare_fourteenth(web)
            self.switch('beta14')
            self.manager=manage.Manager(s,second,previous,web_tree,self.root,
                                        third=third,fourth=fourth,fifth=fifth,sixth=sixth,seventh=seventh,eighth=eighth,ninth=ninth,tenth=tenth,eleventh=eleventh,twelfth=twelfth,thirteenth=thirteenth,fourteenth=fourteenth,fifteenth=fifteenth)
            return self.manager.inspect()[2]

        def test_fifteenth_roundtrip(self):
            before=self.prepare_fifteenth()
            anchor=s.u.existing(self.root/s.BACKUP)
            preview=self.manager.preview(fifteenth=True)
            self.assertEqual(preview['action'],'beta15')
            self.assertEqual(preview['target'],manage.FIFTEENTH_REV)
            self.assertFalse(set(preview['changed_files']) & {s.u.RC,s.LIGHT,s.WORKER})
            manual=self.manager.backup(idle)
            self.assertTrue(manual['verified'])
            backup=self.switch('beta15')
            self.assertNotEqual(manual['backup'],backup['backup'])
            self.assertEqual(manage.backup_hash(Path(manual['backup'])),manual['sha256'])
            self.assertEqual(manage.backup_hash(Path(backup['backup'])),backup['sha256'])
            self.assertEqual(Path(backup['backup']).name,'beta14.tar.gz')
            self.assertFalse(s.u.plan(self.root,fifteenth,True))
            self.assertEqual(self.manager.status()['installed'],manage.FIFTEENTH_REV)
            self.assertEqual(self.manager.preview(fifteenth=True)['action'],'back14')
            # Exercise the actual dispatch after importing the frozen switch kit.
            # The monitor must use the current decoder to see Beta 15 commit counters.
            with patch.object(manage,'require_native'), patch.dict(sys.modules), patch.object(sys,'path',sys.path[:]):
                import monitor
                with patch.object(monitor,'editor_check') as check:
                    manage.live('check15',self.manager)
                    report,manager,revision=check.call_args.args
                    self.assertIs(manager,self.manager)
                    self.assertEqual(revision,manage.FIFTEENTH_REV)
                    self.assertIn('entry_native',report.sqm.COMMIT_FIELDS)
            self.assertEqual(self.switch('beta15',self.fail),{})
            with self.assertRaises(ValueError):
                self.switch('back13',self.fail)
            with self.assertRaises(ValueError):
                self.manager.change('rollback',idle,self.fail)
            self.assertEqual(Path(self.switch('back14')['backup']).name,'beta15.tar.gz')
            self.assertEqual(before,self.manager.inspect()[2])
            self.switch('beta15')
            with patch.object(self.manager,'editor',self.manager.fifteenth_editor):
                self.assertEqual(self.edit('performance',browser=True)['status'],'ok')
            saved=s.u.existing(self.root/s.u.RC)
            self.switch('back14')
            status=self.manager.status()
            self.assertEqual((status['profile'],status['settings_generation']),('performance',2))
            self.assertEqual(saved,s.u.existing(self.root/s.u.RC))
            self.assertEqual(anchor,s.u.existing(self.root/s.BACKUP))

        def test_fifteenth_headless(self):
            before=self.prepare_fifteenth(False)
            self.switch('beta15')
            self.assertEqual(self.manager.status()['web'],'absent')
            self.switch('back14')
            self.assertEqual(before,self.manager.inspect()[2])

        def test_fifteenth_cuts(self):
            before=self.prepare_fifteenth()
            save=s.u.save
            for action in ('beta15','back14'):
                for key in (s.MARKER,s.u.BUNDLE_MANIFEST,s.u.UI_MANIFEST,s.u.INSTALL_METADATA):
                    with self.subTest(action=action,key=key):
                        if action=='back14':
                            self.switch('beta15')
                        def cut(path,value):
                            save(path,value)
                            if path==self.root/key:
                                raise test_switch.PowerLoss()
                        with patch.object(s.u,'save',cut),self.assertRaises(test_switch.PowerLoss):
                            self.switch(action)
                        self.manager=manage.Manager(s,second,previous,web_tree,self.root,
                                                    third=third,fourth=fourth,fifth=fifth,sixth=sixth,seventh=seventh,eighth=eighth,ninth=ninth,tenth=tenth,eleventh=eleventh,twelfth=twelfth,thirteenth=thirteenth,fourteenth=fourteenth,fifteenth=fifteenth)
                        for wrong in ('beta15','back13','beta14','beta2'):
                            with self.assertRaises(ValueError):
                                self.switch(wrong,self.fail)
                        self.assertEqual(self.manager.preview(fifteenth=True)['recovery'],'back14')
                        self.switch('back14',self.fail)
                        self.assertEqual(before,self.manager.inspect()[2])
                        self.assertFalse((self.root/s.MARKER).exists())

        def test_fifteenth_command_requires_stable_stopped_observation(self):
            from contextlib import nullcontext
            before=self.prepare_fifteenth()
            manager=self.manager
            stable=dict(ok=True,fingerprint='before')
            changed=dict(ok=True,fingerprint='after')
            with patch.object(manage,'require_native'), \
                 patch.object(s.acceptance,'stopped_lease',side_effect=lambda:nullcontext(idle)) as lease, \
                 patch.object(s.launch_identity,'authorized_identity',side_effect=lambda:nullcontext((1,1,idle))), \
                 patch.object(s.u.sqm,'BINDING',object()), \
                 patch.object(s.acceptance,'stopped_observation') as observe:
                self.assertTrue(manage.live('plan15',manager)['read_only'])
                lease.assert_not_called()
                observe.side_effect=[stable,stable,changed,changed]
                with self.assertRaisesRegex(ValueError,'Shaper changed during backup'):
                    manage.live('beta15',manager)
                self.assertEqual(before,manager.inspect()[2])
                observe.side_effect=None
                observe.return_value=stable
                for action,revision in [('beta15',manage.FIFTEENTH_REV),('back14',manage.FOURTEENTH_REV)]:
                    result=manage.live(action,manager)
                    self.assertFalse(result['service_started'])
                    self.assertEqual(result['installed'],revision)
                    self.assertTrue(result['verified'])

        def test_fifteenth_guard_failures(self):
            before=self.prepare_fifteenth()
            for key in ('var/run/adaptive_sqm.pid',s.STATE+'/recovery.json'):
                path=self.root/key
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(b'1')
                with self.assertRaises(ValueError):
                    self.switch('beta15',self.fail)
                path.unlink()
            def mutate():
                if list((self.root/'root').glob('ASQM-Beta14-*/beta14.tar.gz')):
                    (self.root/'conf/config.xml').write_bytes(b'<opnsense><changed/></opnsense>')
            with self.assertRaisesRegex(ValueError,'Configuration changed'):
                self.switch('beta15',mutate)
            self.assertEqual(self.manager.inspect()[2],before)
            self.assertFalse((self.root/s.MARKER).exists())

        def test_fifteenth_failed_backup_and_identity(self):
            before=self.prepare_fifteenth()
            def tamper():
                for path in (self.root/'root').glob('ASQM-Beta14-*/beta14.tar.gz'):
                    path.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'Backup changed'):
                self.switch('beta15',tamper)
            self.assertEqual(self.manager.inspect()[2],before)
            verify=Mock(side_effect=[None,ValueError('identity changed')])
            with self.assertRaisesRegex(ValueError,'identity changed'):
                self.manager.transition('beta15',idle,idle,identity=verify)
            self.assertEqual(self.manager.inspect()[2],before)
            self.assertFalse((self.root/s.MARKER).exists())

        def prepare_fourteenth(self,web=True):
            self.prepare_thirteenth(web)
            self.switch('beta13')
            self.manager=manage.Manager(s,second,previous,web_tree,self.root,
                                        third=third,fourth=fourth,fifth=fifth,sixth=sixth,seventh=seventh,eighth=eighth,ninth=ninth,tenth=tenth,eleventh=eleventh,twelfth=twelfth,thirteenth=thirteenth,fourteenth=fourteenth)
            return self.manager.inspect()[2]

        def test_fourteenth_roundtrip(self):
            before=self.prepare_fourteenth()
            anchor=s.u.existing(self.root/s.BACKUP)
            preview=self.manager.preview(fourteenth=True)
            self.assertEqual(preview['action'],'beta14')
            self.assertEqual(preview['target'],manage.FOURTEENTH_REV)
            self.assertFalse(set(preview['changed_files']) & {s.u.RC,s.LIGHT,s.WORKER})
            manual=self.manager.backup(idle)
            self.assertTrue(manual['verified'])
            backup=self.switch('beta14')
            self.assertNotEqual(manual['backup'],backup['backup'])
            self.assertEqual(manage.backup_hash(Path(manual['backup'])),manual['sha256'])
            self.assertEqual(manage.backup_hash(Path(backup['backup'])),backup['sha256'])
            self.assertEqual(Path(backup['backup']).name,'beta13.tar.gz')
            self.assertFalse(s.u.plan(self.root,fourteenth,True))
            self.assertEqual(self.manager.status()['installed'],manage.FOURTEENTH_REV)
            self.assertEqual(self.manager.preview(fourteenth=True)['action'],'back13')
            # Exercise the actual dispatch after importing the frozen switch kit.
            # The monitor must use the current decoder to see Beta 14 commit counters.
            with patch.object(manage,'require_native'), patch.dict(sys.modules), patch.object(sys,'path',sys.path[:]):
                import monitor
                with patch.object(monitor,'editor_check') as check:
                    manage.live('check14',self.manager)
                    report,manager,revision=check.call_args.args
                    self.assertIs(manager,self.manager)
                    self.assertEqual(revision,manage.FOURTEENTH_REV)
                    self.assertIn('entry_native',report.sqm.COMMIT_FIELDS)
            self.assertEqual(self.switch('beta14',self.fail),{})
            with self.assertRaises(ValueError):
                self.switch('back12',self.fail)
            with self.assertRaises(ValueError):
                self.manager.change('rollback',idle,self.fail)
            self.assertEqual(Path(self.switch('back13')['backup']).name,'beta14.tar.gz')
            self.assertEqual(before,self.manager.inspect()[2])
            self.switch('beta14')
            with patch.object(self.manager,'editor',self.manager.fourteenth_editor):
                self.assertEqual(self.edit('performance',browser=True)['status'],'ok')
            saved=s.u.existing(self.root/s.u.RC)
            self.switch('back13')
            status=self.manager.status()
            self.assertEqual((status['profile'],status['settings_generation']),('performance',2))
            self.assertEqual(saved,s.u.existing(self.root/s.u.RC))
            self.assertEqual(anchor,s.u.existing(self.root/s.BACKUP))

        def test_fourteenth_headless(self):
            before=self.prepare_fourteenth(False)
            self.switch('beta14')
            self.assertEqual(self.manager.status()['web'],'absent')
            self.switch('back13')
            self.assertEqual(before,self.manager.inspect()[2])

        def test_fourteenth_cuts(self):
            before=self.prepare_fourteenth()
            save=s.u.save
            for action in ('beta14','back13'):
                for key in (s.MARKER,s.u.BUNDLE_MANIFEST,s.u.UI_MANIFEST,s.u.INSTALL_METADATA):
                    with self.subTest(action=action,key=key):
                        if action=='back13':
                            self.switch('beta14')
                        def cut(path,value):
                            save(path,value)
                            if path==self.root/key:
                                raise test_switch.PowerLoss()
                        with patch.object(s.u,'save',cut),self.assertRaises(test_switch.PowerLoss):
                            self.switch(action)
                        self.manager=manage.Manager(s,second,previous,web_tree,self.root,
                                                    third=third,fourth=fourth,fifth=fifth,sixth=sixth,seventh=seventh,eighth=eighth,ninth=ninth,tenth=tenth,eleventh=eleventh,twelfth=twelfth,thirteenth=thirteenth,fourteenth=fourteenth)
                        for wrong in ('beta14','back12','beta13','beta2'):
                            with self.assertRaises(ValueError):
                                self.switch(wrong,self.fail)
                        self.assertEqual(self.manager.preview(fourteenth=True)['recovery'],'back13')
                        self.switch('back13',self.fail)
                        self.assertEqual(before,self.manager.inspect()[2])
                        self.assertFalse((self.root/s.MARKER).exists())

        def test_fourteenth_command_requires_stable_stopped_observation(self):
            from contextlib import nullcontext
            before=self.prepare_fourteenth()
            manager=self.manager
            stable=dict(ok=True,fingerprint='before')
            changed=dict(ok=True,fingerprint='after')
            with patch.object(manage,'require_native'), \
                 patch.object(s.acceptance,'stopped_lease',side_effect=lambda:nullcontext(idle)) as lease, \
                 patch.object(s.launch_identity,'authorized_identity',side_effect=lambda:nullcontext((1,1,idle))), \
                 patch.object(s.u.sqm,'BINDING',object()), \
                 patch.object(s.acceptance,'stopped_observation') as observe:
                self.assertTrue(manage.live('plan14',manager)['read_only'])
                lease.assert_not_called()
                observe.side_effect=[stable,stable,changed,changed]
                with self.assertRaisesRegex(ValueError,'Shaper changed during backup'):
                    manage.live('beta14',manager)
                self.assertEqual(before,manager.inspect()[2])
                observe.side_effect=None
                observe.return_value=stable
                for action,revision in [('beta14',manage.FOURTEENTH_REV),('back13',manage.THIRTEENTH_REV)]:
                    result=manage.live(action,manager)
                    self.assertFalse(result['service_started'])
                    self.assertEqual(result['installed'],revision)
                    self.assertTrue(result['verified'])

        def test_fourteenth_guard_failures(self):
            before=self.prepare_fourteenth()
            for key in ('var/run/adaptive_sqm.pid',s.STATE+'/recovery.json'):
                path=self.root/key
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(b'1')
                with self.assertRaises(ValueError):
                    self.switch('beta14',self.fail)
                path.unlink()
            def mutate():
                if list((self.root/'root').glob('ASQM-Beta13-*/beta13.tar.gz')):
                    (self.root/'conf/config.xml').write_bytes(b'<opnsense><changed/></opnsense>')
            with self.assertRaisesRegex(ValueError,'Configuration changed'):
                self.switch('beta14',mutate)
            self.assertEqual(self.manager.inspect()[2],before)
            self.assertFalse((self.root/s.MARKER).exists())

        def test_fourteenth_failed_backup_and_identity(self):
            before=self.prepare_fourteenth()
            def tamper():
                for path in (self.root/'root').glob('ASQM-Beta13-*/beta13.tar.gz'):
                    path.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'Backup changed'):
                self.switch('beta14',tamper)
            self.assertEqual(self.manager.inspect()[2],before)
            verify=Mock(side_effect=[None,ValueError('identity changed')])
            with self.assertRaisesRegex(ValueError,'identity changed'):
                self.manager.transition('beta14',idle,idle,identity=verify)
            self.assertEqual(self.manager.inspect()[2],before)
            self.assertFalse((self.root/s.MARKER).exists())

        def prepare_thirteenth(self,web=True):
            self.prepare_twelfth(web)
            self.switch('beta12')
            self.manager=manage.Manager(s,second,previous,web_tree,self.root,
                                        third=third,fourth=fourth,fifth=fifth,sixth=sixth,seventh=seventh,eighth=eighth,ninth=ninth,tenth=tenth,eleventh=eleventh,twelfth=twelfth,thirteenth=thirteenth)
            return self.manager.inspect()[2]

        def test_thirteenth_roundtrip(self):
            before=self.prepare_thirteenth()
            anchor=s.u.existing(self.root/s.BACKUP)
            preview=self.manager.preview(thirteenth=True)
            self.assertEqual(preview['action'],'beta13')
            self.assertEqual(preview['target'],manage.THIRTEENTH_REV)
            self.assertFalse(set(preview['changed_files']) & {s.u.RC,s.LIGHT,s.WORKER})
            manual=self.manager.backup(idle)
            self.assertTrue(manual['verified'])
            backup=self.switch('beta13')
            self.assertNotEqual(manual['backup'],backup['backup'])
            self.assertEqual(manage.backup_hash(Path(manual['backup'])),manual['sha256'])
            self.assertEqual(manage.backup_hash(Path(backup['backup'])),backup['sha256'])
            self.assertEqual(Path(backup['backup']).name,'beta12.tar.gz')
            self.assertFalse(s.u.plan(self.root,thirteenth,True))
            self.assertEqual(self.manager.status()['installed'],manage.THIRTEENTH_REV)
            self.assertEqual(self.manager.preview(thirteenth=True)['action'],'back12')
            # Exercise the actual dispatch after importing the frozen switch kit.
            # The monitor must use the current decoder to see Beta 13 commit counters.
            with patch.object(manage,'require_native'), patch.dict(sys.modules), patch.object(sys,'path',sys.path[:]):
                import monitor
                with patch.object(monitor,'editor_check') as check:
                    manage.live('check13',self.manager)
                    report,manager,revision=check.call_args.args
                    self.assertIs(manager,self.manager)
                    self.assertEqual(revision,manage.THIRTEENTH_REV)
                    self.assertIn('entry_native',report.sqm.COMMIT_FIELDS)
            self.assertEqual(self.switch('beta13',self.fail),{})
            with self.assertRaises(ValueError):
                self.switch('back11',self.fail)
            with self.assertRaises(ValueError):
                self.manager.change('rollback',idle,self.fail)
            self.assertEqual(Path(self.switch('back12')['backup']).name,'beta13.tar.gz')
            self.assertEqual(before,self.manager.inspect()[2])
            self.switch('beta13')
            with patch.object(self.manager,'editor',self.manager.thirteenth_editor):
                self.assertEqual(self.edit('performance',browser=True)['status'],'ok')
            saved=s.u.existing(self.root/s.u.RC)
            self.switch('back12')
            status=self.manager.status()
            self.assertEqual((status['profile'],status['settings_generation']),('performance',2))
            self.assertEqual(saved,s.u.existing(self.root/s.u.RC))
            self.assertEqual(anchor,s.u.existing(self.root/s.BACKUP))

        def test_thirteenth_headless(self):
            before=self.prepare_thirteenth(False)
            self.switch('beta13')
            self.assertEqual(self.manager.status()['web'],'absent')
            self.switch('back12')
            self.assertEqual(before,self.manager.inspect()[2])

        def test_thirteenth_cuts(self):
            before=self.prepare_thirteenth()
            save=s.u.save
            for action in ('beta13','back12'):
                for key in (s.MARKER,s.u.BUNDLE_MANIFEST,s.u.UI_MANIFEST,s.u.INSTALL_METADATA):
                    with self.subTest(action=action,key=key):
                        if action=='back12':
                            self.switch('beta13')
                        def cut(path,value):
                            save(path,value)
                            if path==self.root/key:
                                raise test_switch.PowerLoss()
                        with patch.object(s.u,'save',cut),self.assertRaises(test_switch.PowerLoss):
                            self.switch(action)
                        self.manager=manage.Manager(s,second,previous,web_tree,self.root,
                                                    third=third,fourth=fourth,fifth=fifth,sixth=sixth,seventh=seventh,eighth=eighth,ninth=ninth,tenth=tenth,eleventh=eleventh,twelfth=twelfth,thirteenth=thirteenth)
                        for wrong in ('beta13','back11','beta12','beta2'):
                            with self.assertRaises(ValueError):
                                self.switch(wrong,self.fail)
                        self.assertEqual(self.manager.preview(thirteenth=True)['recovery'],'back12')
                        self.switch('back12',self.fail)
                        self.assertEqual(before,self.manager.inspect()[2])
                        self.assertFalse((self.root/s.MARKER).exists())

        def test_thirteenth_command_requires_stable_stopped_observation(self):
            from contextlib import nullcontext
            before=self.prepare_thirteenth()
            manager=self.manager
            stable=dict(ok=True,fingerprint='before')
            changed=dict(ok=True,fingerprint='after')
            with patch.object(manage,'require_native'), \
                 patch.object(s.acceptance,'stopped_lease',side_effect=lambda:nullcontext(idle)) as lease, \
                 patch.object(s.launch_identity,'authorized_identity',side_effect=lambda:nullcontext((1,1,idle))), \
                 patch.object(s.u.sqm,'BINDING',object()), \
                 patch.object(s.acceptance,'stopped_observation') as observe:
                self.assertTrue(manage.live('plan13',manager)['read_only'])
                lease.assert_not_called()
                observe.side_effect=[stable,stable,changed,changed]
                with self.assertRaisesRegex(ValueError,'Shaper changed during backup'):
                    manage.live('beta13',manager)
                self.assertEqual(before,manager.inspect()[2])
                observe.side_effect=None
                observe.return_value=stable
                for action,revision in [('beta13',manage.THIRTEENTH_REV),('back12',manage.TWELFTH_REV)]:
                    result=manage.live(action,manager)
                    self.assertFalse(result['service_started'])
                    self.assertEqual(result['installed'],revision)
                    self.assertTrue(result['verified'])

        def test_thirteenth_guard_failures(self):
            before=self.prepare_thirteenth()
            for key in ('var/run/adaptive_sqm.pid',s.STATE+'/recovery.json'):
                path=self.root/key
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(b'1')
                with self.assertRaises(ValueError):
                    self.switch('beta13',self.fail)
                path.unlink()
            def mutate():
                if list((self.root/'root').glob('ASQM-Beta12-*/beta12.tar.gz')):
                    (self.root/'conf/config.xml').write_bytes(b'<opnsense><changed/></opnsense>')
            with self.assertRaisesRegex(ValueError,'Configuration changed'):
                self.switch('beta13',mutate)
            self.assertEqual(self.manager.inspect()[2],before)
            self.assertFalse((self.root/s.MARKER).exists())

        def test_thirteenth_failed_backup_and_identity(self):
            before=self.prepare_thirteenth()
            def tamper():
                for path in (self.root/'root').glob('ASQM-Beta12-*/beta12.tar.gz'):
                    path.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'Backup changed'):
                self.switch('beta13',tamper)
            self.assertEqual(self.manager.inspect()[2],before)
            verify=Mock(side_effect=[None,ValueError('identity changed')])
            with self.assertRaisesRegex(ValueError,'identity changed'):
                self.manager.transition('beta13',idle,idle,identity=verify)
            self.assertEqual(self.manager.inspect()[2],before)
            self.assertFalse((self.root/s.MARKER).exists())

        def prepare_twelfth(self,web=True):
            self.prepare_eleventh(web)
            self.switch('beta11')
            self.manager=manage.Manager(s,second,previous,web_tree,self.root,
                                        third=third,fourth=fourth,fifth=fifth,sixth=sixth,seventh=seventh,eighth=eighth,ninth=ninth,tenth=tenth,eleventh=eleventh,twelfth=twelfth)
            return self.manager.inspect()[2]

        def test_twelfth_roundtrip(self):
            before=self.prepare_twelfth()
            anchor=s.u.existing(self.root/s.BACKUP)
            preview=self.manager.preview(twelfth=True)
            self.assertEqual(preview['action'],'beta12')
            self.assertEqual(preview['target'],manage.TWELFTH_REV)
            self.assertFalse(set(preview['changed_files']) & {s.u.RC,s.LIGHT,s.WORKER})
            manual=self.manager.backup(idle)
            self.assertTrue(manual['verified'])
            backup=self.switch('beta12')
            self.assertNotEqual(manual['backup'],backup['backup'])
            self.assertEqual(manage.backup_hash(Path(manual['backup'])),manual['sha256'])
            self.assertEqual(manage.backup_hash(Path(backup['backup'])),backup['sha256'])
            self.assertEqual(Path(backup['backup']).name,'beta11.tar.gz')
            self.assertFalse(s.u.plan(self.root,twelfth,True))
            self.assertEqual(self.manager.status()['installed'],manage.TWELFTH_REV)
            self.assertEqual(self.manager.preview(twelfth=True)['action'],'back11')
            # Exercise the actual dispatch after importing the frozen switch kit.
            # The monitor must use the current decoder to see Beta 12 commit counters.
            with patch.object(manage,'require_native'), patch.dict(sys.modules), patch.object(sys,'path',sys.path[:]):
                import monitor
                with patch.object(monitor,'editor_check') as check:
                    manage.live('check12',self.manager)
                    report,manager,revision=check.call_args.args
                    self.assertIs(manager,self.manager)
                    self.assertEqual(revision,manage.TWELFTH_REV)
                    self.assertIn('entry_native',report.sqm.COMMIT_FIELDS)
            self.assertEqual(self.switch('beta12',self.fail),{})
            with self.assertRaises(ValueError):
                self.switch('back10',self.fail)
            with self.assertRaises(ValueError):
                self.manager.change('rollback',idle,self.fail)
            self.assertEqual(Path(self.switch('back11')['backup']).name,'beta12.tar.gz')
            self.assertEqual(before,self.manager.inspect()[2])
            self.switch('beta12')
            with patch.object(self.manager,'editor',self.manager.twelfth_editor):
                self.assertEqual(self.edit('performance',browser=True)['status'],'ok')
            saved=s.u.existing(self.root/s.u.RC)
            self.switch('back11')
            status=self.manager.status()
            self.assertEqual((status['profile'],status['settings_generation']),('performance',2))
            self.assertEqual(saved,s.u.existing(self.root/s.u.RC))
            self.assertEqual(anchor,s.u.existing(self.root/s.BACKUP))

        def test_twelfth_headless(self):
            before=self.prepare_twelfth(False)
            self.switch('beta12')
            self.assertEqual(self.manager.status()['web'],'absent')
            self.switch('back11')
            self.assertEqual(before,self.manager.inspect()[2])

        def test_twelfth_cuts(self):
            before=self.prepare_twelfth()
            save=s.u.save
            for action in ('beta12','back11'):
                for key in (s.MARKER,s.u.BUNDLE_MANIFEST,s.u.UI_MANIFEST,s.u.INSTALL_METADATA):
                    with self.subTest(action=action,key=key):
                        if action=='back11':
                            self.switch('beta12')
                        def cut(path,value):
                            save(path,value)
                            if path==self.root/key:
                                raise test_switch.PowerLoss()
                        with patch.object(s.u,'save',cut),self.assertRaises(test_switch.PowerLoss):
                            self.switch(action)
                        self.manager=manage.Manager(s,second,previous,web_tree,self.root,
                                                    third=third,fourth=fourth,fifth=fifth,sixth=sixth,seventh=seventh,eighth=eighth,ninth=ninth,tenth=tenth,eleventh=eleventh,twelfth=twelfth)
                        for wrong in ('beta12','back10','beta11','beta2'):
                            with self.assertRaises(ValueError):
                                self.switch(wrong,self.fail)
                        self.assertEqual(self.manager.preview(twelfth=True)['recovery'],'back11')
                        self.switch('back11',self.fail)
                        self.assertEqual(before,self.manager.inspect()[2])
                        self.assertFalse((self.root/s.MARKER).exists())

        def test_twelfth_command_requires_stable_stopped_observation(self):
            from contextlib import nullcontext
            before=self.prepare_twelfth()
            manager=self.manager
            stable=dict(ok=True,fingerprint='before')
            changed=dict(ok=True,fingerprint='after')
            with patch.object(manage,'require_native'), \
                 patch.object(s.acceptance,'stopped_lease',side_effect=lambda:nullcontext(idle)) as lease, \
                 patch.object(s.launch_identity,'authorized_identity',side_effect=lambda:nullcontext((1,1,idle))), \
                 patch.object(s.u.sqm,'BINDING',object()), \
                 patch.object(s.acceptance,'stopped_observation') as observe:
                self.assertTrue(manage.live('plan12',manager)['read_only'])
                lease.assert_not_called()
                observe.side_effect=[stable,stable,changed,changed]
                with self.assertRaisesRegex(ValueError,'Shaper changed during backup'):
                    manage.live('beta12',manager)
                self.assertEqual(before,manager.inspect()[2])
                observe.side_effect=None
                observe.return_value=stable
                for action,revision in [('beta12',manage.TWELFTH_REV),('back11',manage.ELEVENTH_REV)]:
                    result=manage.live(action,manager)
                    self.assertFalse(result['service_started'])
                    self.assertEqual(result['installed'],revision)
                    self.assertTrue(result['verified'])

        def test_twelfth_guard_failures(self):
            before=self.prepare_twelfth()
            for key in ('var/run/adaptive_sqm.pid',s.STATE+'/recovery.json'):
                path=self.root/key
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(b'1')
                with self.assertRaises(ValueError):
                    self.switch('beta12',self.fail)
                path.unlink()
            def mutate():
                if list((self.root/'root').glob('ASQM-Beta11-*/beta11.tar.gz')):
                    (self.root/'conf/config.xml').write_bytes(b'<opnsense><changed/></opnsense>')
            with self.assertRaisesRegex(ValueError,'Configuration changed'):
                self.switch('beta12',mutate)
            self.assertEqual(self.manager.inspect()[2],before)
            self.assertFalse((self.root/s.MARKER).exists())

        def test_twelfth_failed_backup_and_identity(self):
            before=self.prepare_twelfth()
            def tamper():
                for path in (self.root/'root').glob('ASQM-Beta11-*/beta11.tar.gz'):
                    path.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'Backup changed'):
                self.switch('beta12',tamper)
            self.assertEqual(self.manager.inspect()[2],before)
            verify=Mock(side_effect=[None,ValueError('identity changed')])
            with self.assertRaisesRegex(ValueError,'identity changed'):
                self.manager.transition('beta12',idle,idle,identity=verify)
            self.assertEqual(self.manager.inspect()[2],before)
            self.assertFalse((self.root/s.MARKER).exists())

        def prepare_eleventh(self,web=True):
            self.prepare_tenth(web)
            self.switch('beta10')
            self.manager=manage.Manager(s,second,previous,web_tree,self.root,
                                        third=third,fourth=fourth,fifth=fifth,sixth=sixth,seventh=seventh,eighth=eighth,ninth=ninth,tenth=tenth,eleventh=eleventh)
            return self.manager.inspect()[2]

        def test_eleventh_roundtrip(self):
            before=self.prepare_eleventh()
            anchor=s.u.existing(self.root/s.BACKUP)
            preview=self.manager.preview(eleventh=True)
            self.assertEqual(preview['action'],'beta11')
            self.assertEqual(preview['target'],manage.ELEVENTH_REV)
            self.assertFalse(set(preview['changed_files']) & {s.u.RC,s.LIGHT,s.WORKER})
            manual=self.manager.backup(idle)
            self.assertTrue(manual['verified'])
            backup=self.switch('beta11')
            self.assertNotEqual(manual['backup'],backup['backup'])
            self.assertEqual(manage.backup_hash(Path(manual['backup'])),manual['sha256'])
            self.assertEqual(manage.backup_hash(Path(backup['backup'])),backup['sha256'])
            self.assertEqual(Path(backup['backup']).name,'beta10.tar.gz')
            self.assertFalse(s.u.plan(self.root,eleventh,True))
            self.assertEqual(self.manager.status()['installed'],manage.ELEVENTH_REV)
            self.assertEqual(self.manager.preview(eleventh=True)['action'],'back10')
            # Exercise the actual dispatch after importing the frozen switch kit.
            # The monitor must use the current decoder to see Beta 11 commit counters.
            with patch.object(manage,'require_native'), patch.dict(sys.modules), patch.object(sys,'path',sys.path[:]):
                import monitor
                with patch.object(monitor,'editor_check') as check:
                    manage.live('check11',self.manager)
                    report,manager,revision=check.call_args.args
                    self.assertIs(manager,self.manager)
                    self.assertEqual(revision,manage.ELEVENTH_REV)
                    self.assertIn('entry_native',report.sqm.COMMIT_FIELDS)
            self.assertEqual(self.switch('beta11',self.fail),{})
            with self.assertRaises(ValueError):
                self.switch('back9',self.fail)
            with self.assertRaises(ValueError):
                self.manager.change('rollback',idle,self.fail)
            self.assertEqual(Path(self.switch('back10')['backup']).name,'beta11.tar.gz')
            self.assertEqual(before,self.manager.inspect()[2])
            self.switch('beta11')
            with patch.object(self.manager,'editor',self.manager.eleventh_editor):
                self.assertEqual(self.edit('performance',browser=True)['status'],'ok')
            saved=s.u.existing(self.root/s.u.RC)
            self.switch('back10')
            status=self.manager.status()
            self.assertEqual((status['profile'],status['settings_generation']),('performance',2))
            self.assertEqual(saved,s.u.existing(self.root/s.u.RC))
            self.assertEqual(anchor,s.u.existing(self.root/s.BACKUP))

        def test_eleventh_headless(self):
            before=self.prepare_eleventh(False)
            self.switch('beta11')
            self.assertEqual(self.manager.status()['web'],'absent')
            self.switch('back10')
            self.assertEqual(before,self.manager.inspect()[2])

        def test_eleventh_cuts(self):
            before=self.prepare_eleventh()
            save=s.u.save
            for action in ('beta11','back10'):
                for key in (s.MARKER,s.u.BUNDLE_MANIFEST,s.u.UI_MANIFEST,s.u.INSTALL_METADATA):
                    with self.subTest(action=action,key=key):
                        if action=='back10':
                            self.switch('beta11')
                        def cut(path,value):
                            save(path,value)
                            if path==self.root/key:
                                raise test_switch.PowerLoss()
                        with patch.object(s.u,'save',cut),self.assertRaises(test_switch.PowerLoss):
                            self.switch(action)
                        self.manager=manage.Manager(s,second,previous,web_tree,self.root,
                                                    third=third,fourth=fourth,fifth=fifth,sixth=sixth,seventh=seventh,eighth=eighth,ninth=ninth,tenth=tenth,eleventh=eleventh)
                        for wrong in ('beta11','back9','beta10','beta2'):
                            with self.assertRaises(ValueError):
                                self.switch(wrong,self.fail)
                        self.assertEqual(self.manager.preview(eleventh=True)['recovery'],'back10')
                        self.switch('back10',self.fail)
                        self.assertEqual(before,self.manager.inspect()[2])
                        self.assertFalse((self.root/s.MARKER).exists())

        def test_eleventh_command_requires_stable_stopped_observation(self):
            from contextlib import nullcontext
            before=self.prepare_eleventh()
            manager=self.manager
            stable=dict(ok=True,fingerprint='before')
            changed=dict(ok=True,fingerprint='after')
            with patch.object(manage,'require_native'), \
                 patch.object(s.acceptance,'stopped_lease',side_effect=lambda:nullcontext(idle)) as lease, \
                 patch.object(s.launch_identity,'authorized_identity',side_effect=lambda:nullcontext((1,1,idle))), \
                 patch.object(s.u.sqm,'BINDING',object()), \
                 patch.object(s.acceptance,'stopped_observation') as observe:
                self.assertTrue(manage.live('plan11',manager)['read_only'])
                lease.assert_not_called()
                observe.side_effect=[stable,stable,changed,changed]
                with self.assertRaisesRegex(ValueError,'Shaper changed during backup'):
                    manage.live('beta11',manager)
                self.assertEqual(before,manager.inspect()[2])
                observe.side_effect=None
                observe.return_value=stable
                for action,revision in [('beta11',manage.ELEVENTH_REV),('back10',manage.TENTH_REV)]:
                    result=manage.live(action,manager)
                    self.assertFalse(result['service_started'])
                    self.assertEqual(result['installed'],revision)
                    self.assertTrue(result['verified'])

        def test_eleventh_guard_failures(self):
            before=self.prepare_eleventh()
            for key in ('var/run/adaptive_sqm.pid',s.STATE+'/recovery.json'):
                path=self.root/key
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(b'1')
                with self.assertRaises(ValueError):
                    self.switch('beta11',self.fail)
                path.unlink()
            def mutate():
                if list((self.root/'root').glob('ASQM-Beta10-*/beta10.tar.gz')):
                    (self.root/'conf/config.xml').write_bytes(b'<opnsense><changed/></opnsense>')
            with self.assertRaisesRegex(ValueError,'Configuration changed'):
                self.switch('beta11',mutate)
            self.assertEqual(self.manager.inspect()[2],before)
            self.assertFalse((self.root/s.MARKER).exists())

        def test_eleventh_failed_backup_and_identity(self):
            before=self.prepare_eleventh()
            def tamper():
                for path in (self.root/'root').glob('ASQM-Beta10-*/beta10.tar.gz'):
                    path.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'Backup changed'):
                self.switch('beta11',tamper)
            self.assertEqual(self.manager.inspect()[2],before)
            verify=Mock(side_effect=[None,ValueError('identity changed')])
            with self.assertRaisesRegex(ValueError,'identity changed'):
                self.manager.transition('beta11',idle,idle,identity=verify)
            self.assertEqual(self.manager.inspect()[2],before)
            self.assertFalse((self.root/s.MARKER).exists())

        def prepare_tenth(self,web=True):
            self.prepare_ninth(web)
            self.switch('beta9')
            self.manager=manage.Manager(s,second,previous,web_tree,self.root,
                                        third=third,fourth=fourth,fifth=fifth,sixth=sixth,seventh=seventh,eighth=eighth,ninth=ninth,tenth=tenth)
            return self.manager.inspect()[2]

        def test_tenth_roundtrip(self):
            before=self.prepare_tenth()
            anchor=s.u.existing(self.root/s.BACKUP)
            preview=self.manager.preview(tenth=True)
            self.assertEqual(preview['action'],'beta10')
            self.assertEqual(preview['target'],manage.TENTH_REV)
            self.assertFalse(set(preview['changed_files']) & {s.u.RC,s.LIGHT,s.WORKER})
            manual=self.manager.backup(idle)
            self.assertTrue(manual['verified'])
            backup=self.switch('beta10')
            self.assertNotEqual(manual['backup'],backup['backup'])
            self.assertEqual(manage.backup_hash(Path(manual['backup'])),manual['sha256'])
            self.assertEqual(manage.backup_hash(Path(backup['backup'])),backup['sha256'])
            self.assertEqual(Path(backup['backup']).name,'beta9.tar.gz')
            self.assertFalse(s.u.plan(self.root,tenth,True))
            self.assertEqual(self.manager.status()['installed'],manage.TENTH_REV)
            self.assertEqual(self.manager.preview(tenth=True)['action'],'back9')
            # Exercise the actual dispatch after importing the frozen switch kit.
            # The monitor must use the current decoder to see Beta 10 commit counters.
            with patch.object(manage,'require_native'), patch.dict(sys.modules), patch.object(sys,'path',sys.path[:]):
                import monitor
                with patch.object(monitor,'editor_check') as check:
                    manage.live('check10',self.manager)
                    report,manager,revision=check.call_args.args
                    self.assertIs(manager,self.manager)
                    self.assertEqual(revision,manage.TENTH_REV)
                    self.assertIn('entry_native',report.sqm.COMMIT_FIELDS)
            self.assertEqual(self.switch('beta10',self.fail),{})
            with self.assertRaises(ValueError):
                self.switch('back8',self.fail)
            with self.assertRaises(ValueError):
                self.manager.change('rollback',idle,self.fail)
            self.assertEqual(Path(self.switch('back9')['backup']).name,'beta10.tar.gz')
            self.assertEqual(before,self.manager.inspect()[2])
            self.switch('beta10')
            with patch.object(self.manager,'editor',self.manager.tenth_editor):
                self.assertEqual(self.edit('performance',browser=True)['status'],'ok')
            saved=s.u.existing(self.root/s.u.RC)
            self.switch('back9')
            status=self.manager.status()
            self.assertEqual((status['profile'],status['settings_generation']),('performance',2))
            self.assertEqual(saved,s.u.existing(self.root/s.u.RC))
            self.assertEqual(anchor,s.u.existing(self.root/s.BACKUP))

        def test_tenth_headless(self):
            before=self.prepare_tenth(False)
            self.switch('beta10')
            self.assertEqual(self.manager.status()['web'],'absent')
            self.switch('back9')
            self.assertEqual(before,self.manager.inspect()[2])

        def test_tenth_cuts(self):
            before=self.prepare_tenth()
            save=s.u.save
            for action in ('beta10','back9'):
                for key in (s.MARKER,s.u.BUNDLE_MANIFEST,s.u.UI_MANIFEST,s.u.INSTALL_METADATA):
                    with self.subTest(action=action,key=key):
                        if action=='back9':
                            self.switch('beta10')
                        def cut(path,value):
                            save(path,value)
                            if path==self.root/key:
                                raise test_switch.PowerLoss()
                        with patch.object(s.u,'save',cut),self.assertRaises(test_switch.PowerLoss):
                            self.switch(action)
                        self.manager=manage.Manager(s,second,previous,web_tree,self.root,
                                                    third=third,fourth=fourth,fifth=fifth,sixth=sixth,seventh=seventh,eighth=eighth,ninth=ninth,tenth=tenth)
                        for wrong in ('beta10','back8','beta9','beta2'):
                            with self.assertRaises(ValueError):
                                self.switch(wrong,self.fail)
                        self.assertEqual(self.manager.preview(tenth=True)['recovery'],'back9')
                        self.switch('back9',self.fail)
                        self.assertEqual(before,self.manager.inspect()[2])
                        self.assertFalse((self.root/s.MARKER).exists())

        def test_tenth_command_requires_stable_stopped_observation(self):
            from contextlib import nullcontext
            before=self.prepare_tenth()
            manager=self.manager
            stable=dict(ok=True,fingerprint='before')
            changed=dict(ok=True,fingerprint='after')
            with patch.object(manage,'require_native'), \
                 patch.object(s.acceptance,'stopped_lease',side_effect=lambda:nullcontext(idle)) as lease, \
                 patch.object(s.launch_identity,'authorized_identity',side_effect=lambda:nullcontext((1,1,idle))), \
                 patch.object(s.u.sqm,'BINDING',object()), \
                 patch.object(s.acceptance,'stopped_observation') as observe:
                self.assertTrue(manage.live('plan10',manager)['read_only'])
                lease.assert_not_called()
                observe.side_effect=[stable,stable,changed,changed]
                with self.assertRaisesRegex(ValueError,'Shaper changed during backup'):
                    manage.live('beta10',manager)
                self.assertEqual(before,manager.inspect()[2])
                observe.side_effect=None
                observe.return_value=stable
                for action,revision in [('beta10',manage.TENTH_REV),('back9',manage.NINTH_REV)]:
                    result=manage.live(action,manager)
                    self.assertFalse(result['service_started'])
                    self.assertEqual(result['installed'],revision)
                    self.assertTrue(result['verified'])

        def test_tenth_guard_failures(self):
            before=self.prepare_tenth()
            for key in ('var/run/adaptive_sqm.pid',s.STATE+'/recovery.json'):
                path=self.root/key
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(b'1')
                with self.assertRaises(ValueError):
                    self.switch('beta10',self.fail)
                path.unlink()
            def mutate():
                if list((self.root/'root').glob('ASQM-Beta9-*/beta9.tar.gz')):
                    (self.root/'conf/config.xml').write_bytes(b'<opnsense><changed/></opnsense>')
            with self.assertRaisesRegex(ValueError,'Configuration changed'):
                self.switch('beta10',mutate)
            self.assertEqual(self.manager.inspect()[2],before)
            self.assertFalse((self.root/s.MARKER).exists())

        def test_tenth_failed_backup_and_identity(self):
            before=self.prepare_tenth()
            def tamper():
                for path in (self.root/'root').glob('ASQM-Beta9-*/beta9.tar.gz'):
                    path.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'Backup changed'):
                self.switch('beta10',tamper)
            self.assertEqual(self.manager.inspect()[2],before)
            verify=Mock(side_effect=[None,ValueError('identity changed')])
            with self.assertRaisesRegex(ValueError,'identity changed'):
                self.manager.transition('beta10',idle,idle,identity=verify)
            self.assertEqual(self.manager.inspect()[2],before)
            self.assertFalse((self.root/s.MARKER).exists())

        def prepare_ninth(self,web=True):
            self.prepare_eighth(web)
            self.switch('beta8')
            self.manager=manage.Manager(s,second,previous,web_tree,self.root,
                                        third=third,fourth=fourth,fifth=fifth,sixth=sixth,seventh=seventh,eighth=eighth,ninth=ninth)
            return self.manager.inspect()[2]

        def test_ninth_roundtrip(self):
            before=self.prepare_ninth()
            anchor=s.u.existing(self.root/s.BACKUP)
            preview=self.manager.preview(ninth=True)
            self.assertEqual(preview['action'],'beta9')
            self.assertEqual(preview['target'],manage.NINTH_REV)
            self.assertFalse(set(preview['changed_files']) & {s.u.RC,s.LIGHT,s.WORKER})
            manual=self.manager.backup(idle)
            self.assertTrue(manual['verified'])
            backup=self.switch('beta9')
            self.assertNotEqual(manual['backup'],backup['backup'])
            self.assertEqual(manage.backup_hash(Path(manual['backup'])),manual['sha256'])
            self.assertEqual(manage.backup_hash(Path(backup['backup'])),backup['sha256'])
            self.assertEqual(Path(backup['backup']).name,'beta8.tar.gz')
            self.assertFalse(s.u.plan(self.root,ninth,True))
            self.assertEqual(self.manager.status()['installed'],manage.NINTH_REV)
            self.assertEqual(self.manager.preview(ninth=True)['action'],'back8')
            # Exercise the actual dispatch after importing the frozen switch kit.
            # The monitor must use the current decoder to see Beta 9 commit counters.
            with patch.object(manage,'require_native'), patch.dict(sys.modules), patch.object(sys,'path',sys.path[:]):
                import monitor
                with patch.object(monitor,'editor_check') as check:
                    manage.live('check9',self.manager)
                    report,manager,revision=check.call_args.args
                    self.assertIs(manager,self.manager)
                    self.assertEqual(revision,manage.NINTH_REV)
                    self.assertIn('entry_native',report.sqm.COMMIT_FIELDS)
            self.assertEqual(self.switch('beta9',self.fail),{})
            with self.assertRaises(ValueError):
                self.switch('back7',self.fail)
            with self.assertRaises(ValueError):
                self.manager.change('rollback',idle,self.fail)
            self.assertEqual(Path(self.switch('back8')['backup']).name,'beta9.tar.gz')
            self.assertEqual(before,self.manager.inspect()[2])
            self.switch('beta9')
            with patch.object(self.manager,'editor',self.manager.ninth_editor):
                self.assertEqual(self.edit('performance',browser=True)['status'],'ok')
            saved=s.u.existing(self.root/s.u.RC)
            self.switch('back8')
            status=self.manager.status()
            self.assertEqual((status['profile'],status['settings_generation']),('performance',2))
            self.assertEqual(saved,s.u.existing(self.root/s.u.RC))
            self.assertEqual(anchor,s.u.existing(self.root/s.BACKUP))

        def test_ninth_headless(self):
            before=self.prepare_ninth(False)
            self.switch('beta9')
            self.assertEqual(self.manager.status()['web'],'absent')
            self.switch('back8')
            self.assertEqual(before,self.manager.inspect()[2])

        def test_ninth_cuts(self):
            before=self.prepare_ninth()
            save=s.u.save
            for action in ('beta9','back8'):
                for key in (s.MARKER,s.u.BUNDLE_MANIFEST,s.u.UI_MANIFEST,s.u.INSTALL_METADATA):
                    with self.subTest(action=action,key=key):
                        if action=='back8':
                            self.switch('beta9')
                        def cut(path,value):
                            save(path,value)
                            if path==self.root/key:
                                raise test_switch.PowerLoss()
                        with patch.object(s.u,'save',cut),self.assertRaises(test_switch.PowerLoss):
                            self.switch(action)
                        self.manager=manage.Manager(s,second,previous,web_tree,self.root,
                                                    third=third,fourth=fourth,fifth=fifth,sixth=sixth,seventh=seventh,eighth=eighth,ninth=ninth)
                        for wrong in ('beta9','back7','beta8','beta2'):
                            with self.assertRaises(ValueError):
                                self.switch(wrong,self.fail)
                        self.assertEqual(self.manager.preview(ninth=True)['recovery'],'back8')
                        self.switch('back8',self.fail)
                        self.assertEqual(before,self.manager.inspect()[2])
                        self.assertFalse((self.root/s.MARKER).exists())

        def test_ninth_command_requires_stable_stopped_observation(self):
            from contextlib import nullcontext
            before=self.prepare_ninth()
            manager=self.manager
            stable=dict(ok=True,fingerprint='before')
            changed=dict(ok=True,fingerprint='after')
            with patch.object(manage,'require_native'), \
                 patch.object(s.acceptance,'stopped_lease',side_effect=lambda:nullcontext(idle)) as lease, \
                 patch.object(s.launch_identity,'authorized_identity',side_effect=lambda:nullcontext((1,1,idle))), \
                 patch.object(s.u.sqm,'BINDING',object()), \
                 patch.object(s.acceptance,'stopped_observation') as observe:
                self.assertTrue(manage.live('plan9',manager)['read_only'])
                lease.assert_not_called()
                observe.side_effect=[stable,stable,changed,changed]
                with self.assertRaisesRegex(ValueError,'Shaper changed during backup'):
                    manage.live('beta9',manager)
                self.assertEqual(before,manager.inspect()[2])
                observe.side_effect=None
                observe.return_value=stable
                for action,revision in [('beta9',manage.NINTH_REV),('back8',manage.EIGHTH_REV)]:
                    result=manage.live(action,manager)
                    self.assertFalse(result['service_started'])
                    self.assertEqual(result['installed'],revision)
                    self.assertTrue(result['verified'])

        def test_ninth_guard_failures(self):
            before=self.prepare_ninth()
            for key in ('var/run/adaptive_sqm.pid',s.STATE+'/recovery.json'):
                path=self.root/key
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(b'1')
                with self.assertRaises(ValueError):
                    self.switch('beta9',self.fail)
                path.unlink()
            def mutate():
                if list((self.root/'root').glob('ASQM-Beta8-*/beta8.tar.gz')):
                    (self.root/'conf/config.xml').write_bytes(b'<opnsense><changed/></opnsense>')
            with self.assertRaisesRegex(ValueError,'Configuration changed'):
                self.switch('beta9',mutate)
            self.assertEqual(self.manager.inspect()[2],before)
            self.assertFalse((self.root/s.MARKER).exists())

        def test_ninth_failed_backup_and_identity(self):
            before=self.prepare_ninth()
            def tamper():
                for path in (self.root/'root').glob('ASQM-Beta8-*/beta8.tar.gz'):
                    path.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'Backup changed'):
                self.switch('beta9',tamper)
            self.assertEqual(self.manager.inspect()[2],before)
            verify=Mock(side_effect=[None,ValueError('identity changed')])
            with self.assertRaisesRegex(ValueError,'identity changed'):
                self.manager.transition('beta9',idle,idle,identity=verify)
            self.assertEqual(self.manager.inspect()[2],before)
            self.assertFalse((self.root/s.MARKER).exists())

        def prepare_eighth(self,web=True):
            self.prepare_seventh(web)
            self.switch('beta7')
            self.manager=manage.Manager(s,second,previous,web_tree,self.root,
                                        third=third,fourth=fourth,fifth=fifth,sixth=sixth,seventh=seventh,eighth=eighth)
            return self.manager.inspect()[2]

        def test_eighth_roundtrip(self):
            before=self.prepare_eighth()
            anchor=s.u.existing(self.root/s.BACKUP)
            preview=self.manager.preview(eighth=True)
            self.assertEqual(preview['action'],'beta8')
            self.assertEqual(preview['target'],manage.EIGHTH_REV)
            self.assertFalse(set(preview['changed_files']) & {s.u.RC,s.LIGHT,s.WORKER})
            manual=self.manager.backup(idle)
            self.assertTrue(manual['verified'])
            backup=self.switch('beta8')
            self.assertNotEqual(manual['backup'],backup['backup'])
            self.assertEqual(manage.backup_hash(Path(manual['backup'])),manual['sha256'])
            self.assertEqual(manage.backup_hash(Path(backup['backup'])),backup['sha256'])
            self.assertEqual(Path(backup['backup']).name,'beta7.tar.gz')
            self.assertFalse(s.u.plan(self.root,eighth,True))
            self.assertEqual(self.manager.status()['installed'],manage.EIGHTH_REV)
            self.assertEqual(self.manager.preview(eighth=True)['action'],'back7')
            # Exercise the actual dispatch after importing the frozen switch kit.
            # The monitor must use the current decoder to see Beta 8 proof counters.
            with patch.object(manage,'require_native'), patch.dict(sys.modules), patch.object(sys,'path',sys.path[:]):
                import monitor
                with patch.object(monitor,'editor_check') as check:
                    manage.live('check8',self.manager)
                    report,manager,revision=check.call_args.args
                    self.assertIs(manager,self.manager)
                    self.assertEqual(revision,manage.EIGHTH_REV)
                    self.assertIn('proof_renewed',report.sqm.DETAIL_FIELDS)
            self.assertEqual(self.switch('beta8',self.fail),{})
            with self.assertRaises(ValueError):
                self.switch('back6',self.fail)
            with self.assertRaises(ValueError):
                self.manager.change('rollback',idle,self.fail)
            self.assertEqual(Path(self.switch('back7')['backup']).name,'beta8.tar.gz')
            self.assertEqual(before,self.manager.inspect()[2])
            self.switch('beta8')
            with patch.object(self.manager,'editor',self.manager.eighth_editor):
                self.assertEqual(self.edit('performance',browser=True)['status'],'ok')
            saved=s.u.existing(self.root/s.u.RC)
            self.switch('back7')
            status=self.manager.status()
            self.assertEqual((status['profile'],status['settings_generation']),('performance',2))
            self.assertEqual(saved,s.u.existing(self.root/s.u.RC))
            self.assertEqual(anchor,s.u.existing(self.root/s.BACKUP))

        def test_eighth_headless(self):
            before=self.prepare_eighth(False)
            self.switch('beta8')
            self.assertEqual(self.manager.status()['web'],'absent')
            self.switch('back7')
            self.assertEqual(before,self.manager.inspect()[2])

        def test_eighth_cuts(self):
            before=self.prepare_eighth()
            save=s.u.save
            for action in ('beta8','back7'):
                for key in (s.MARKER,s.u.BUNDLE_MANIFEST,s.u.UI_MANIFEST,s.u.INSTALL_METADATA):
                    with self.subTest(action=action,key=key):
                        if action=='back7':
                            self.switch('beta8')
                        def cut(path,value):
                            save(path,value)
                            if path==self.root/key:
                                raise test_switch.PowerLoss()
                        with patch.object(s.u,'save',cut),self.assertRaises(test_switch.PowerLoss):
                            self.switch(action)
                        self.manager=manage.Manager(s,second,previous,web_tree,self.root,
                                                    third=third,fourth=fourth,fifth=fifth,sixth=sixth,seventh=seventh,eighth=eighth)
                        for wrong in ('beta8','back6','beta7','beta2'):
                            with self.assertRaises(ValueError):
                                self.switch(wrong,self.fail)
                        self.assertEqual(self.manager.preview(eighth=True)['recovery'],'back7')
                        self.switch('back7',self.fail)
                        self.assertEqual(before,self.manager.inspect()[2])
                        self.assertFalse((self.root/s.MARKER).exists())

        def test_eighth_command_requires_stable_stopped_observation(self):
            from contextlib import nullcontext
            before=self.prepare_eighth()
            manager=self.manager
            stable=dict(ok=True,fingerprint='before')
            changed=dict(ok=True,fingerprint='after')
            with patch.object(manage,'require_native'), \
                 patch.object(s.acceptance,'stopped_lease',side_effect=lambda:nullcontext(idle)) as lease, \
                 patch.object(s.launch_identity,'authorized_identity',side_effect=lambda:nullcontext((1,1,idle))), \
                 patch.object(s.u.sqm,'BINDING',object()), \
                 patch.object(s.acceptance,'stopped_observation') as observe:
                self.assertTrue(manage.live('plan8',manager)['read_only'])
                lease.assert_not_called()
                observe.side_effect=[stable,stable,changed,changed]
                with self.assertRaisesRegex(ValueError,'Shaper changed during backup'):
                    manage.live('beta8',manager)
                self.assertEqual(before,manager.inspect()[2])
                observe.side_effect=None
                observe.return_value=stable
                for action,revision in [('beta8',manage.EIGHTH_REV),('back7',manage.SEVENTH_REV)]:
                    result=manage.live(action,manager)
                    self.assertFalse(result['service_started'])
                    self.assertEqual(result['installed'],revision)
                    self.assertTrue(result['verified'])

        def test_eighth_guard_failures(self):
            before=self.prepare_eighth()
            for key in ('var/run/adaptive_sqm.pid',s.STATE+'/recovery.json'):
                path=self.root/key
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(b'1')
                with self.assertRaises(ValueError):
                    self.switch('beta8',self.fail)
                path.unlink()
            def mutate():
                if list((self.root/'root').glob('ASQM-Beta7-*/beta7.tar.gz')):
                    (self.root/'conf/config.xml').write_bytes(b'<opnsense><changed/></opnsense>')
            with self.assertRaisesRegex(ValueError,'Configuration changed'):
                self.switch('beta8',mutate)
            self.assertEqual(self.manager.inspect()[2],before)
            self.assertFalse((self.root/s.MARKER).exists())

        def test_eighth_failed_backup_and_identity(self):
            before=self.prepare_eighth()
            def tamper():
                for path in (self.root/'root').glob('ASQM-Beta7-*/beta7.tar.gz'):
                    path.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'Backup changed'):
                self.switch('beta8',tamper)
            self.assertEqual(self.manager.inspect()[2],before)
            verify=Mock(side_effect=[None,ValueError('identity changed')])
            with self.assertRaisesRegex(ValueError,'identity changed'):
                self.manager.transition('beta8',idle,idle,identity=verify)
            self.assertEqual(self.manager.inspect()[2],before)
            self.assertFalse((self.root/s.MARKER).exists())

        def prepare_seventh(self,web=True):
            self.prepare_sixth(web)
            self.switch('beta6')
            self.manager=manage.Manager(s,second,previous,web_tree,self.root,
                                        third=third,fourth=fourth,fifth=fifth,sixth=sixth,seventh=seventh)
            return self.manager.inspect()[2]

        def test_seventh_roundtrip(self):
            before=self.prepare_seventh()
            anchor=s.u.existing(self.root/s.BACKUP)
            preview=self.manager.preview(seventh=True)
            self.assertEqual(preview['action'],'beta7')
            self.assertEqual(preview['target'],manage.SEVENTH_REV)
            self.assertFalse(set(preview['changed_files']) & {s.u.RC,s.LIGHT,s.WORKER})
            manual=self.manager.backup(idle)
            self.assertTrue(manual['verified'])
            backup=self.switch('beta7')
            self.assertNotEqual(manual['backup'],backup['backup'])
            self.assertEqual(manage.backup_hash(Path(manual['backup'])),manual['sha256'])
            self.assertEqual(manage.backup_hash(Path(backup['backup'])),backup['sha256'])
            self.assertEqual(Path(backup['backup']).name,'beta6.tar.gz')
            self.assertFalse(s.u.plan(self.root,seventh,True))
            self.assertEqual(self.manager.status()['installed'],manage.SEVENTH_REV)
            self.assertEqual(self.manager.preview(seventh=True)['action'],'back6')
            # Exercise the actual dispatch after importing the frozen switch kit.
            # The monitor must use the current decoder to see Beta 7 proof counters.
            with patch.object(manage,'require_native'), patch.dict(sys.modules), patch.object(sys,'path',sys.path[:]):
                import monitor
                with patch.object(monitor,'editor_check') as check:
                    manage.live('check7',self.manager)
                    report,manager,revision=check.call_args.args
                    self.assertIs(manager,self.manager)
                    self.assertEqual(revision,manage.SEVENTH_REV)
                    self.assertIn('proof_verified',report.sqm.OPERATION_FIELDS)
            self.assertEqual(self.switch('beta7',self.fail),{})
            with self.assertRaises(ValueError):
                self.switch('back5',self.fail)
            with self.assertRaises(ValueError):
                self.manager.change('rollback',idle,self.fail)
            self.assertEqual(Path(self.switch('back6')['backup']).name,'beta7.tar.gz')
            self.assertEqual(before,self.manager.inspect()[2])
            self.switch('beta7')
            with patch.object(self.manager,'editor',self.manager.seventh_editor):
                self.assertEqual(self.edit('performance',browser=True)['status'],'ok')
            saved=s.u.existing(self.root/s.u.RC)
            self.switch('back6')
            status=self.manager.status()
            self.assertEqual((status['profile'],status['settings_generation']),('performance',2))
            self.assertEqual(saved,s.u.existing(self.root/s.u.RC))
            self.assertEqual(anchor,s.u.existing(self.root/s.BACKUP))

        def test_seventh_headless(self):
            before=self.prepare_seventh(False)
            self.switch('beta7')
            self.assertEqual(self.manager.status()['web'],'absent')
            self.switch('back6')
            self.assertEqual(before,self.manager.inspect()[2])

        def test_seventh_cuts(self):
            before=self.prepare_seventh()
            save=s.u.save
            for action in ('beta7','back6'):
                for key in (s.MARKER,s.u.BUNDLE_MANIFEST,s.u.UI_MANIFEST,s.u.INSTALL_METADATA):
                    with self.subTest(action=action,key=key):
                        if action=='back6':
                            self.switch('beta7')
                        def cut(path,value):
                            save(path,value)
                            if path==self.root/key:
                                raise test_switch.PowerLoss()
                        with patch.object(s.u,'save',cut),self.assertRaises(test_switch.PowerLoss):
                            self.switch(action)
                        self.manager=manage.Manager(s,second,previous,web_tree,self.root,
                                                    third=third,fourth=fourth,fifth=fifth,sixth=sixth,seventh=seventh)
                        for wrong in ('beta7','back5','beta6','beta2'):
                            with self.assertRaises(ValueError):
                                self.switch(wrong,self.fail)
                        self.assertEqual(self.manager.preview(seventh=True)['recovery'],'back6')
                        self.switch('back6',self.fail)
                        self.assertEqual(before,self.manager.inspect()[2])
                        self.assertFalse((self.root/s.MARKER).exists())

        def test_seventh_command_requires_stable_stopped_observation(self):
            from contextlib import nullcontext
            before=self.prepare_seventh()
            manager=self.manager
            stable=dict(ok=True,fingerprint='before')
            changed=dict(ok=True,fingerprint='after')
            with patch.object(manage,'require_native'), \
                 patch.object(s.acceptance,'stopped_lease',side_effect=lambda:nullcontext(idle)) as lease, \
                 patch.object(s.launch_identity,'authorized_identity',side_effect=lambda:nullcontext((1,1,idle))), \
                 patch.object(s.u.sqm,'BINDING',object()), \
                 patch.object(s.acceptance,'stopped_observation') as observe:
                self.assertTrue(manage.live('plan7',manager)['read_only'])
                lease.assert_not_called()
                observe.side_effect=[stable,stable,changed,changed]
                with self.assertRaisesRegex(ValueError,'Shaper changed during backup'):
                    manage.live('beta7',manager)
                self.assertEqual(before,manager.inspect()[2])
                observe.side_effect=None
                observe.return_value=stable
                for action,revision in [('beta7',manage.SEVENTH_REV),('back6',manage.SIXTH_REV)]:
                    result=manage.live(action,manager)
                    self.assertFalse(result['service_started'])
                    self.assertEqual(result['installed'],revision)
                    self.assertTrue(result['verified'])

        def test_seventh_guard_failures(self):
            before=self.prepare_seventh()
            for key in ('var/run/adaptive_sqm.pid',s.STATE+'/recovery.json'):
                path=self.root/key
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(b'1')
                with self.assertRaises(ValueError):
                    self.switch('beta7',self.fail)
                path.unlink()
            def mutate():
                if list((self.root/'root').glob('ASQM-Beta6-*/beta6.tar.gz')):
                    (self.root/'conf/config.xml').write_bytes(b'<opnsense><changed/></opnsense>')
            with self.assertRaisesRegex(ValueError,'Configuration changed'):
                self.switch('beta7',mutate)
            self.assertEqual(self.manager.inspect()[2],before)
            self.assertFalse((self.root/s.MARKER).exists())

        def test_seventh_failed_backup_and_identity(self):
            before=self.prepare_seventh()
            def tamper():
                for path in (self.root/'root').glob('ASQM-Beta6-*/beta6.tar.gz'):
                    path.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'Backup changed'):
                self.switch('beta7',tamper)
            self.assertEqual(self.manager.inspect()[2],before)
            verify=Mock(side_effect=[None,ValueError('identity changed')])
            with self.assertRaisesRegex(ValueError,'identity changed'):
                self.manager.transition('beta7',idle,idle,identity=verify)
            self.assertEqual(self.manager.inspect()[2],before)
            self.assertFalse((self.root/s.MARKER).exists())

        def prepare_sixth(self,web=True):
            self.prepare_fifth(web)
            self.switch('beta5')
            self.manager=manage.Manager(s,second,previous,web_tree,self.root,
                                        third=third,fourth=fourth,fifth=fifth,sixth=sixth)
            return self.manager.inspect()[2]

        def test_sixth_roundtrip(self):
            before=self.prepare_sixth()
            anchor=s.u.existing(self.root/s.BACKUP)
            preview=self.manager.preview(sixth=True)
            self.assertEqual(preview['action'],'beta6')
            self.assertEqual(preview['target'],manage.SIXTH_REV)
            self.assertFalse(set(preview['changed_files']) & {s.u.RC,s.LIGHT,s.WORKER})
            manual=self.manager.backup(idle)
            self.assertTrue(manual['verified'])
            backup=self.switch('beta6')
            self.assertNotEqual(manual['backup'],backup['backup'])
            self.assertEqual(manage.backup_hash(Path(manual['backup'])),manual['sha256'])
            self.assertEqual(manage.backup_hash(Path(backup['backup'])),backup['sha256'])
            self.assertEqual(Path(backup['backup']).name,'beta5.tar.gz')
            self.assertFalse(s.u.plan(self.root,sixth,True))
            self.assertEqual(self.manager.status()['installed'],manage.SIXTH_REV)
            self.assertEqual(self.manager.preview(sixth=True)['action'],'back5')
            self.assertEqual(self.switch('beta6',self.fail),{})
            with self.assertRaises(ValueError):
                self.switch('back4',self.fail)
            with self.assertRaises(ValueError):
                self.manager.change('rollback',idle,self.fail)
            self.assertEqual(Path(self.switch('back5')['backup']).name,'beta6.tar.gz')
            self.assertEqual(before,self.manager.inspect()[2])
            self.switch('beta6')
            with patch.object(self.manager,'editor',self.manager.sixth_editor):
                self.assertEqual(self.edit('performance',browser=True)['status'],'ok')
            saved=s.u.existing(self.root/s.u.RC)
            self.switch('back5')
            status=self.manager.status()
            self.assertEqual((status['profile'],status['settings_generation']),('performance',2))
            self.assertEqual(saved,s.u.existing(self.root/s.u.RC))
            self.assertEqual(anchor,s.u.existing(self.root/s.BACKUP))

        def test_sixth_headless(self):
            before=self.prepare_sixth(False)
            self.switch('beta6')
            self.assertEqual(self.manager.status()['web'],'absent')
            self.switch('back5')
            self.assertEqual(before,self.manager.inspect()[2])

        def test_sixth_cuts(self):
            before=self.prepare_sixth()
            save=s.u.save
            for action in ('beta6','back5'):
                for key in (s.MARKER,s.u.BUNDLE_MANIFEST,s.u.UI_MANIFEST,s.u.INSTALL_METADATA):
                    with self.subTest(action=action,key=key):
                        if action=='back5':
                            self.switch('beta6')
                        def cut(path,value):
                            save(path,value)
                            if path==self.root/key:
                                raise test_switch.PowerLoss()
                        with patch.object(s.u,'save',cut),self.assertRaises(test_switch.PowerLoss):
                            self.switch(action)
                        self.manager=manage.Manager(s,second,previous,web_tree,self.root,
                                                    third=third,fourth=fourth,fifth=fifth,sixth=sixth)
                        for wrong in ('beta6','back4','beta5','beta2'):
                            with self.assertRaises(ValueError):
                                self.switch(wrong,self.fail)
                        self.assertEqual(self.manager.preview(sixth=True)['recovery'],'back5')
                        self.switch('back5',self.fail)
                        self.assertEqual(before,self.manager.inspect()[2])
                        self.assertFalse((self.root/s.MARKER).exists())

        def test_sixth_command_requires_stable_stopped_observation(self):
            from contextlib import nullcontext
            before=self.prepare_sixth()
            manager=self.manager
            stable=dict(ok=True,fingerprint='before')
            changed=dict(ok=True,fingerprint='after')
            with patch.object(manage,'require_native'), \
                 patch.object(s.acceptance,'stopped_lease',side_effect=lambda:nullcontext(idle)) as lease, \
                 patch.object(s.launch_identity,'authorized_identity',side_effect=lambda:nullcontext((1,1,idle))), \
                 patch.object(s.u.sqm,'BINDING',object()), \
                 patch.object(s.acceptance,'stopped_observation') as observe:
                self.assertTrue(manage.live('plan6',manager)['read_only'])
                lease.assert_not_called()
                observe.side_effect=[stable,stable,changed,changed]
                with self.assertRaisesRegex(ValueError,'Shaper changed during backup'):
                    manage.live('beta6',manager)
                self.assertEqual(before,manager.inspect()[2])
                observe.side_effect=None
                observe.return_value=stable
                for action,revision in [('beta6',manage.SIXTH_REV),('back5',manage.FIFTH_REV)]:
                    result=manage.live(action,manager)
                    self.assertFalse(result['service_started'])
                    self.assertEqual(result['installed'],revision)
                    self.assertTrue(result['verified'])

        def test_sixth_guard_failures(self):
            before=self.prepare_sixth()
            for key in ('var/run/adaptive_sqm.pid',s.STATE+'/recovery.json'):
                path=self.root/key
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(b'1')
                with self.assertRaises(ValueError):
                    self.switch('beta6',self.fail)
                path.unlink()
            def mutate():
                if list((self.root/'root').glob('ASQM-Beta5-*/beta5.tar.gz')):
                    (self.root/'conf/config.xml').write_bytes(b'<opnsense><changed/></opnsense>')
            with self.assertRaisesRegex(ValueError,'Configuration changed'):
                self.switch('beta6',mutate)
            self.assertEqual(self.manager.inspect()[2],before)
            self.assertFalse((self.root/s.MARKER).exists())

        def test_sixth_failed_backup_and_identity(self):
            before=self.prepare_sixth()
            def tamper():
                for path in (self.root/'root').glob('ASQM-Beta5-*/beta5.tar.gz'):
                    path.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'Backup changed'):
                self.switch('beta6',tamper)
            self.assertEqual(self.manager.inspect()[2],before)
            verify=Mock(side_effect=[None,ValueError('identity changed')])
            with self.assertRaisesRegex(ValueError,'identity changed'):
                self.manager.transition('beta6',idle,idle,identity=verify)
            self.assertEqual(self.manager.inspect()[2],before)
            self.assertFalse((self.root/s.MARKER).exists())

        def test_fifth_roundtrip(self):
            before=self.prepare_fifth()
            anchor=s.u.existing(self.root/s.BACKUP)
            preview=self.manager.preview(fifth=True)
            self.assertEqual(preview['action'],'beta5')
            self.assertEqual(preview['target'],manage.FIFTH_REV)
            self.assertFalse(set(preview['changed_files']) & {s.u.RC,s.LIGHT,s.WORKER})
            backup=self.switch('beta5')
            self.assertEqual(manage.backup_hash(Path(backup['backup'])),backup['sha256'])
            self.assertEqual(Path(backup['backup']).name,'beta4.tar.gz')
            self.assertFalse(s.u.plan(self.root,fifth,True))
            self.assertEqual(self.manager.status()['installed'],manage.FIFTH_REV)
            self.assertEqual(self.manager.preview(fifth=True)['action'],'back4')
            self.assertEqual(self.switch('beta5',self.fail),{})
            with self.assertRaises(ValueError):
                self.switch('back3',self.fail)
            with self.assertRaises(ValueError):
                self.manager.change('rollback',idle,self.fail)
            self.assertEqual(Path(self.switch('back4')['backup']).name,'beta5.tar.gz')
            self.assertEqual(before,self.manager.inspect()[2])
            self.switch('beta5')
            with patch.object(self.manager,'editor',self.manager.fifth_editor):
                self.assertEqual(self.edit('performance',browser=True)['status'],'ok')
            saved=s.u.existing(self.root/s.u.RC)
            self.switch('back4')
            status=self.manager.status()
            self.assertEqual((status['profile'],status['settings_generation']),('performance',2))
            self.assertEqual(saved,s.u.existing(self.root/s.u.RC))
            self.assertEqual(anchor,s.u.existing(self.root/s.BACKUP))

        def test_fifth_headless(self):
            before=self.prepare_fifth(False)
            self.switch('beta5')
            self.assertEqual(self.manager.status()['web'],'absent')
            self.switch('back4')
            self.assertEqual(before,self.manager.inspect()[2])

        def test_fifth_cuts(self):
            before=self.prepare_fifth()
            save=s.u.save
            for action in ('beta5','back4'):
                for key in (s.MARKER,s.u.BUNDLE_MANIFEST,s.u.UI_MANIFEST,s.u.INSTALL_METADATA):
                    with self.subTest(action=action,key=key):
                        if action=='back4':
                            self.switch('beta5')
                        def cut(path,value):
                            save(path,value)
                            if path==self.root/key:
                                raise test_switch.PowerLoss()
                        with patch.object(s.u,'save',cut),self.assertRaises(test_switch.PowerLoss):
                            self.switch(action)
                        self.manager=manage.Manager(s,second,previous,web_tree,self.root,
                                                    third=third,fourth=fourth,fifth=fifth)
                        for wrong in ('beta5','back3','beta2'):
                            with self.assertRaises(ValueError):
                                self.switch(wrong,self.fail)
                        self.assertEqual(self.manager.preview(fifth=True)['recovery'],'back4')
                        self.switch('back4',self.fail)
                        self.assertEqual(before,self.manager.inspect()[2])
                        self.assertFalse((self.root/s.MARKER).exists())

        def test_fourth_roundtrip(self):
            before=self.prepare_fourth()
            anchor=s.u.existing(self.root/s.BACKUP)
            preview=self.manager.preview(fourth=True)
            self.assertEqual(preview['action'],'beta4')
            self.assertEqual(preview['target'],manage.FOURTH_REV)
            self.assertFalse(set(preview['changed_files']) & {s.u.RC,s.LIGHT,s.WORKER})
            calls=[]
            backup=self.switch('beta4',lambda:calls.append(1))
            self.assertEqual(len(calls),2)
            self.assertEqual(manage.backup_hash(Path(backup['backup'])),backup['sha256'])
            self.assertEqual(Path(backup['backup']).name,'beta3.tar.gz')
            self.assertFalse(s.u.plan(self.root,fourth,True))
            self.assertEqual(self.manager.status()['installed'],manage.FOURTH_REV)
            self.assertEqual(self.manager.preview(fourth=True)['action'],'back3')
            self.assertEqual(self.switch('beta4',self.fail),{})
            with self.assertRaises(ValueError):
                self.switch('beta2',self.fail)
            with self.assertRaises(ValueError):
                self.manager.change('rollback',idle,self.fail)
            self.assertEqual(Path(self.switch('back3')['backup']).name,'beta4.tar.gz')
            self.assertEqual(before,self.manager.inspect()[2])
            self.switch('beta4')
            with patch.object(self.manager,'editor',self.manager.fourth_editor):
                self.assertEqual(self.edit('performance',browser=True)['status'],'ok')
            saved=s.u.existing(self.root/s.u.RC)
            self.switch('back3')
            status=self.manager.status()
            self.assertEqual((status['profile'],status['settings_generation']),('performance',2))
            self.assertEqual(saved,s.u.existing(self.root/s.u.RC))
            self.assertEqual(anchor,s.u.existing(self.root/s.BACKUP))

        def test_fourth_headless(self):
            before=self.prepare_fourth(False)
            self.switch('beta4')
            self.assertEqual(self.manager.status()['web'],'absent')
            self.switch('back3')
            self.assertEqual(before,self.manager.inspect()[2])

        def test_fourth_cuts(self):
            before=self.prepare_fourth()
            save=s.u.save
            for action,key in [('beta4',s.MARKER),('beta4',s.u.BUNDLE_MANIFEST),
                               ('beta4',s.u.UI_MANIFEST),('beta4',s.u.INSTALL_METADATA),
                               ('back3',s.u.UI_MANIFEST),('back3',s.u.INSTALL_METADATA)]:
                with self.subTest(action=action,key=key):
                    if action=='back3':
                        self.switch('beta4')
                    def cut(path,value):
                        save(path,value)
                        if path==self.root/key:
                            raise test_switch.PowerLoss()
                    with patch.object(s.u,'save',cut),self.assertRaises(test_switch.PowerLoss):
                        self.switch(action)
                    self.manager=manage.Manager(s,second,previous,web_tree,self.root,third=third,fourth=fourth)
                    with self.assertRaises(ValueError):
                        self.switch('beta4',self.fail)
                    with self.assertRaises(ValueError):
                        self.switch('beta2',self.fail)
                    self.assertEqual(self.manager.preview(fourth=True)['recovery'],'back3')
                    self.switch('back3',self.fail)
                    self.assertEqual(before,self.manager.inspect()[2])
                    self.assertFalse((self.root/s.MARKER).exists())

        def test_third_roundtrip_and_edit(self):
            before=self.prepare_editors()
            anchor=s.u.existing(self.root/s.BACKUP)
            calls=[]
            result=self.switch('beta3',lambda:calls.append(1))
            self.assertEqual(len(calls),2)
            self.assertEqual(Path(result['backup']).name,'beta2.tar.gz')
            self.assertTrue(result['verified'])
            self.assertEqual(self.manager.status()['installed'],manage.THIRD_REV)
            self.assertFalse(s.u.plan(self.root,third,True))
            self.assertEqual(self.switch('beta3',self.fail),{})
            for action in ('apply','rollback'):
                with self.assertRaisesRegex(ValueError,'Return to Beta 2'):
                    self.manager.change(action,idle,self.fail)
            self.assertEqual(Path(self.switch('beta2')['backup']).name,'beta3.tar.gz')
            self.assertEqual(before,self.manager.inspect()[2])
            self.switch('beta3')
            with patch.object(self.manager,'editor',self.manager.third_editor):
                self.assertEqual(self.edit('performance',browser=True)['status'],'ok')
            saved=s.u.existing(self.root/s.u.RC)
            self.switch('beta2')
            status=self.manager.status()
            self.assertEqual((status['profile'],status['settings_generation']),('performance',2))
            self.assertEqual(saved,s.u.existing(self.root/s.u.RC))
            self.assertEqual(anchor,s.u.existing(self.root/s.BACKUP))
            self.rollback()

        def test_fourth_command_requires_stable_stopped_observation(self):
            from contextlib import nullcontext
            before=self.prepare_fourth()
            manager=self.manager
            stable=dict(ok=True,fingerprint='before')
            changed=dict(ok=True,fingerprint='after')
            with patch.object(manage,'require_native'), \
                 patch.object(s.acceptance,'stopped_lease',side_effect=lambda:nullcontext(idle)) as lease, \
                 patch.object(s.launch_identity,'authorized_identity',side_effect=lambda:nullcontext((1,1,idle))), \
                 patch.object(s.u.sqm,'BINDING',object()), \
                 patch.object(s.acceptance,'stopped_observation') as observe:
                self.assertTrue(manage.live('plan4',manager)['read_only'])
                lease.assert_not_called()
                observe.side_effect=[stable,stable,changed,changed]
                with self.assertRaisesRegex(ValueError,'Shaper changed during backup'):
                    manage.live('beta4',manager)
                self.assertEqual(before,manager.inspect()[2])
                observe.side_effect=None
                observe.return_value=stable
                for action,revision in [('beta4',manage.FOURTH_REV),('back3',manage.THIRD_REV)]:
                    result=manage.live(action,manager)
                    self.assertFalse(result['service_started'])
                    self.assertEqual(result['installed'],revision)
                    self.assertTrue(result['verified'])

        def test_fourth_guard_failures(self):
            before=self.prepare_fourth()
            for key in ('var/run/adaptive_sqm.pid',s.STATE+'/recovery.json'):
                path=self.root/key
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(b'1')
                with self.assertRaises(ValueError):
                    self.switch('beta4',self.fail)
                path.unlink()
            def mutate():
                if list((self.root/'root').glob('ASQM-Beta3-*/beta3.tar.gz')):
                    (self.root/'conf/config.xml').write_bytes(b'<opnsense><changed/></opnsense>')
            with self.assertRaisesRegex(ValueError,'Configuration changed'):
                self.switch('beta4',mutate)
            self.assertEqual(self.manager.inspect()[2],before)
            self.assertFalse((self.root/s.MARKER).exists())

        def test_fourth_failed_backup_and_identity(self):
            before=self.prepare_fourth()
            def tamper():
                for path in (self.root/'root').glob('ASQM-Beta3-*/beta3.tar.gz'):
                    path.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'Backup changed'):
                self.switch('beta4',tamper)
            self.assertEqual(self.manager.inspect()[2],before)
            verify=Mock(side_effect=[None,ValueError('identity changed')])
            with self.assertRaisesRegex(ValueError,'identity changed'):
                self.manager.transition('beta4',idle,idle,identity=verify)
            self.assertEqual(self.manager.inspect()[2],before)
            self.assertFalse((self.root/s.MARKER).exists())

        def test_fifth_command_requires_stable_stopped_observation(self):
            from contextlib import nullcontext
            before=self.prepare_fifth()
            manager=self.manager
            stable=dict(ok=True,fingerprint='before')
            changed=dict(ok=True,fingerprint='after')
            with patch.object(manage,'require_native'), \
                 patch.object(s.acceptance,'stopped_lease',side_effect=lambda:nullcontext(idle)) as lease, \
                 patch.object(s.launch_identity,'authorized_identity',side_effect=lambda:nullcontext((1,1,idle))), \
                 patch.object(s.u.sqm,'BINDING',object()), \
                 patch.object(s.acceptance,'stopped_observation') as observe:
                self.assertTrue(manage.live('plan5',manager)['read_only'])
                lease.assert_not_called()
                observe.side_effect=[stable,stable,changed,changed]
                with self.assertRaisesRegex(ValueError,'Shaper changed during backup'):
                    manage.live('beta5',manager)
                self.assertEqual(before,manager.inspect()[2])
                observe.side_effect=None
                observe.return_value=stable
                for action,revision in [('beta5',manage.FIFTH_REV),('back4',manage.FOURTH_REV)]:
                    result=manage.live(action,manager)
                    self.assertFalse(result['service_started'])
                    self.assertEqual(result['installed'],revision)
                    self.assertTrue(result['verified'])

        def test_fifth_guard_failures(self):
            before=self.prepare_fifth()
            for key in ('var/run/adaptive_sqm.pid',s.STATE+'/recovery.json'):
                path=self.root/key
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(b'1')
                with self.assertRaises(ValueError):
                    self.switch('beta5',self.fail)
                path.unlink()
            def mutate():
                if list((self.root/'root').glob('ASQM-Beta4-*/beta4.tar.gz')):
                    (self.root/'conf/config.xml').write_bytes(b'<opnsense><changed/></opnsense>')
            with self.assertRaisesRegex(ValueError,'Configuration changed'):
                self.switch('beta5',mutate)
            self.assertEqual(self.manager.inspect()[2],before)
            self.assertFalse((self.root/s.MARKER).exists())

        def test_fifth_failed_backup_and_identity(self):
            before=self.prepare_fifth()
            def tamper():
                for path in (self.root/'root').glob('ASQM-Beta4-*/beta4.tar.gz'):
                    path.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'Backup changed'):
                self.switch('beta5',tamper)
            self.assertEqual(self.manager.inspect()[2],before)
            verify=Mock(side_effect=[None,ValueError('identity changed')])
            with self.assertRaisesRegex(ValueError,'identity changed'):
                self.manager.transition('beta5',idle,idle,identity=verify)
            self.assertEqual(self.manager.inspect()[2],before)
            self.assertFalse((self.root/s.MARKER).exists())

        def test_third_command_requires_stable_stopped_observation(self):
            from contextlib import nullcontext
            before=self.prepare_editors()
            manager=self.manager
            stable=dict(ok=True,fingerprint='before')
            changed=dict(ok=True,fingerprint='after')
            with patch.object(manage,'require_native'), \
                 patch.object(s.acceptance,'stopped_lease',side_effect=lambda:nullcontext(idle)) as lease, \
                 patch.object(s.launch_identity,'authorized_identity',side_effect=lambda:nullcontext((1,1,idle))), \
                 patch.object(s.u.sqm,'BINDING',object()), \
                 patch.object(s.acceptance,'stopped_observation') as observe:
                self.assertTrue(manage.live('plan3',manager)['read_only'])
                lease.assert_not_called()
                observe.side_effect=[stable,stable,changed,changed]
                with self.assertRaisesRegex(ValueError,'Shaper changed during backup'):
                    manage.live('beta3',manager)
                self.assertEqual(before,manager.inspect()[2])
                observe.side_effect=None
                observe.return_value=stable
                for action,revision in [('beta3',manage.THIRD_REV),('beta2',manage.REV)]:
                    result=manage.live(action,manager)
                    self.assertFalse(result['service_started'])
                    self.assertEqual(result['installed'],revision)
                    self.assertTrue(result['verified'])

        def test_third_identity_lost_before_completion(self):
            before=self.prepare_editors()
            verify=Mock(side_effect=[None,ValueError('identity changed')])
            with self.assertRaisesRegex(ValueError,'identity changed'):
                self.manager.transition('beta3',idle,idle,identity=verify)
            self.assertEqual(self.manager.inspect()[2],before)
            self.assertFalse((self.root/s.MARKER).exists())

        def test_every_editor_write_boundary(self):
            # Replay the states left by a crash immediately after each durable
            # replace, including receipt creation and the metadata commit.
            original=self.prepare_editors()
            manager=self.manager
            target=manager.third_plan(original)
            receipt=manage.transition_marker(s,original,target)
            for source,dest in ((original,target),(target,original)):
                changes=sorted((k for k in source if source[k]!=dest[k]),
                               key=lambda k:k==s.u.INSTALL_METADATA)
                self.assertEqual(len(changes),10)
                for cut in range(len(changes)+1):
                    with self.subTest(cut=cut,forward=source==original):
                        s.u.save(self.root/s.MARKER,receipt)
                        for i,key in enumerate(changes):
                            s.u.save(self.root/key,(dest if i<cut else source)[key])
                        self.switch('beta2',self.fail)
                        s.match(self.root,original)
                        self.assertFalse((self.root/s.MARKER).exists())

        def test_third_plan_no_writes(self):
            before=self.prepare_editors()
            with patch.object(s.u,'save',side_effect=AssertionError), patch.object(s.u,'remove',side_effect=AssertionError):
                plan=self.manager.preview()
            self.assertTrue(plan['read_only'])
            self.assertEqual((plan['target'],plan['action']),(manage.THIRD_REV,'beta3'))
            self.assertEqual(list((self.root/'root').iterdir()),[])
            self.switch('beta3')
            after=self.manager.inspect()[2]
            self.assertEqual(plan['changed_files'],sorted(k for k in before if before[k]!=after[k]))
            self.assertEqual(self.manager.preview()['action'],'beta2')
            self.assertEqual(self.manager.preview()['changed_files'],plan['changed_files'])
            self.assertEqual(self.manager.status()['settings_generation'],1)

        def test_third_backup_drift_before_commit(self):
            before=self.prepare_editors()
            def proof():
                for path in (self.root/'root').glob('ASQM-Beta2-*/beta2.tar.gz'):
                    path.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'Backup changed before switch'):
                self.switch('beta3',proof)
            self.assertFalse((self.root/s.MARKER).exists())
            self.assertEqual(before,self.manager.inspect()[2])

        def test_third_downgrade_io_failure(self):
            self.prepare_editors()
            self.switch('beta3')
            before=self.manager.inspect()[2]
            save=s.u.save
            def fail(path,value):
                save(path,value)
                if path==self.root/s.u.INSTALL_METADATA and value!=before[s.u.INSTALL_METADATA]:
                    raise OSError('fixture')
            with patch.object(s.u,'save',fail),self.assertRaisesRegex(OSError,'fixture'):
                self.switch('beta2')
            self.assertEqual(before,self.manager.inspect()[2])
            self.assertEqual(self.manager.status()['installed'],manage.THIRD_REV)

        def test_third_headless(self):
            before=self.prepare_editors(False)
            self.switch('beta3')
            self.assertEqual(self.manager.status()['web'],'absent')
            self.switch('beta2')
            self.assertEqual(before,self.manager.inspect()[2])

        def test_third_cut_and_recover(self):
            before=self.prepare_editors()
            save=s.u.save
            for action,key in [('beta3',s.MARKER),('beta3',s.u.BUNDLE_MANIFEST),
                               ('beta3',s.u.UI_MANIFEST),('beta3',s.u.INSTALL_METADATA),
                               ('beta2',s.u.UI_MANIFEST)]:
                with self.subTest(action=action,key=key):
                    if action=='beta2':
                        self.switch('beta3')
                    def cut(path,value):
                        save(path,value)
                        if path==self.root/key:
                            raise test_switch.PowerLoss()
                    with patch.object(s.u,'save',cut),self.assertRaises(test_switch.PowerLoss):
                        self.switch(action)
                    self.manager=manage.Manager(s,second,previous,web_tree,self.root,third=third)
                    with self.assertRaisesRegex(ValueError,'Interrupted switch'):
                        self.switch('beta3',self.fail)
                    self.assertEqual(self.manager.preview()['recovery'],'beta2')
                    self.switch('beta2',self.fail)
                    self.assertEqual(before,self.manager.inspect()[2])
                    self.assertFalse((self.root/s.MARKER).exists())

        def test_third_abrupt_disconnect(self):
            self.disconnect(False)

        def test_fourth_abrupt_disconnect(self):
            self.disconnect(True)

        def test_fifth_abrupt_disconnect(self):
            self.disconnect(True,latest=True)

        def test_sixth_abrupt_disconnect(self):
            self.disconnect(True,latest=True,six=True)

        def test_seventh_abrupt_disconnect(self):
            self.disconnect(True,latest=True,six=True,seven=True)

        def test_eighth_abrupt_disconnect(self):
            self.disconnect(True,latest=True,six=True,seven=True,eight=True)

        def test_ninth_abrupt_disconnect(self):
            self.disconnect(True,latest=True,six=True,seven=True,eight=True,nine=True)

        def test_tenth_abrupt_disconnect(self):
            self.disconnect(True,latest=True,six=True,seven=True,eight=True,nine=True,ten=True)

        def test_eleventh_abrupt_disconnect(self):
            self.disconnect(True,latest=True,six=True,seven=True,eight=True,nine=True,ten=True,eleven=True)

        def test_twelfth_abrupt_disconnect(self):
            self.disconnect(True,latest=True,six=True,seven=True,eight=True,nine=True,ten=True,eleven=True,twelve=True)

        def test_thirteenth_abrupt_disconnect(self):
            self.disconnect(True,latest=True,six=True,seven=True,eight=True,nine=True,ten=True,eleven=True,twelve=True,thirteen=True)

        def test_fourteenth_abrupt_disconnect(self):
            self.disconnect(True,latest=True,six=True,seven=True,eight=True,nine=True,ten=True,eleven=True,twelve=True,thirteen=True,fourteen=True)

        def test_fifteenth_abrupt_disconnect(self):
            self.disconnect(True,latest=True,six=True,seven=True,eight=True,nine=True,ten=True,eleven=True,twelve=True,thirteen=True,fourteen=True,fifteen=True)

        def disconnect(self,new,latest=False,six=False,seven=False,eight=False,nine=False,ten=False,eleven=False,twelve=False,thirteen=False,fourteen=False,fifteen=False):
            # Real process exit after a durable rename. No Python unwinding,
            # service calls or interaction with the caller's SSH terminal.
            import os
            import signal
            before=self.prepare_fifteenth() if fifteen else self.prepare_fourteenth() if fourteen else self.prepare_thirteenth() if thirteen else self.prepare_twelfth() if twelve else self.prepare_eleventh() if eleven else self.prepare_tenth() if ten else self.prepare_ninth() if nine else self.prepare_eighth() if eight else self.prepare_seventh() if seven else self.prepare_sixth() if six else self.prepare_fifth() if latest else self.prepare_fourth() if new else self.prepare_editors()
            forward,back=('beta15','back14') if fifteen else ('beta14','back13') if fourteen else ('beta13','back12') if thirteen else ('beta12','back11') if twelve else ('beta11','back10') if eleven else ('beta10','back9') if ten else ('beta9','back8') if nine else ('beta8','back7') if eight else ('beta7','back6') if seven else ('beta6','back5') if six else ('beta5','back4') if latest else ('beta4','back3') if new else ('beta3','beta2')
            pid=os.fork()
            if pid==0:
                try:
                    save=s.u.save
                    def hangup(path,value):
                        save(path,value)
                        if path==self.root/s.u.BUNDLE_MANIFEST:
                            signal.signal(signal.SIGHUP,signal.SIG_DFL)
                            os.kill(os.getpid(),signal.SIGHUP)
                    with patch.object(s.u,'save',hangup):
                        self.switch(forward)
                finally:
                    os._exit(1)
            _,status=os.waitpid(pid,0)
            self.assertTrue(os.WIFSIGNALED(status))
            self.assertEqual(os.WTERMSIG(status),signal.SIGHUP)
            self.manager=manage.Manager(s,second,previous,web_tree,self.root,third=third,fourth=fourth if new else None,fifth=fifth if latest else None,sixth=sixth if six else None,seventh=seventh if seven else None,eighth=eighth if eight else None,ninth=ninth if nine else None,tenth=tenth if ten else None,eleventh=eleventh if eleven else None,twelfth=twelfth if twelve else None,thirteenth=thirteenth if thirteen else None,fourteenth=fourteenth if fourteen else None,fifteenth=fifteenth if fifteen else None)
            self.assertEqual(self.manager.preview(fourth=new and not latest,fifth=latest and not six,sixth=six and not seven,seventh=seven and not eight,eighth=eight and not nine,ninth=nine and not ten,tenth=ten and not eleven,eleventh=eleven and not twelve,twelfth=twelve and not thirteen,thirteenth=thirteen and not fourteen,fourteenth=fourteen and not fifteen,fifteenth=fifteen)['recovery'],back)
            self.switch(back,self.fail)
            self.assertEqual(before,self.manager.inspect()[2])
            self.assertFalse((self.root/s.MARKER).exists())

        def test_third_tamper_after_cut(self):
            self.tamper_after_cut(False)

        def test_fourth_tamper_after_cut(self):
            self.tamper_after_cut(True)

        def test_fifth_tamper_after_cut(self):
            self.tamper_after_cut(True,latest=True)

        def test_sixth_tamper_after_cut(self):
            self.tamper_after_cut(True,latest=True,six=True)

        def test_seventh_tamper_after_cut(self):
            self.tamper_after_cut(True,latest=True,six=True,seven=True)

        def test_eighth_tamper_after_cut(self):
            self.tamper_after_cut(True,latest=True,six=True,seven=True,eight=True)

        def test_ninth_tamper_after_cut(self):
            self.tamper_after_cut(True,latest=True,six=True,seven=True,eight=True,nine=True)

        def test_tenth_tamper_after_cut(self):
            self.tamper_after_cut(True,latest=True,six=True,seven=True,eight=True,nine=True,ten=True)

        def test_eleventh_tamper_after_cut(self):
            self.tamper_after_cut(True,latest=True,six=True,seven=True,eight=True,nine=True,ten=True,eleven=True)

        def test_twelfth_tamper_after_cut(self):
            self.tamper_after_cut(True,latest=True,six=True,seven=True,eight=True,nine=True,ten=True,eleven=True,twelve=True)

        def test_thirteenth_tamper_after_cut(self):
            self.tamper_after_cut(True,latest=True,six=True,seven=True,eight=True,nine=True,ten=True,eleven=True,twelve=True,thirteen=True)

        def test_fourteenth_tamper_after_cut(self):
            self.tamper_after_cut(True,latest=True,six=True,seven=True,eight=True,nine=True,ten=True,eleven=True,twelve=True,thirteen=True,fourteen=True)

        def test_fifteenth_tamper_after_cut(self):
            self.tamper_after_cut(True,latest=True,six=True,seven=True,eight=True,nine=True,ten=True,eleven=True,twelve=True,thirteen=True,fourteen=True,fifteen=True)

        def tamper_after_cut(self,new,latest=False,six=False,seven=False,eight=False,nine=False,ten=False,eleven=False,twelve=False,thirteen=False,fourteen=False,fifteen=False):
            if fifteen:
                self.prepare_fifteenth()
            elif fourteen:
                self.prepare_fourteenth()
            elif thirteen:
                self.prepare_thirteenth()
            elif twelve:
                self.prepare_twelfth()
            elif eleven:
                self.prepare_eleventh()
            elif ten:
                self.prepare_tenth()
            elif nine:
                self.prepare_ninth()
            elif eight:
                self.prepare_eighth()
            elif seven:
                self.prepare_seventh()
            elif six:
                self.prepare_sixth()
            elif latest:
                self.prepare_fifth()
            elif new:
                self.prepare_fourth()
            else:
                self.prepare_editors()
            forward,back=('beta15','back14') if fifteen else ('beta14','back13') if fourteen else ('beta13','back12') if thirteen else ('beta12','back11') if twelve else ('beta11','back10') if eleven else ('beta10','back9') if ten else ('beta9','back8') if nine else ('beta8','back7') if eight else ('beta7','back6') if seven else ('beta6','back5') if six else ('beta5','back4') if latest else ('beta4','back3') if new else ('beta3','beta2')
            save=s.u.save
            def cut(path,value):
                save(path,value)
                if path==self.root/s.u.UI_MANIFEST:
                    raise test_switch.PowerLoss()
            with patch.object(s.u,'save',cut),self.assertRaises(test_switch.PowerLoss):
                self.switch(forward)
            for name in (s.MARKER,s.u.RC,s.WORKER,s.PINS[0],s.BACKUP):
                path=self.root/name
                old=s.u.existing(path)
                save(path,(b'foreign',old[1]))
                with self.assertRaises(ValueError):
                    self.switch(back,self.fail)
                self.assertEqual(path.read_bytes(),b'foreign')
                self.assertTrue((self.root/s.MARKER).exists())
                save(path,old)
            self.switch(back,self.fail)

        def test_third_refusals(self):
            before=self.prepare_editors()
            for name in ('var/run/adaptive_sqm.pid',s.STATE+'/recovery.json',s.STATE+'/broker-pending.json'):
                path=self.root/name
                s.u.save(path,(b'pending',0o600))
                with self.assertRaises(ValueError):
                    self.switch('beta3',self.fail)
                s.u.remove(path)
            with patch.object(manage,'verify_restore',side_effect=ValueError('bad backup')),self.assertRaisesRegex(ValueError,'bad backup'):
                self.switch('beta3')
            with self.assertRaisesRegex(ValueError,'new evidence'):
                self.switch('beta3',Mock(side_effect=[None,ValueError('new evidence')]))
            self.assertEqual(before,self.manager.inspect()[2])
            data,meta,_=self.context()
            meta['editor']['accepted'].append('a'*64)
            s.u.save(self.root/s.u.INSTALL_METADATA,(self.manager.editor.editor_bytes(meta),0o600))
            with self.assertRaisesRegex(ValueError,'settled'):
                self.switch('beta3',self.fail)

        def test_third_regular_error_restores_previous_cards(self):
            self.install_previous_ui(cards=True)
            (self.root/'root').mkdir(mode=0o700,exist_ok=True)
            (self.root/'conf').mkdir(exist_ok=True)
            (self.root/'conf/config.xml').write_bytes(b'<opnsense/>')
            before=self.manager.inspect()[2]
            save=s.u.save
            def fail(path,value):
                save(path,value)
                if path==self.root/s.u.UI_MANIFEST and value!=before[s.u.UI_MANIFEST]:
                    raise OSError('fixture')
            with patch.object(s.u,'save',fail),self.assertRaisesRegex(OSError,'fixture'):
                self.switch('beta3')
            self.assertEqual(before,self.manager.inspect()[2])
            self.switch('beta3')
            self.switch('beta2')
            self.assertEqual(self.manager.status()['overview'],'cards-v2')

        def test_update_and_return(self):
            self.assertEqual(lab.verify_hashes(second)['revision'],manage.REV)
            self.assertEqual(self.manager.status()['installed'],s.REV)
            self.apply()
            self.assertEqual(self.manager.status()['installed'],manage.REV)
            self.assertFalse(s.u.plan(self.root,second))
            self.apply(self.fail)
            self.rollback()
            self.rollback()

        def web(self):
            for key, value in self.manager.original_ui.items():
                s.u.save(self.root/key,value)

        def test_web_roundtrip_and_previous_upgrade(self):
            self.web()
            self.assertEqual(self.manager.status()['web'],'RC40')
            _,_,now,_,_,prior,_,_ = self.manager.inspect()
            for k,v in prior.items():
                if now[k]!=v:
                    s.u.save(self.root/k,v)
            self.assertEqual(self.manager.status()['installed'],manage.PREVIOUS_REV)
            self.apply()
            self.assertEqual(self.manager.status()['web'],'OPNsense')
            s.match(self.root,self.manager.web)
            self.assertFalse(s.u.plan(self.root,second))
            self.assertEqual({k for k,v in self.manager.web.items() if self.manager.editor_views[k]!=v},
                             {s.u.UI_MANIFEST,*(s.u.UI_BASE+'/'+rel for rel in manage.PLUGIN)})
            self.rollback()
            s.match(self.root,self.manager.original_ui)

        def test_plugin_upgrade_preserves_edits(self):
            self.web()
            self.apply()
            self.assertEqual(self.edit('throughput')['status'],'ok')
            for k,v in self.manager.editor_views.items():
                s.u.save(self.root/k,v)
            self.assertEqual(self.manager.status()['web'],'Editor')
            before=self.context()
            self.apply()
            self.assertEqual(self.manager.status()['web'],'OPNsense')
            self.assertEqual(self.context(),before)
            self.rollback()

        def install_previous_ui(self, cards=False):
            self.web()
            self.apply()
            self.assertEqual(self.edit('throughput')['status'],'ok')
            # Exercise the actual deployed template when testing a Git checkout.
            # Offline kits without Git use a synthetic pinned predecessor.
            version='359c246f35f7eff561806b9dc7c634b8ad8a6172' if cards else '2e1976ee93da7ff015ce2bbe0d1e5c586018eb74'
            key='CARDS_INDEX' if cards else 'TABLE_INDEX'
            data=b'previous overview'
            if (manage.ROOT/'.git').exists():
                data=manage.subprocess.check_output(['git','show',
                      version+':contrib/opnsense/'+manage.VIEWS+'index.volt'],
                      cwd=manage.ROOT)
                self.assertEqual(s.sha(data),getattr(manage,key))
            pin=patch.object(manage,key,s.sha(data))
            pin.start()
            self.addCleanup(pin.stop)
            self.manager=manage.Manager(s,second,previous,web_tree,self.root,third=third)
            index=s.u.UI_BASE+'/'+manage.VIEWS+'index.volt'
            s.u.save(self.root/index,(data,0o644))
            s.u.save(self.root/s.u.UI_MANIFEST,self.manager.previous_manifests[s.sha(data)])
            self.assertEqual(self.manager.status()['web'],'OPNsense' if cards else 'OPNsense tables')
            return index

        def test_cards_upgrade_keeps_profile_and_generation(self):
            index=self.install_previous_ui(cards=True)
            self.edit('balanced',browser=True)
            self.edit('performance',browser=True)
            self.assertEqual(self.manager.status()['overview'],'cards')
            before=self.manager.inspect()[2]
            self.apply()
            after=self.manager.inspect()[2]
            self.assertEqual({k for k in before if before[k]!=after[k]},{index,s.u.UI_MANIFEST})
            status=self.manager.status()
            self.assertEqual((status['overview'],status['profile'],status['settings_generation']),
                             ('cards-v2','performance',3))
            self.apply(self.fail)
            self.rollback()

        def test_cards_reject_table_manifest(self):
            self.install_previous_ui(cards=True)
            s.u.save(self.root/s.u.UI_MANIFEST,self.manager.previous_manifests[manage.TABLE_INDEX])
            with self.assertRaises(ValueError):
                self.apply(self.fail)

        def test_table_to_cards(self):
            index=self.install_previous_ui()
            before=self.manager.inspect()[2]
            self.apply()
            after=self.manager.inspect()[2]
            self.assertEqual({k for k in before if before[k]!=after[k]},{index,s.u.UI_MANIFEST})
            self.assertEqual(self.manager.status()['overview'],'cards-v2')
            self.assertEqual(self.manager.status()['profile'],'throughput')
            s.u.save(self.root/s.u.UI_MANIFEST,self.manager.previous_manifests[manage.TABLE_INDEX])
            with self.assertRaises(ValueError):
                self.manager.status()

        def test_table_cut_after_index(self):
            index=self.install_previous_ui()
            save=s.u.save
            def cut(path,value):
                save(path,value)
                if path==self.root/index:
                    raise test_switch.PowerLoss()
            with patch.object(s.u,'save',cut), self.assertRaises(test_switch.PowerLoss):
                self.apply()
            self.rollback()
            s.match(self.root,self.manager.original_ui)

        def test_stopped_backup(self):
            self.web()
            (self.root/'root').mkdir(mode=0o700,exist_ok=True)
            (self.root/'conf').mkdir(exist_ok=True)
            (self.root/'conf/config.xml').write_bytes(b'<opnsense/>')
            result=self.manager.backup(idle)
            path=Path(result['backup'])
            self.assertEqual(path.parent.stat().st_mode & 0o777,0o700)
            self.assertEqual(path.stat().st_mode & 0o777,0o600)
            self.assertEqual(s.sha(path.read_bytes()),result['sha256'])
            with manage.tarfile.open(path) as archive:
                for k in (*s.PINS,s.BACKUP,s.WORKER,s.u.RC,s.u.UI_MANIFEST,'conf/config.xml'):
                    self.assertEqual(archive.extractfile(k).read(),(self.root/k).read_bytes())
            with patch.object(s.u.sqm,'config_bytes',side_effect=[b'a',b'b']):
                with self.assertRaisesRegex(ValueError,'Changed during backup'):
                    self.manager.backup(idle)
            self.assertEqual(list(path.parent.parent.glob('*/beta1.tar.gz')),[path])
            self.apply()
            self.edit('balanced',browser=True)
            before=self.manager.inspect()[2]
            second_backup=Path(self.manager.backup(idle)['backup'])
            self.assertEqual(second_backup.name,'beta2.tar.gz')
            with manage.tarfile.open(second_backup) as archive:
                for key,value in before.items():
                    if value is not None:
                        self.assertEqual(archive.extractfile(key).read(),value[0])
            self.assertEqual(before,self.manager.inspect()[2])
            with self.assertRaisesRegex(ValueError,'Invalid backup member'):
                manage.verify_restore(second_backup,{'../escape':(b'',0o600)})
            with self.assertRaisesRegex(ValueError,'Extra backup member'):
                manage.verify_restore(second_backup,{})
            self.rollback()

        def test_web_interrupted_after_view(self):
            self.web()
            save=s.u.save
            def cut(path,value):
                save(path,value)
                if path.name=='index.volt':
                    raise test_switch.PowerLoss()
            with patch.object(s.u,'save',cut), self.assertRaises(test_switch.PowerLoss):
                self.apply()
            with self.assertRaises(ValueError):
                self.manager.status()
            self.rollback()
            s.match(self.root,self.manager.original_ui)

        def test_web_refuse_foreign_files(self):
            self.web()
            key=next(k for k in self.manager.web if k.endswith('/index.volt'))
            for name in (s.u.UI_MANIFEST,key,s.u.UI_ACTIVATION):
                path=self.root/name
                s.u.save(path,(b'foreign',0o600))
                with self.assertRaises(ValueError):
                    self.apply(self.fail)
                self.assertEqual(path.read_bytes(),b'foreign')
                path.unlink()
                if name in self.manager.original_ui:
                    s.u.save(path,self.manager.original_ui[name])
            (self.root/key).unlink()
            (self.root/key).symlink_to(self.root/s.u.RC)
            with self.assertRaises((ValueError,OSError)):
                self.apply(self.fail)

        def test_web_error_reverts_both(self):
            self.web()
            save=s.u.save
            def interrupt(path,value):
                save(path,value)
                if path==self.root/s.u.UI_MANIFEST and value==self.manager.web[s.u.UI_MANIFEST]:
                    raise OSError()
            with patch.object(s.u,'save',interrupt), self.assertRaises(OSError):
                self.apply()
            self.assertEqual(self.manager.status()['installed'],s.REV)
            s.match(self.root,self.manager.original_ui)

        def context(self):
            return self.manager.editor.editor_context(self.root/s.STATE,self.root/s.u.RC,
                                                      self.root/s.u.INSTALL_METADATA)

        def edit(self, profile, *, active=False, revision=None, fail_start=False, browser=False):
            m=self.manager.editor
            data,_,token=self.context()
            values=dict(m.settings(data),profile=profile,interface='pppoe0',
                        min_up='5.125',max_down='300',probe_targets='9.9.9.9,8.8.8.8,1.1.1.1')
            if browser:
                # values() in settings.volt inserts the fixed fields first.
                keys=('enable','active','snapshot_interval','profile','interface',
                      'probe_targets','min_down','max_down','min_up','max_up')
                values={k:values[k] for k in keys}
            payload=dict(operation='beta_apply' if active else 'beta_save',
                         settings=values,revision=revision or token)
            # Replace only native observation and service controls. Use real locks
            # and the packaged editor against the disposable filesystem.
            with patch.object(m,'running',side_effect=[active,False,False]), \
                 patch.object(m,'editor_scope',return_value=((185900,37100),'pppoe0')), \
                 patch.object(m.sqm,'WRITER_LOCK',self.root/'var/run/trial.lock'), \
                 patch.object(m,'stop') as stop,patch.object(m,'start',side_effect=RuntimeError() if fail_start else None) as start:
                try:
                    result=m.beta_edit(payload,self.root/s.STATE,self.root/s.u.RC,self.root/s.u.INSTALL_METADATA)
                except ValueError:
                    stop.assert_not_called()
                    start.assert_not_called()
                    raise
                self.assertEqual(stop.call_count,int(active))
                self.assertEqual(start.call_count,int(active and (fail_start or result['status']=='ok')))
                return result

        def test_multiple_saves_stale_page_and_rollback(self):
            self.web()
            # Simulate the former read-only Beta 2 Web before updating.
            _,_,now,_,_,_,web,_=self.manager.inspect()
            for k,v in web.items():
                if now[k]!=v:
                    s.u.save(self.root/k,v)
            self.assertEqual(self.manager.status()['installed'],manage.WEB_REV)
            self.apply()
            original=s.u.existing(self.root/s.BACKUP)
            token=self.context()[2]
            self.assertEqual(self.edit('throughput')['status'],'ok')
            with self.assertRaisesRegex(ValueError,'changed'):
                self.edit('balanced',revision=token,active=True)
            self.assertEqual(self.edit('performance',active=True)['status'],'ok')
            self.assertEqual(self.edit('balanced',active=True,fail_start=True)['status'],'failed')
            self.assertEqual(self.manager.editor.settings(self.context()[0])['profile'],'balanced')
            status=self.manager.status()
            self.assertFalse(status['settings_pending'])
            self.assertEqual(status['settings_generation'],3)
            self.assertEqual(status['profile'],'balanced')
            self.assertEqual(original,s.u.existing(self.root/s.BACKUP))
            self.rollback()
            s.match(self.root,self.manager.original_ui)

        def test_editor_pending_before_and_after_rc(self):
            self.apply()
            m=self.manager.editor
            original=self.context()[0]
            replace=m.os.replace
            def cut(path,dest):
                if dest==self.root/s.u.RC:
                    raise test_switch.PowerLoss()
                replace(path,dest)
            with patch.object(m.os,'replace',cut),self.assertRaises(test_switch.PowerLoss):
                self.edit('low-latency')
            self.assertTrue(self.manager.status()['settings_pending'])
            self.assertEqual(self.context()[0],original)
            def cut_after(path,dest):
                replace(path,dest)
                if dest==self.root/s.u.RC:
                    raise test_switch.PowerLoss()
            with patch.object(m.os,'replace',cut_after),self.assertRaises(test_switch.PowerLoss):
                self.edit('performance')
            self.assertEqual(m.settings(self.context()[0])['profile'],'performance')
            self.assertTrue(self.manager.status()['settings_pending'])
            self.rollback()

        def test_editor_restore_interrupted_after_rc(self):
            self.apply()
            self.edit('throughput')
            save=s.u.save
            def cut(path,value):
                save(path,value)
                if path==self.root/s.u.RC:
                    raise test_switch.PowerLoss()
            with patch.object(s.u,'save',cut),self.assertRaises(test_switch.PowerLoss):
                self.rollback()
            self.rollback()

        def test_configd_get_save_and_replay(self):
            import base64
            import io
            import json
            from types import SimpleNamespace
            self.web()
            self.apply()
            m=self.manager.editor
            rc=self.root/s.u.RC
            metadata=self.root/s.u.INSTALL_METADATA
            def invoke(*args):
                out=io.StringIO()
                with patch.object(m.sys,'argv',['management.py',*args]),patch.object(m.sys,'stdout',out):
                    m.main()
                return json.loads(out.getvalue())
            # The test process remains unprivileged. Redirect all installed paths
            # before simulating a configd call with the original base64 transport.
            with patch.object(m,'os',SimpleNamespace(geteuid=lambda:0,path=m.os.path,
                                                     **{k:getattr(m.os,k) for k in ('open','close','fdopen','fstat',
                                                        'fsync','replace','fchmod','O_RDONLY','O_NOFOLLOW','O_NONBLOCK')})), \
                 patch.object(m,'STATE',self.root/s.STATE),patch.object(m,'RC',rc), \
                 patch.object(m,'BETA_METADATA',metadata),patch.object(m,'running',return_value=False), \
                 patch.object(m.sqm,'WRITER_LOCK',self.root/'var/run/trial.lock'), \
                 patch.object(m,'editor_scope',return_value=((185900,37100),'fixture')), \
                 patch.object(m,'read_rc',side_effect=lambda path=rc:s.u.existing(path)[0]), \
                 patch.object(m,'recovery_offer',return_value=None), \
                 patch.object(m.beta_edit,'__defaults__',(rc,metadata)):
                row=invoke('get')
                self.assertTrue(row['beta_editor'])
                request=dict(operation='beta_save',revision=row['revision'],
                             settings=dict(row['settings'],profile='throughput'))
                raw=base64.b64encode(json.dumps(request).encode()).decode()
                self.assertEqual(invoke('save',raw)['status'],'ok')
                self.assertEqual(invoke('save',raw)['status'],'failed')
                self.assertEqual(invoke('get')['settings']['profile'],'throughput')
            self.rollback()

        def test_browser_order_and_return_to_performance(self):
            self.web()
            self.apply()
            self.edit('performance')
            for generation,profile in enumerate(('balanced','performance'),2):
                self.assertEqual(self.edit(profile,browser=True)['status'],'ok')
                before=self.context()
                status=self.manager.status()
                self.assertEqual(status['profile'],profile)
                self.assertEqual(status['settings_generation'],generation)
                self.assertFalse(status['settings_pending'])
                self.assertEqual(self.context(),before)
            self.rollback()

        def test_browser_order_does_not_authorize_other_lines(self):
            self.apply()
            self.edit('performance',browser=True)
            data,meta,_=self.context()
            # Even a matching receipt must not admit changes outside the form.
            changed=b'# unexpected line\n'+data
            meta['editor']['accepted']=[s.sha(changed)]
            s.u.save(self.root/s.u.RC,(changed,0o644))
            s.u.save(self.root/s.u.INSTALL_METADATA,(self.manager.editor.editor_bytes(meta),0o600))
            self.context()
            with self.assertRaisesRegex(ValueError,'Unexpected RC changes'):
                self.manager.status()
            with self.assertRaisesRegex(ValueError,'Unexpected RC changes'):
                self.rollback()

        def test_editor_manual_drift(self):
            self.apply()
            self.edit('performance')
            path=self.root/s.u.RC
            raw=path.read_bytes()
            path.write_bytes(raw.replace(b'performance',b'balanced'))
            with self.assertRaises(ValueError):
                self.rollback()
            path.write_bytes(raw)
            (self.root/s.PINS[0]).write_bytes(b'drift')
            with self.assertRaises(ValueError):
                self.edit('balanced')

        def test_live_and_pending_refused(self):
            for name in ('var/run/adaptive_sqm.pid',s.MARKER,s.STATE+'/recovery.json'):
                path = self.root/name
                path.write_bytes(b'42')
                for action in ('apply','rollback'):
                    with self.assertRaises((ValueError,RuntimeError)):
                        self.manager.change(action,idle,self.fail)
                path.unlink()
                self.assertEqual(self.manager.status()['installed'],s.REV)

        def test_drift(self):
            (self.root/s.WORKER).write_bytes(b'drift')
            for action in ('apply','rollback'):
                with self.assertRaises(ValueError):
                    self.manager.change(action,idle,self.fail)

        def test_failed_proof(self):
            with self.assertRaises(TimeoutError):
                self.apply(lambda: (_ for _ in ()).throw(TimeoutError()))
            self.assertEqual(self.manager.status()['installed'],s.REV)

        def test_io_failure_reverts(self):
            self.fixture.interrupt(OSError,self.apply)
            self.assertEqual(self.manager.status()['installed'],s.REV)
            self.rollback()

        def test_crash_recovery(self):
            self.fixture.interrupt(test_switch.PowerLoss,self.apply)
            with self.assertRaises(ValueError):
                self.manager.status()
            self.rollback()

        def test_crash_during_return(self):
            self.apply()
            self.fixture.interrupt(test_switch.PowerLoss,self.rollback)
            self.rollback()

        def test_active_fast_policy(self):
            def exercise():
                if s.u.existing(self.root/s.LIGHT) and b'fake' in (self.root/s.LIGHT).read_bytes():
                    self.apply(self.fail)
                    return
                policy = s.u.existing(self.root/s.LIGHT)
                self.apply()
                self.assertEqual(s.u.existing(self.root/s.LIGHT),policy)
                self.rollback()
            with patch.object(self.fixture,'rollback',exercise):
                self.fixture.test_new_native_policy()

    suite = unittest.defaultTestLoader.loadTestsFromModule(test_switch)
    suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(Updates))
    if sys.argv[6] in ('selftest15','test15'):
        suite=unittest.TestSuite(Updates(k) for k in unittest.defaultTestLoader.getTestCaseNames(Updates)
                                 if k.startswith('test_fifteenth_'))
    if sys.argv[6] in ('selftest14','test14'):
        suite=unittest.TestSuite(Updates(k) for k in unittest.defaultTestLoader.getTestCaseNames(Updates)
                                 if k.startswith('test_fourteenth_'))
    if sys.argv[6] in ('selftest13','test13'):
        suite=unittest.TestSuite(Updates(k) for k in unittest.defaultTestLoader.getTestCaseNames(Updates)
                                 if k.startswith('test_thirteenth_'))
    if sys.argv[6] in ('selftest12','test12'):
        suite=unittest.TestSuite(Updates(k) for k in unittest.defaultTestLoader.getTestCaseNames(Updates)
                                 if k.startswith('test_twelfth_'))
    if sys.argv[6] in ('selftest11','test11'):
        suite=unittest.TestSuite(Updates(k) for k in unittest.defaultTestLoader.getTestCaseNames(Updates)
                                 if k.startswith('test_eleventh_'))
    if sys.argv[6] in ('selftest10','test10'):
        suite=unittest.TestSuite(Updates(k) for k in unittest.defaultTestLoader.getTestCaseNames(Updates)
                                 if k.startswith('test_tenth_'))
    if sys.argv[6] in ('selftest9','test9'):
        suite=unittest.TestSuite(Updates(k) for k in unittest.defaultTestLoader.getTestCaseNames(Updates)
                                 if k.startswith('test_ninth_'))
    if sys.argv[6] in ('selftest8','test8'):
        suite=unittest.TestSuite(Updates(k) for k in unittest.defaultTestLoader.getTestCaseNames(Updates)
                                 if k.startswith('test_eighth_'))
    if sys.argv[6] in ('selftest7','test7'):
        suite=unittest.TestSuite(Updates(k) for k in unittest.defaultTestLoader.getTestCaseNames(Updates)
                                 if k.startswith('test_seventh_'))
    if sys.argv[6] in ('selftest6','test6'):
        suite=unittest.TestSuite(Updates(k) for k in unittest.defaultTestLoader.getTestCaseNames(Updates)
                                 if k.startswith('test_sixth_'))
    if sys.argv[6] in ('selftest5','test5'):
        suite=unittest.TestSuite(Updates(k) for k in unittest.defaultTestLoader.getTestCaseNames(Updates)
                                 if k.startswith('test_fifth_'))
    if sys.argv[6] in ('selftest4','test4'):
        suite=unittest.TestSuite(Updates(k) for k in unittest.defaultTestLoader.getTestCaseNames(Updates)
                                 if k.startswith('test_fourth_'))
    if sys.argv[6] in ('selftest3','test3'):
        suite=unittest.TestSuite(Updates(k) for k in unittest.defaultTestLoader.getTestCaseNames(Updates)
                                 if k.startswith('test_third_'))
    sys.exit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
