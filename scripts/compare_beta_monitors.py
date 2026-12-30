"""Offline screen for two saved beta.sh monitor JSON objects. No appliance access."""
import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from compare_trial_intervals import COMMANDS, close, count, number, rates, read_report


def project(row):
    if (type(row) is not dict or row.get('check') not in ('passed','review') or
            not re.fullmatch('[a-f0-9]{40}',row['installed']) or
            row['capsicum_at_both_ends'] is not True or count(row['rust_fds'])!=3):
        raise ValueError('Unverified interval')
    alerts=row['alerts']
    if (not isinstance(alerts,list) or bool(alerts)!=(row['check']=='review') or
            any(a not in ('low_cadence','broker_cpu_budget') for a in alerts) or
            row['native_start']!='active' or row['native_end']!='active' or
            count(row['fallbacks']) or not count(row['native_rounds'])):
        raise ValueError('Unstable adapter or monitor alert')
    seconds=number(row['seconds'],55,90)
    samples=count(row['samples'])
    writes=count(row['writes'])
    if not samples or writes>samples:
        raise ValueError('Invalid sample count')
    costs=row['interval_costs']
    calls=costs['cli_counts']
    if type(calls) is not dict or set(calls)!=set(COMMANDS):
        raise ValueError('Incomplete tool counts')
    metrics={k+'_per_minute':60*count(calls[k])/seconds for k in COMMANDS}
    metrics.update(cpu_pct=number(row['broker_and_reaped_children_cpu_pct'],0,102400),
                   samples_per_minute=samples*60/seconds,commands_per_sample=sum(calls.values())/samples,
                   commands_per_minute=sum(calls.values())*60/seconds)
    phases=costs.get('commands_by_phase')
    if phases is not None:
        if type(phases) is not dict or set(phases)!={'poll','commit','prime'}:
            raise ValueError('Incomplete phase counts')
        metrics.update({k+'_per_minute':60*count(v)/seconds for k,v in phases.items()})
    return dict(revision=row['installed'],seconds=seconds,writes=writes,alerts=alerts,
                traffic=rates(row['mean_traffic_mbps']),limits=rates(row['starting_limits_mbps'],.001),
                metrics={k:round(v,4) for k,v in metrics.items()})


def compare(before,after):
    a,b=project(before),project(after)
    reasons=[]
    if a['writes']!=b['writes']:
        reasons.append('write_count')
    if not close(a['seconds'],b['seconds'],0,.10):
        reasons.append('duration')
    for i,direction in enumerate(('down','up')):
        if not close(a['traffic'][i],b['traffic'][i],1,.10):
            reasons.append(direction+'_traffic')
        if not close(a['limits'][i],b['limits'][i],0,.05):
            reasons.append(direction+'_limit')
    delta=None if reasons else {k:round(b['metrics'][k]-v,4)
                                for k,v in a['metrics'].items() if k in b['metrics']}
    return dict(before=a,after=b,mismatches=reasons,delta_after_minus_before=delta)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('before')
    parser.add_argument('after')
    args=parser.parse_args()
    try:
        result=compare(read_report(args.before),read_report(args.after))
    except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError):
        parser.error('Expected two bounded monitor results with verified native intervals')
    print(json.dumps(result,indent=2,allow_nan=False))
    sys.exit(2 if result['mismatches'] else 0)
