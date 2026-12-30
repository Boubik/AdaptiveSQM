"""Compiled IPFW static reference decoder; no real firewall operations."""
import ctypes
from pathlib import Path
from random import Random
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import native_rule_shadow as rules

DOWN='100 queue 1000 ip from any to any in via pppoe0 // selected down'
UP='200 queue 2000 ip from any to any out via pppoe0 // selected up'
LIVE=((10,20),(155.,30.),(('fq','1000',DOWN,'q'),('fq','2000',UP,'q')))
ROWS=((100,0,1,1,1000),(200,0,1,1,2000))


def ins(op,length=1,arg=0):
    return struct.pack('=BBH',op,length,arg)


def rule(number,commands,act=0,setnum=0):
    body=struct.pack('=HHHBBII',act,len(commands)//4,0,setnum,0,number,1)+commands
    body+=bytes((-len(body))%8)
    return struct.pack('=HHI',7,0,len(body)+8)+body


def container(kind,rows):
    body=b''.join(rows)
    return struct.pack('=HHIIHBB',kind,0,len(body)+16,len(rows),0,0,0)+body


def dump(rows,mask=0xffffffff,prefix=b''):
    body=prefix+container(3,rows)
    return struct.pack('=HHHHIIIIII',97,1,0,0,mask,0,1,len(body)+32,0,0)+body


class RuleTests(unittest.TestCase):
    def test_rule_trial_keeps_stopped_evidence_across_samples(self):
        from contextlib import nullcontext
        from unittest.mock import patch
        initial=dict(ok=True,fingerprint='a'*64)
        with patch.object(rules.acceptance,'stopped_lease',return_value=nullcontext(Mock())), \
                patch.object(rules.acceptance,'stopped_observation') as observe, \
                patch.object(rules.shadow,'read_source',return_value=b'fixture'), \
                patch.object(rules.subprocess,'run'),patch.object(rules.ctypes,'CDLL'), \
                patch.object(rules.sqm,'snapshot',return_value=LIVE), \
                patch.object(rules.sqm,'route_identity',return_value='r'), \
                patch.object(rules.sqm,'snapshot_with_rules',return_value=(LIVE,DOWN+'\n'+UP)), \
                patch.object(rules,'RuleReader') as reader:
            reader.return_value.collect.return_value=ROWS
            observe.side_effect=[initial,dict(initial)]
            self.assertTrue(rules.collect(5)['ok'])
            self.assertEqual(reader.return_value.collect.call_count,5)
            observe.side_effect=[initial,dict(initial,fingerprint='b'*64)]
            self.assertEqual(rules.collect(5)['failed_stage'],'final_state')

    def test_measurement_window_requires_cli_parity_and_rechecks(self):
        from unittest.mock import patch
        import native_light as light
        reader=Mock()
        reader.collect.return_value=ROWS
        stats=dict(rule_checks=0,rule_reads=0)
        clock=Mock(return_value=0)
        window=light.RuleWindow(reader,'pppoe0',stats,clock)
        with patch.object(light.sqm,'BINDING',{}), patch.object(light.sqm,'IFACE','pppoe0'), \
                patch.object(light.sqm,'snapshot_with_rules',return_value=(LIVE,DOWN+'\n'+UP)) as full, \
                patch.object(light.sqm,'_verify_snapshot_text',return_value=LIVE) as verify, \
                patch.object(light.sqm,'run',return_value='data') as run:
            for i in range(11):
                self.assertEqual(window.observe(None),LIVE)
            self.assertEqual((full.call_count,verify.call_count,run.call_count),(2,9,18))
            self.assertEqual(stats,dict(rule_checks=2,rule_reads=11))
            clock.return_value=11
            window.observe(None)
            self.assertEqual(full.call_count,3)
            reader.collect.return_value=((100,1,1,1,1000),ROWS[1])
            with self.assertRaises(ValueError):
                window.observe(None)
            self.assertEqual(verify.call_count,9)
            reader.collect.return_value=ROWS
            full.return_value=(LIVE,DOWN+'\n'+UP+'\n300 pipe 10 ip from any to any')
            clock.return_value=22
            with self.assertRaises(ValueError):
                window.observe(None)

    def test_failed_runtime_inventory_retires_adapter_without_cli_substitution(self):
        import native_light as light
        adapter=Mock(window=Mock(),stats=dict(rule_wall_us=0))
        adapter.window.observe.side_effect=ValueError('drift')
        reader=Mock()
        self.assertIsNone(light.Light.measurement_snapshot(adapter,reader))
        adapter.disable.assert_called_once_with('wan')
        reader.snapshot.assert_not_called()

    def test_selected_lines_keep_unknown_actions_and_unrelated_comments(self):
        import adaptive_sqm as sqm
        from native_counter_source import _cli_rule_lines
        prefix='500 allow ip from any to any\n'*5000+DOWN+'\n'+UP+'\n'
        for extra in ('100 queue tablearg ip from any to any','123 skipto 5 pipe 12','400 pipe 0'):
            with self.assertRaises(ValueError):
                _cli_rule_lines(sqm._shaping_lines(prefix+extra))
        with_comment=prefix+'400 allow ip from any to any // pipe 15'
        self.assertEqual(_cli_rule_lines(sqm._shaping_lines(with_comment)),rules.cli_rules(prefix))
        self.assertEqual(len(sqm._shaping_lines(with_comment)),3)

    def test_cli_and_exclusive_selected_reference_parity(self):
        first=rules.cli_rules(DOWN+'\n'+UP+'\n65535 deny ip from any to any')
        self.assertEqual(first,((100,1,1000),(200,1,2000)))
        self.assertEqual(rules.parity(ROWS,first,first,LIVE),ROWS)
        other=(*ROWS,(300,2,0,1,3000))
        self.assertEqual(rules.parity(other,first,first,LIVE),other)
        for bad in (DOWN.replace('1000','tablearg'),DOWN.replace('queue','pipe').replace('1000','0'),
                    '100 queue 65535 ip from any to any'):
            with self.assertRaises(ValueError):
                rules.cli_rules(bad)
        for bad in ((*ROWS,(300,2,0,1,1000)),(*ROWS,(300,2,0,2,10)),
                    ((100,0,0,1,1000),ROWS[1]),(ROWS[1],ROWS[0])):
            with self.assertRaises(ValueError):
                rules.parity(bad,first,first,LIVE)

    def test_template_reuse_always_reads_live_rules(self):
        lib=Mock()
        lib.asqm_rule_abi.return_value=2
        templates=[]
        work=[]
        def read(buf,capacity,count,pair,scratch,size):
            self.assertEqual((capacity,len(buf)),(2,10))
            work.append(scratch)
            self.assertEqual(size,4*1024*1024)
            templates.append(pair)
            buf[:10]=sum(ROWS,())
            ctypes.cast(count,ctypes.POINTER(ctypes.c_uint32))[0]=2
            return 0
        lib.asqm_read_selected_pair.side_effect=read
        reader=rules.RuleReader(lib)
        first=reader.collect(LIVE,'pppoe0')
        self.assertEqual(first,ROWS)
        self.assertIs(reader.collect(LIVE,'pppoe0'),first)
        self.assertEqual(len(work),2)
        self.assertIs(templates[0],templates[1])
        self.assertIs(work[0],work[1])
        changed=(*LIVE[:2],(LIVE[2][0],(*LIVE[2][1][:2],UP+' changed','q')))
        reader.collect(changed,'pppoe0')
        self.assertIsNot(templates[1],templates[2])
        with self.assertRaises(ValueError):
            reader.collect(changed,'pppoe1')
        for missing in range(11):
            def partial(buf,capacity,count,pair,scratch,size):
                for i,value in enumerate(sum(ROWS,())):
                    if i!=missing:
                        buf[i]=value
                if missing!=10:
                    ctypes.cast(count,ctypes.POINTER(ctypes.c_uint32))[0]=2
                return 0
            lib.asqm_read_selected_pair.side_effect=partial
            with self.assertRaises(ValueError):
                reader.collect(LIVE,'pppoe0')
            lib.asqm_read_selected_pair.side_effect=read
            self.assertEqual(reader.collect(LIVE,'pppoe0'),ROWS)
        def corrupt(*args):
            read(*args)
            args[0][4]=0
            return 0
        lib.asqm_read_selected_pair.side_effect=corrupt
        with self.assertRaises(ValueError):
            reader.collect(LIVE,'pppoe0')
        lib.asqm_read_selected_pair.side_effect=None
        lib.asqm_read_selected_pair.return_value=-1
        with self.assertRaises(ValueError):
            reader.collect(changed,'pppoe0')

    def test_wrapper_validates_capacity_and_numeric_fields(self):
        lib=Mock()
        lib.asqm_rule_abi.return_value=2
        def read(buf,capacity,count,scratch,size):
            self.assertEqual(capacity,4096)
            buf[:10]=sum(ROWS,())
            ctypes.cast(count,ctypes.POINTER(ctypes.c_uint32))[0]=2
            return 0
        lib.asqm_read_rules.side_effect=read
        self.assertEqual(rules.RuleReader(lib).collect(),ROWS)
        lib.asqm_rule_abi.return_value=9
        with self.assertRaises(ValueError):
            rules.RuleReader(lib)

    def test_compiled_rule_parser_refuses_indirect_and_malformed_records(self):
        cc=shutil.which('cc')
        if not cc:
            self.skipTest('C compiler unavailable')
        with tempfile.TemporaryDirectory() as tmp:
            library=Path(tmp)/'rules.so'
            subprocess.run([cc,'-std=c11','-Wall','-Wextra','-Werror','-fPIC','-shared',
                '-DASQM_RULE_FIXTURE','-I',str(ROOT/'tests/fixtures'),str(rules.SOURCE),
                '-o',str(library)],capture_output=True,check=True,timeout=30)
            fn=ctypes.CDLL(str(library)).fixture_rules
            fn.argtypes=[ctypes.c_void_p,ctypes.c_size_t,ctypes.POINTER(ctypes.c_uint32),
                         ctypes.c_uint32,ctypes.POINTER(ctypes.c_uint32)]
            fn.restype=ctypes.c_int
            a=rule(100,ins(50,arg=1000))
            b=rule(200,ins(50,arg=2000))
            end=rule(65535,ins(60))
            checked=ctypes.CDLL(str(library)).fixture_selected
            checked.argtypes=fn.argtypes+[ctypes.POINTER(rules.ExpectedRule)]
            wanted=rules.selected_rules(LIVE,'pppoe0')
            def selected(i,*,name=b'pppoe0',direction=None,comment=None,extra=b'',glob=0):
                msg=(comment or (b'selected up' if i else b'selected down'))+b'\0'
                msg+=bytes(-len(msg)%4)
                match=(ins(15,(129 if i else 1) if direction is None else direction)+
                       ins(19,6)+struct.pack('=I16s',glob,name)+ins(0,1+len(msg)//4)+msg+extra)
                return rule(100*(i+1),match+ins(50,arg=1000*(i+1)),len(match)//4)
            def verify(data,ok=False,capacity=2):
                out=(ctypes.c_uint32*20)(*([99]*20))
                count=ctypes.c_uint32(99)
                code=checked(data,len(data),out,capacity,ctypes.byref(count),wanted)
                self.assertEqual(code,0 if ok else -1)
                self.assertEqual(count.value,2 if ok else 99)
                if not ok:
                    self.assertEqual(list(out),[99]*20)
            verify(dump([selected(0),selected(1),end]),True)
            verify(dump([selected(0),selected(1),end]),True,4)
            verify(dump([selected(0),selected(1),rule(300,ins(50,arg=3000)),end]))
            verify(dump([selected(0),selected(1),rule(300,ins(60,0)),end]))
            for pipe in (10,20):
                for group in (0,1):
                    bypass=rule(150,ins(51,arg=pipe),setnum=group)
                    verify(dump([selected(0),bypass,selected(1),end],mask=1))
            for opts in (dict(direction=1),dict(direction=193),dict(name=b'igc0'),dict(glob=1),
                         dict(comment=b'selected other'),dict(extra=ins(15)),dict(extra=ins(20))):
                verify(dump([selected(0),selected(1,**opts),end]))
            verify(dump([selected(0),selected(1),end],mask=0))
            verify(dump([selected(0),selected(0),selected(1),end]))
            verify(dump([selected(0),b,end]))
            good=dump([a,b,end])
            def invoke(data,capacity=4):
                out=(ctypes.c_uint32*20)(*([99]*20))
                count=ctypes.c_uint32(99)
                code=fn(ctypes.create_string_buffer(data),len(data),out,capacity,ctypes.byref(count))
                return code,list(out),count.value
            def check(data,expected=None,capacity=4):
                code,out,n=invoke(data,capacity)
                self.assertEqual(code,0 if expected is not None else -1)
                if expected is None:
                    self.assertEqual((out,n),([99]*20,99))
                else:
                    self.assertEqual((out[:n*5],n),(list(sum(expected,())),len(expected)))
            check(good,ROWS)
            check(dump([a,rule(200,ins(50,arg=2000),setnum=1),end],mask=1),
                  (ROWS[0],(200,1,0,1,2000)))
            name=struct.pack('=HHIIBBH64s',1,0,80,1,0,0,0,b'fixture')
            check(dump([a,b,end],prefix=container(2,[name])),ROWS)
            for bad in (rule(100,ins(50,arg=0)),rule(100,ins(50,arg=65535)),
                        rule(100,ins(50,129,1000)),rule(100,ins(50,0,1000)),
                        rule(100,ins(50,2,1000)),rule(100,ins(50,arg=1000)+ins(51,arg=10)),
                        rule(100,ins(50,arg=1000)+ins(60),act=1),
                        rule(100,ins(60,2)+ins(60),act=1),rule(100,ins(100)),
                        rule(100,ins(50,arg=1000),setnum=32)):
                check(dump([bad,b,end]))
            check(dump([b,a,end]))
            check(dump([a,b]))
            check(good,capacity=1)
            for n in range(len(good)):
                check(good[:n])
            rng=Random(117)
            for _ in range(5000):
                data=bytearray(good)
                for _ in range(3):
                    data[rng.randrange(len(data))]=rng.randrange(256)
                code,out,n=invoke(bytes(data))
                self.assertIn(code,(-1,0))
                if code:
                    self.assertEqual((out,n),([99]*20,99))
                else:
                    self.assertLessEqual(n,4)
                    self.assertTrue(all(1<=out[i*5+4]<=65534 for i in range(n)))


class WorkspaceTests(unittest.TestCase):
    def test_native_io_refuses_partial_and_clears_reused_mapping(self):
        import re
        cc=shutil.which('cc')
        if not cc:
            self.skipTest('requires compiler')
        data=dump([rule(100,ins(50,arg=1000)),rule(200,ins(50,arg=2000)),rule(65535,ins(60))])
        source=re.sub(r'^#include <(?:sys|net|netinet)/.*$','',rules.SOURCE.read_text(),flags=re.M)
        prefix="""
#include "native_rule_fixture.h"
#include <sys/socket.h>
#include <netinet/in.h>
#include <unistd.h>
#include <string.h>
int failed,opens,closes;
#define socket(a,b,c) (opens++,42)
#define close(fd) do { if ((fd)==42) closes++; } while(0)
#define getsockopt(a,b,c,d,e) query(a,d,e)
static int query(int fd,void *data,socklen_t *len) {
    const unsigned char result[]={BYTES};
    ipfw_cfg_lheader req;
    memcpy(&req,data,sizeof(req));
    if(fd!=42 || req.size!=*len || req.opheader.opcode!=IP_FW_XGET ||
       req.flags!=IPFW_CFG_GET_STATIC) return -1;
    memcpy(data,result,sizeof(result));
    *len=sizeof(result);
    if(failed) {
        ((unsigned char *)data)[4194303]=77;
        *len=3;
        return -1;
    }
    return 0;
}
""".replace('BYTES',','.join(map(str,data)))
        with tempfile.TemporaryDirectory() as tmp:
            lib=Path(tmp)/'rules.so'
            subprocess.run([cc,'-std=gnu11','-Wall','-Wextra','-Werror','-shared','-fPIC',
                            '-I',str(ROOT/'tests/fixtures'),'-x','c','-','-o',str(lib)],
                           input=prefix+source,text=True,check=True)
            dll=ctypes.CDLL(str(lib))
            reader=rules.RuleReader(dll)
            for failure in (0,1,0):
                ctypes.c_int.in_dll(dll,'failed').value=failure
                if failure:
                    with self.assertRaises(ValueError):
                        reader.collect()
                else:
                    self.assertEqual(reader.collect(),ROWS)
                self.assertEqual(bytes(reader.scratch),bytes(4*1024*1024))
            with self.assertRaises(ValueError):
                reader.collect(LIVE,'pppoe0')  # no selected match instructions
            self.assertEqual(bytes(reader.scratch),bytes(4*1024*1024))
            self.assertEqual([ctypes.c_int.in_dll(dll,k).value for k in ('opens','closes')],[4,4])
