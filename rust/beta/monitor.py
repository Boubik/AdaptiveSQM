"""Read-only Beta checks. The standalone entry point is only for the original Beta 1 kit."""
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import stat
import subprocess
import sys
import time

KIT = Path('/root/asqm-migration/ASQM-switch')
SWITCH_SHA = '111f75c6860613661ba769040d41a861fc20030a62dc2ce21daba616f600d4bb'
REV = 'eba5b074e13f887158b8c95875e56e8f52faa4ca'


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def load():
    require(sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode
            and sys.platform.startswith('freebsd') and os.geteuid()==0, 'use_root_python_-I_-S_-B')
    for folder in (KIT,*KIT.parents):
        st=folder.lstat()
        require(st.st_uid==0 and stat.S_ISDIR(st.st_mode) and not st.st_mode&0o022,'unsafe_directory')
    script=KIT/'switch.py'
    st=script.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_uid==0 and not st.st_mode&0o7022 and
            st.st_nlink==1 and st.st_size<65536 and
            hashlib.sha256(script.read_bytes()).hexdigest()==SWITCH_SHA,'wrong_switch_kit')
    kit=runpy.run_path(str(script))
    require(kit['REV']==REV and not kit['u'].plan(), 'installed_core_mismatch')
    import native_trial_report as report
    return report


def authority(pid,uid,gid,run=subprocess.check_output):
    def rows(*flags):
        data=run(['/usr/bin/procstat',*flags,str(pid)],stdin=subprocess.DEVNULL,
                 stderr=subprocess.DEVNULL,timeout=4,env={'LC_ALL':'C'},text=True)
        return [r.split() for r in data.splitlines() if r.split()[:2]==[str(pid),'asqm-worker']]
    creds=rows('-s')
    require(len(creds)==1 and creds[0][2:]==[str(uid)]*3+[str(gid)]*3+['077','C',str(gid)],
            'worker_identity_or_capsicum')
    files=rows('-f','-C')
    fds={row[2]:row for row in files if row[2].isdigit()}
    require(not any(row[2]=='ctty' for row in files) and set(fds)=={'0','1','2'}
            and all(fds[k][3]=='s' and fds[k][5:7]==[rights,'UDS']
                    for k,rights in [('0','rd,re'),('1','wr,sd')])
            and fds['2'][5:]==['wr,sd','-','/dev/null'],'worker_rights')


def cpu_seconds(text):
    # FreeBSD ps TIME, usually minutes:seconds.centiseconds.
    found=re.fullmatch(r'(?:(\d{1,5})-)?(?:(\d{1,4}):)?(\d{1,8}):([0-5]\d(?:\.\d{1,6})?)',text.strip())
    if not found:
        return None
    d,h,m,s=found.groups()
    return int(d or 0)*86400+int(h or 0)*3600+int(m)*60+float(s)


def store_times(raw,resources,broker,worker,at):
    roles={str(broker):'broker',str(worker):'controller'}
    for line in raw.splitlines():
        fields=line.split()
        require(len(fields)==2 and fields[0] in roles,'worker_changed')
        resources[roles.pop(fields[0])].update(cpu_seconds=cpu_seconds(fields[1]),at=at)
    require(not roles,'worker_changed')


def endpoint(report,revision=REV):
    def observe(key):
        def read():
            return report.process_resources(key,worker_receipt=report.worker_identity_receipt)
        identity,resources=read()
        authority(*identity[-1][:3])
        raw=subprocess.check_output(['/bin/ps','-p',str(key[1])+','+str(identity[-1][0]),'-o','pid=','-o','time='],
            env={'LC_ALL':'C'},timeout=4,stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL,text=True)
        store_times(raw,resources,key[1],identity[-1][0],time.monotonic())
        require(read()[0]==identity,'worker_changed')
        return identity,resources
    require(report.sqm.runtime_health(report.STATE).get('ready') is True,'not_ready')
    point=report.resource_snapshot(capture=lambda:report.interval_snapshot(watch=True),
                                   observe=observe,expected=revision)
    require(point[0][1].get('baseline_ready') is True,'calibrating')
    return point


def interval_costs(row,native):
    # The report already checked counter continuity across both endpoints.
    samples=row['samples']
    fields=('route','shaper','echo')
    cpu=None
    if (type(samples) is int and samples>0 and
            all(type(native.get(k+'_cpu_us')) is int and native[k+'_cpu_us']>=0 for k in fields)):
        cpu={k:round(native[k+'_cpu_us']/samples,3) for k in fields}
    duration=row.get('interval_seconds')
    portion=None
    if cpu and type(duration) in (float,int) and duration>0:
        portion=round(sum(native[k+'_cpu_us'] for k in fields)/(duration*10000),4)
    proof=operations=None
    if 'proof_calls' in native:
        proof={k:native[k] for k in ('proof_calls','proof_verified','proof_cli','paired_primes')}
        proof['native_started']=proof['proof_calls']-proof['proof_cli']
        if type(duration) in (float,int) and duration>0:
            operations={k:round(native[k+'_cpu_us']/(duration*10000),4)
                        for k in ('poll','commit','prime')}
    children=None
    if proof is not None and 'proof_renewed' in native:
        proof['renewed']=native['proof_renewed']
        proof['cli_reasons']={k[4:]:v for k,v in native.items() if k.startswith('cli_')
                              and k!='cli_echo_rounds' and v}
        if type(duration) in (float,int) and duration>0:
            children={k[6:-3]:round(v/(duration*10000),4) for k,v in native.items()
                      if k.startswith('child_') and k.endswith('_us')}
    phases=None
    if proof is not None and 'entry_native' in native:
        proof.update(entry_native=native['entry_native'],extra_native=native['extra_native'])
        phases={k:native[k+'_commands'] for k in ('poll','commit','prime')}
    counts=row.get('native_command_counts')
    rates=None
    if (type(duration) in (float,int) and duration>0 and isinstance(counts,dict)
            and all(type(counts.get(k)) is int and counts[k]>=0
                    for k in ('ipfw','route','ping','netstat','ifconfig'))):
        rates={k:round(counts[k]*60/duration,3) for k in ('ipfw','route','ping','netstat','ifconfig')}
    writes=(row.get('rate_writes') or {}).get('sample')
    per_write=(round(phases['commit']/writes,3) if phases is not None and type(writes) is int
               and writes>0 else None)
    combined=round((counts['ipfw']+counts['route'])*60/duration,3) if rates else None
    grouped=None
    if children is not None and 'ipfw' in children and 'route' in children:
        grouped=round(children['ipfw']+children['route'],4)
    total_cpu=row.get('cpu_percent_of_one_core')
    per_sample=None
    if (type(total_cpu) in (float,int) and total_cpu>=0 and type(samples) is int and samples>0
            and type(duration) in (int,float) and duration>0):
        per_sample=round(total_cpu*duration*10/samples,3)
    total_rate=round(sum(counts[k] for k in rates)*60/duration,3) if rates else None
    own=row.get('broker_process_cpu_pct')
    own_ms=(round(own*duration*10/samples,3) if per_sample is not None and
            type(own) in (float,int) and own>=0 else None)
    return dict(cli_total_per_minute=total_rate,broker_process_ms_per_sample=own_ms,
                ipfw_route_child_cpu_pct=grouped,broker_with_children_ms_per_sample=per_sample,
                ipfw_route_per_minute=combined,cli_per_minute=rates,commit_commands_per_sample_write=per_write,
                inner_checks=proof,broker_thread_cpu_pct=operations,commands_by_phase=phases,
                child_group_cpu_pct=children,cli_wall_seconds=row.get('native_command_wall_seconds'),
                adapter_thread_cpu_pct=portion,cli_counts=row.get('native_command_counts'),
                cli_per_sample=row.get('native_calls_per_sample'),
                adapter_cpu_us_per_sample=cpu,observation=row.get('observation'))


def summary(row):
    native=row.get('native_light') or {}
    worker=row['resources']['controller']
    require(worker['open_descriptors']==3,'unexpected_fd_count')
    alerts=[]
    if row['samples_per_minute']<50:
        alerts.append('low_cadence')
    if row['cpu_percent_of_one_core']>5:
        alerts.append('broker_cpu_budget')
    if (native.get('start_state')!='active' or native.get('end_state')!='active' or
            native.get('partial_cli',False) is not False or type(native.get('fallbacks')) is not int or
            native['fallbacks']!=0 or type(native.get('rounds')) is not int or native['rounds']<=0):
        alerts.append('review_native_path')
    return dict(check='review' if alerts else 'passed',alerts=alerts,
        seconds=row['interval_seconds'],samples=row['samples'],samples_per_minute=row['samples_per_minute'],
        broker_and_reaped_children_cpu_pct=row['cpu_percent_of_one_core'],
        broker_process_cpu_pct=row.get('broker_process_cpu_pct'),
        rust_cpu_pct=row.get('rust_cpu_pct'),rust_rss_kib=worker['rss_kib'],rust_fds=worker['open_descriptors'],capsicum_at_both_ends=True,
        native_start=native.get('start_state'),native_end=native.get('end_state'),native_rounds=native.get('rounds'),
        fast_shaper_reads=native.get('shaper_fast_reads'),fallbacks=native.get('fallbacks'),
        native_recovery={key:native.get(key) for key in
            ('partial_cli','recoveries','retry_attempts','cli_echo_rounds')},
        interval_costs=interval_costs(row,native),
        writes=row['writes'],confirmed_gains=row['confirmed_gains'],
        mean_traffic_mbps=row.get('traffic_sample_mean_mbps'),
        starting_limits_mbps=row['initial_limit_mbps'],ending_limits_mbps=row['final_limit_mbps'])


def main():
    return measure(load(),REV)


def measure(report,revision,*,session=None):
    first=endpoint(report,revision)
    if session is not None:
        require(first[0][0]==session,'session_changed')
    time.sleep(60)
    second=endpoint(report,revision)
    require(first[1]==second[1],'worker_rotated_repeat_measurement')
    delta=report.interval_delta(first[0],second[0])
    delta['resources']=second[2]
    for role,field in [('controller','rust_cpu_pct'),('broker','broker_process_cpu_pct')]:
        a,b=(point[2].get(role,{}) for point in (first,second))
        if a.get('cpu_seconds') is not None and b.get('cpu_seconds') is not None:
            cpu=b['cpu_seconds']-a['cpu_seconds']
            elapsed=b['at']-a['at']
            require(0<=cpu and elapsed>=59 and (role=='broker' or cpu<=elapsed+.1),'worker_changed')
            delta[field]=round(100*cpu/elapsed,3)
    return summary(delta)


def running_session(report,info):
    """Match the actual supervisor status to the verified installed editor."""
    status=report.read(report.STATE/'status.json')
    selected=report.isolated_status_identity(status)
    pid=status.get('worker_pid')
    require(selected is not None and type(pid) is int and pid>1 and
            status.get('phase')=='running' and status.get('mode')=='active' and
            status.get('binding_policy')=='uuid' and status.get('profile')==info['profile'] and
            status.get('snapshot_interval_seconds')==1,'runtime_settings_mismatch')
    return selected[0],pid,selected[1],info['installed'],selected[2]


def editor_check(report,manager,revision):
    """A bounded readiness wait, then a single measured minute. Never start, stop or repair."""
    info=manager.status()
    require(info['installed']==revision,'wrong_editor_revision')
    require(info['settings_pending'] is False and info['autostart']=='NO' and
            info['rc40_backup_verified'] is True,'unsettled_editor')
    health=report.sqm.wait_runtime_health(report.STATE,120)
    if health.get('ready') is not True:
        return dict(check='inconclusive',installed=revision,health=health.get('state'),
                    wait_reason=health.get('wait_reason'),read_only=True)
    session=running_session(report,info)
    try:
        result=measure(report,revision,session=session)
    except ValueError as exc:
        if str(exc)!='worker_rotated_repeat_measurement':
            raise
        return dict(check='inconclusive',reason=str(exc),installed=revision,read_only=True)
    require(manager.status()==info and running_session(report,info)==session,
            'editor_or_session_changed')
    require(report.sqm.runtime_health(report.STATE).get('ready') is True,'health_changed')
    if not 55<=result['seconds']<=90:
        result['alerts'].append('unexpected_interval')
    if not all(report.pair(result[k]) and min(result[k])>0 for k in
               ('starting_limits_mbps','ending_limits_mbps')):
        result['alerts'].append('missing_limits')
    if result['alerts']:
        result['check']='review'
    return dict(result,installed=revision,profile=info['profile'],settings_generation=info['settings_generation'],
                read_only=True,ready=True)


if __name__=='__main__':
    try:
        result=main()
    except Exception as exc:
        known={'worker_identity_or_capsicum','worker_rights','not_ready','calibrating',
               'worker_changed','installed_core_mismatch','wrong_switch_kit','unsafe_directory',
               'unexpected_fd_count','worker_rotated_repeat_measurement','use_root_python_-I_-S_-B'}
        result=dict(check='inconclusive',reason=str(exc) if str(exc) in known else 'check_fresh_session_and_kit')
    print(json.dumps(result,allow_nan=False))
    sys.exit(0 if result['check']=='passed' else 2)
