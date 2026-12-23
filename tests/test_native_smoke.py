import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import native_smoke as smoke


def rows():
    return dict(
        health=dict(schema=1,ready=True,phase='running',probe_quorum=True,baseline_ready=True),
        doctor=dict(ok=True,checks={k:dict(ok=True) for k in ('interface','route','shaper','counters','bounds')}),
        overview=dict(schema=1,available=True,sample=dict(secret='private')),
        settings=dict(status='ok',settings=dict(secret='private')),
        events=dict(schema=1,available=True,events=[dict(secret='private')]),
        overview_live=dict(schema=1,available=True,sample={},history_range='live',history=[],history_available=False),
        history_day=dict(schema=1,history_range='day',history_available=True))


class NativeSmokeTests(unittest.TestCase):
    def test_fixed_read_only_checks_redact_all_values(self):
        import json
        data=rows()
        commands={v:k for k,v in smoke.CHECKS.items()}
        seen=[]
        def read(command):
            seen.append(command)
            return data[commands[command]]
        with patch.object(smoke.upgrade,'resume_config',return_value={'private':'private'}):
            result=smoke.collect(read,lambda:True)
        self.assertTrue(result['ok'])
        self.assertEqual(seen,list(smoke.CHECKS.values()))
        self.assertNotIn('private',json.dumps(result))
        self.assertEqual(set(result['checks']),set(smoke.CHECKS)|{'installer_lock','resume_config_readable'})

    def test_failed_and_incomplete_checks_are_not_success(self):
        data=rows()
        data['health']['baseline_ready']=False
        data['doctor']['checks'].pop('bounds')
        data['history_day']['history_range']='week'
        commands={v:k for k,v in smoke.CHECKS.items()}
        with patch.object(smoke.upgrade,'resume_config',side_effect=ValueError('private')):
            result=smoke.collect(lambda cmd:data[commands[cmd]],lambda:False)
        self.assertFalse(result['ok'])
        for name in ('health','doctor','history_day','installer_lock','resume_config_readable'):
            self.assertFalse(result['checks'][name])
        self.assertTrue(result['checks']['overview'])

    def test_shell_inherited_lock_and_release(self):
        self.assertTrue(smoke.lock_check())


if __name__=='__main__': unittest.main()
