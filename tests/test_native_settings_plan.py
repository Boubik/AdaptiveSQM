import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import xml.etree.ElementTree as ET
import management as mg
import deploy_ui

XML=b'<opnsense><OPNsense><Unrelated>private</Unrelated></OPNsense></opnsense>'
BASE=b'adaptive_sqm_enable="YES"\nadaptive_sqm_profile="balanced"\nadaptive_sqm_log_interval="30"\n'
ROOT=Path(__file__).resolve().parents[1]

class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state=Path(self.tmp.name)

    def native_xml(self,values):
        root=ET.fromstring(XML)
        node=ET.SubElement(root.find('OPNsense'),'AdaptiveSQM',version='1.0.0')
        for key,value in values.items():
            ET.SubElement(node,key).text=value
        return ET.tostring(root)

    def test_native_roundtrip_all_fields_and_no_source_switch(self):
        data=BASE+b'adaptive_sqm_active=YES\nadaptive_sqm_min_down=12.345\nadaptive_sqm_max_down=100\nadaptive_sqm_startup_timeout=45\n'
        proposed=mg.migration_plan(data,XML,self.state)['proposed']
        native=self.native_xml(proposed)
        self.assertEqual(mg.native_settings(native),mg.service_settings(data))
        result=mg.native_roundtrip(data,native)
        self.assertEqual(result['state'],'equivalent')
        self.assertFalse(result['cutover'])
        self.assertEqual(result['authoritative_source'],'rc.conf')
        self.assertEqual(mg.native_roundtrip(data,XML)['state'],'absent')
        result=mg.native_roundtrip(data,self.native_xml(dict(proposed,active='0',profile='throughput')))
        self.assertEqual(result['differing_fields'],['active','profile'])
        self.assertEqual(result['state'],'different')

    def test_native_rejects_invalid_and_missing_fields(self):
        values=mg.migration_plan(BASE,XML,self.state)['proposed']
        for changes in (dict(enable='YES'),dict(interface='../../wan'),dict(profile='bad'),
                        dict(probe_targets='1.1.1.1,1.1.1.1,9.9.9.9'),dict(min_down='100',max_down='20'),
                        dict(startup_timeout='0'),dict(log_interval='030'),dict(extra='unknown')):
            with self.subTest(changes=changes),self.assertRaises((ValueError,mg.argparse.ArgumentTypeError)):
                mg.native_settings(self.native_xml(dict(values,**changes)))
        native=self.native_xml(values)
        for data in (native.replace(b'version="1.0.0"',b'version="2.0.0"'),
                     native.replace(b'<active>0</active>',b''),
                     native.replace(b'<active>0</active>',b'<active>0</active><active>1</active>'),
                     native.replace(b'<active>0</active>',b'<active><x>0</x></active>'),
                     native.replace(b'<AdaptiveSQM version=',b'<AdaptiveSQM unknown="1" version=')):
            with self.assertRaises(ValueError): mg.native_settings(data)

    def test_roundtrip_cannot_certify_custom_rc_options(self):
        native=self.native_xml(mg.migration_plan(BASE,XML,self.state)['proposed'])
        for extra in (b'adaptive_sqm_python=/tmp/python\n',b'adaptive_sqm_unknown=YES\n'):
            with self.assertRaisesRegex(ValueError,'Custom rc'):
                mg.native_roundtrip(BASE+extra,native)

    def test_installer_pending_blocks_migration_plan(self):
        for name in ('upgrade-pending.json','install-resume.json'):
            path=self.state/name
            path.touch()
            self.assertIn('installer_pending',mg.migration_plan(BASE,XML,self.state)['blockers'])
            path.unlink()

    def test_safe_defaults_and_preserve_explicit_active(self):
        self.assertEqual(mg.settings(b'')['active'],'NO')
        self.assertEqual(mg.settings(b'adaptive_sqm_active=YES\n')['active'],'YES')
        p=mg.migration_plan(BASE,XML,self.state)
        self.assertEqual(p['proposed']['active'],'0')
        self.assertEqual(p['proposed']['enable'],'1')
        self.assertEqual(p['proposed']['profile'],'balanced')
        self.assertEqual(p['proposed']['log_interval'],'30')
        self.assertEqual(p['proposed']['startup_timeout'],'120')
        self.assertEqual(p['state'],'preview_ready')
        self.assertNotIn('private',json.dumps(p))
        self.assertEqual(list(self.state.iterdir()),[])

    def test_schema_matches_proposed_fields_and_is_not_deployed(self):
        model=ET.parse(ROOT/'contrib/experimental/mvc/Settings.xml').getroot()
        p=mg.migration_plan(b'',XML,self.state)
        self.assertEqual(model.findtext('mount'),p['target'])
        self.assertEqual(model.findtext('version'),p['model_version'])
        self.assertEqual({n.tag for n in model.find('items')},set(p['proposed']))
        for field,value in p['proposed'].items():
            self.assertEqual(model.findtext('items/'+field+'/Default') or '',value)
        self.assertFalse(any(k.endswith('/Settings.xml') or k.endswith('/Settings.php') for k in deploy_ui.LEGACY))

    def test_unknown_rc_fields_and_custom_python_block_migration(self):
        for extra in (b'adaptive_sqm_unknown=YES\n',b'adaptive_sqm_python=/tmp/python\n'):
            p=mg.migration_plan(BASE+extra,XML,self.state)
            self.assertIn('custom_rc_options',p['blockers'])
            self.assertEqual(p['state'],'review_required')
            self.assertNotIn('/tmp/python',json.dumps(p))

    def test_invalid_intervals_block(self):
        for extra in (b'adaptive_sqm_startup_timeout=4\n',b'adaptive_sqm_startup_timeout=601\n'):
            with self.assertRaises(ValueError): mg.migration_plan(BASE+extra,XML,self.state)

    def test_existing_native_model_blocks(self):
        p=mg.migration_plan(BASE,b'<opnsense><OPNsense><AdaptiveSQM/></OPNsense></opnsense>',self.state)
        self.assertIn('native_model_already_present',p['blockers'])

    def test_xml_dtd_duplicate_and_wrong_root_refused(self):
        for xml in (b'<!DOCTYPE opnsense><opnsense/>',b'<opnsense><OPNsense/><OPNsense/></opnsense>',b'<other/>'):
            with self.assertRaises(ValueError): mg.migration_plan(BASE,xml,self.state)

    def test_journal_and_binding_are_not_silently_migrated(self):
        (self.state/'recovery.json').symlink_to(self.state/'missing')
        (self.state/'binding.json').touch()
        p=mg.migration_plan(BASE,XML,self.state)
        self.assertIn('recovery_pending',p['blockers'])
        self.assertIn('binding_or_receipt_migration_required',p['blockers'])

    def test_invalid_receipt_reports_review_required(self):
        p=self.state/'setup-receipt.json'
        p.write_text('{}')
        p.chmod(0o600)
        self.assertEqual(mg.setup_state(self.state),'setup_review_required')
        self.assertIn('setup_review_required',mg.migration_plan(BASE,XML,self.state)['blockers'])

    def test_stop_can_succeed_with_retained_journal(self):
        (self.state/'recovery.json').touch()
        with patch.object(mg,'running',return_value=False),patch.object(mg,'run_service') as run:
            self.assertEqual(mg.stop(self.state)['status'],'ok')
            with self.assertRaisesRegex(ValueError,'journal'): mg.stopped_clean(self.state)
            run.assert_not_called()
        self.assertTrue((self.state/'recovery.json').exists())

    def test_stop_still_refuses_uncertain_live_service(self):
        import subprocess
        with patch.object(mg,'running',side_effect=[True,True]),patch.object(mg,'run_service',return_value=subprocess.CompletedProcess([],0)):
            with self.assertRaisesRegex(RuntimeError,'still running'): mg.stop(self.state)

if __name__=='__main__': unittest.main()
