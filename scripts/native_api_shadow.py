#!/usr/bin/env python3
"""Explicit stopped-service shadow check; never install or use as authority."""
import argparse
import json
import os
from pathlib import Path
import platform
import stat
import subprocess
import tempfile
import time

import native_rc5_acceptance as acceptance
import adaptive_sqm as sqm

ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/'contrib/experimental/native_read_probe.c'
ENV={'PATH':'/sbin:/usr/sbin:/bin:/usr/bin','LC_ALL':'C'}


# Export only fixed categories, never compiler stderr, source snippets or paths.
COMPILE_CODES=('compiler_timeout','compiler_unavailable','missing_header',
               'missing_member','undeclared_identifier','type_mismatch',
               'signedness','unused_declaration','link_failure','compiler_rejected')


def compile_failure(exc):
    if isinstance(exc,subprocess.TimeoutExpired):
        return 'compiler_timeout'
    if isinstance(exc,OSError):
        return 'compiler_unavailable'
    if not isinstance(exc,subprocess.CalledProcessError):
        return 'compiler_rejected'
    raw=exc.stderr
    if not isinstance(raw,bytes):
        return 'compiler_rejected'
    message=raw[:16384].lower()
    for code,patterns in (
        ('missing_header',(b'file not found',b'no such file or directory')),
        ('missing_member',(b'no member named',b'has no member')),
        ('undeclared_identifier',(b'undeclared identifier',b'undeclared (first use')),
        ('signedness',(b'-wsign-compare',b'different signedness')),
        ('unused_declaration',(b'-Wunused'.lower(),b'unused function',b'unused variable')),
        ('type_mismatch',(b'incompatible',b'incomplete type',b'invalid operands')),
        ('link_failure',(b'undefined reference',b'undefined symbol',b'linker command failed'))):
        if any(pattern in message for pattern in patterns):
            return code
    return 'compiler_rejected'


def integer(v,lo,hi):
    return type(v) is int and lo<=v<=hi


def pair(v,lo,hi):
    return type(v) is list and len(v)==2 and all(integer(x,lo,hi) for x in v)


def decode(data):
    if type(data) is not bytes or not 1<=len(data)<=1024:
        raise ValueError('Invalid native shadow response size')
    def unique(items):
        result={}
        for k,v in items:
            if k in result:
                raise ValueError('Duplicate shadow field')
            result[k]=v
        return result
    row=json.loads(data.decode('ascii'),object_pairs_hook=unique)
    if type(row) is not dict or type(row.get('schema')) is not int or row['schema']!=1:
        raise ValueError('Invalid native shadow schema')
    return row


def counters(row,before,after):
    if (type(row) is not dict or set(row)!={'schema','ifindex','counters'} or
            not integer(row['schema'],1,1) or
            not integer(row['ifindex'],1,2**32-1) or
            not pair(row['counters'],0,2**64-1) or
            not all(type(p) is tuple and pair(list(p),0,2**64-1)
                    for p in (before,after))):
        raise ValueError('Invalid native counter evidence')
    if not all(lo<=v<=hi for lo,v,hi in zip(before,row['counters'],after)):
        raise ValueError('Native counters disagree with CLI bracket')
    return row['ifindex']


def bandwidth(row,ids,rates):
    if (type(row) is not dict or set(row)!={'schema','ids','bps','bandwidth_bits'} or
            not integer(row['schema'],1,1) or
            type(ids) is not tuple or not pair(list(ids),1,65535) or ids[0]==ids[1] or
            not pair(row['ids'],1,65535) or tuple(row['ids'])!=ids or
            type(rates) is not tuple or len(rates)!=2 or any(
                type(v) not in (int,float) or not 0<v<=2**64/1000000 for v in rates) or
            type(row['bandwidth_bits']) is not int or row['bandwidth_bits'] not in (32,64) or
            not pair(row['bps'],1,2**row['bandwidth_bits']-1)):
        raise ValueError('Invalid native bandwidth evidence')
    differences=[]
    for exact,rate in zip(row['bps'],rates):
        cli=round(rate*1000000)
        # ipfw prints three decimals of the selected unit. Allow only
        # that display rounding, never treat it as exact equality.
        tolerance=.5*(1000000 if exact>=10**9 else 1000 if exact>=10**6 else 1)
        difference=abs(exact-cli)
        if difference>tolerance:
            raise ValueError('Native bandwidth disagrees with CLI')
        differences.append(difference)
    return dict(bandwidth_bits=row['bandwidth_bits'],cli_exact=not any(differences),
                maximum_rounding_bps=max(differences))


def invoke(helper,*args):
    started=time.monotonic()
    p=subprocess.run([str(helper),*args],env=ENV,stdin=subprocess.DEVNULL,
                     capture_output=True,timeout=3,check=True,close_fds=True)
    return decode(p.stdout),round((time.monotonic()-started)*1000,3)


def read_source(path):
    """Compile exactly these verified bytes, never reopen a checkout path."""
    for parent in path.parents:
        info=parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o022:
            raise ValueError('Unsafe native shadow source directory')
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,'rb') as stream:
        before=os.fstat(stream.fileno())
        if (not stat.S_ISREG(before.st_mode) or before.st_uid!=os.geteuid() or
                before.st_mode&0o022 or before.st_nlink!=1 or not 0<before.st_size<=32768):
            raise ValueError('Unsafe native shadow source')
        data=stream.read(32769)
        after=os.fstat(stream.fileno())
        if (len(data)!=before.st_size or
                (before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=
                (after.st_size,after.st_mtime_ns,after.st_ctime_ns) or
                not os.path.samestat(after,path.lstat())):
            raise ValueError('Native shadow source changed')
        return data


def collect(count):
    if type(count) is not int or not 1<=count<=20:
        raise ValueError('Invalid shadow count')
    result=dict(schema=1,ok=False,production_authorization=False,
                native_backend_active=False)
    stage='lease'
    try:
        with acceptance.stopped_lease() as lease:
            stage='initial_state'
            before=acceptance.stopped_observation(lease)
            if not before['ok']:
                return dict(result,error='stopped_state_not_verified')
            stage='source'
            data=read_source(SOURCE)
            live=sqm.snapshot()
            ids,rates=live[:2]
            index=None
            counter_times=[]
            rate_times=[]
            exact=True
            maximum_rounding=0
            bits=None
            exact_rates=None
            cli_counter_times=[]
            with tempfile.TemporaryDirectory(prefix='asqm-native-shadow-') as tmp:
                helper=Path(tmp)/'probe'
                source=Path(tmp)/'probe.c'
                source.write_bytes(data)
                stage='compile'
                subprocess.run(['/usr/bin/cc','-std=gnu11','-O2','-Wall','-Wextra',
                    '-Werror',str(source),'-o',str(helper)],env=ENV,
                    stdin=subprocess.DEVNULL,capture_output=True,timeout=30,
                    check=True,close_fds=True)
                stage='decoder_selftest'
                check,_=invoke(helper,'selftest')
                if set(check)!={'schema','ok'} or check['ok'] is not True:
                    raise ValueError('Native decoder self-test failed')
                for _ in range(count):
                    stage='counter_observation'
                    lease()
                    if sqm.snapshot()!=live:
                        raise ValueError('Live snapshot changed before shadow')
                    started=time.monotonic()
                    first=sqm.parse_counters(sqm.run('/usr/bin/netstat','-ibn','-I',sqm.IFACE))
                    cli_counter_times.append((time.monotonic()-started)*1000)
                    row,ms=invoke(helper,'counters',sqm.IFACE)
                    last=sqm.parse_counters(sqm.run('/usr/bin/netstat','-ibn','-I',sqm.IFACE))
                    observed=counters(row,first,last)
                    if index is not None and index!=observed:
                        raise ValueError('Native interface index changed')
                    index=observed
                    counter_times.append(ms)
                    stage='bandwidth_observation'
                    row,ms=invoke(helper,'bandwidth',*(str(v) for v in ids))
                    check=bandwidth(row,ids,rates)
                    if bits is not None and bits!=check['bandwidth_bits']:
                        raise ValueError('Native ABI changed')
                    if exact_rates is not None and exact_rates!=row['bps']:
                        raise ValueError('Exact native bandwidth changed within CLI resolution')
                    exact_rates=list(row['bps'])
                    bits=check['bandwidth_bits']
                    exact=exact and check['cli_exact']
                    maximum_rounding=max(maximum_rounding,check['maximum_rounding_bps'])
                    rate_times.append(ms)
                    if sqm.snapshot()!=live:
                        raise ValueError('Live snapshot changed during shadow')
            stage='final_state'
            if acceptance.stopped_observation(lease)!=before:
                raise ValueError('Stopped configuration changed')
            return dict(result,ok=True,samples=count,bandwidth_bits=bits,
                        cli_exact=exact,maximum_rounding_bps=maximum_rounding,
                        counter_mean_ms=round(sum(counter_times)/count,3),
                        cli_counter_mean_ms=round(sum(cli_counter_times)/count,3),
                        bandwidth_mean_ms=round(sum(rate_times)/count,3))
    except (OSError,ValueError,RuntimeError,TypeError,KeyError,AttributeError,OverflowError,
            RecursionError,subprocess.SubprocessError):
        return dict(result,error='native_shadow_refused_or_incomplete',failed_stage=stage)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples',type=int,default=5)
    args=parser.parse_args()
    if platform.system()!='FreeBSD' or os.geteuid()!=0 or not 1<=args.samples<=20:
        parser.error('Requires root on FreeBSD and 1–20 samples; service must be stopped')
    result=collect(args.samples)
    print(json.dumps(result,sort_keys=True,allow_nan=False))
    return 0 if result['ok'] else 2


if __name__=='__main__':
    raise SystemExit(main())
