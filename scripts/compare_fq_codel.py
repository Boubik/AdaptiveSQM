"""Offline comparison of controlled application measurements. See docs/validation.md."""
import json
import re
import statistics
import sys

if __package__:
    from .compare_trial_intervals import count, number, read_report
else:
    from compare_trial_intervals import count, number, read_report


def metrics(row):
    # One probe per second. Null is a sent probe without a reply, never a zero RTT.
    idle = number(row['idle_ms'], 0, 60000)
    samples = row['loaded_ms']
    if not isinstance(samples, list) or len(samples) != row['seconds']:
        raise ValueError('Expected one probe per second')
    excess = sorted(max(0, number(x, 0, 60000)-idle) for x in samples if x is not None)
    if len(excess) < 100:
        raise ValueError('Need at least 100 successful probes for P99')
    result = {f'p{p}_excess_ms': excess[(p*len(excess)-1)//100] for p in (50,95,99)}
    result.update(idle_ms=idle, loss_pct=100*(len(samples)-len(excess))/len(samples),
                  writes_per_minute=60*count(row['writes'])/len(samples),
                  cpu_pct=number(row['cpu_pct'],0,100000))
    if row['arm']=='A' and row['writes']:
        raise ValueError('Static arm changed rates')
    for key in ('down_mbps','up_mbps'):
        result[key]=number(row[key],0,1e7)
    for key in ('settled_s','queue_resets'):
        value=row[key]
        if value is not None:
            value=count(value) if key=='queue_resets' else number(value,0,len(samples))
        result[key]=value
    return result


def compare(rows):
    if not 6 <= len(rows) <= 40 or len(rows)%2:
        raise ValueError('Supply 3 to 20 complete pairs in acquisition order')
    first=rows[0]
    if (first['direction'] not in ('down','up','both') or first['capacity'] not in ('stable','changing')
            or not re.fullmatch('[a-f0-9]{64}',first['plan_sha256']) or
            not 100<=count(first['seconds'])<=3600):
        raise ValueError('Invalid trial plan')
    order=[first['arm'], 'B' if first['arm']=='A' else 'A']
    pairs=[]
    for i in range(0,len(rows),2):
        pair=rows[i:i+2]
        if ([r['arm'] for r in pair]!=order or set(order)!={'A','B'} or
                any(count(r['pair'])!=i//2+1 or any(r[k]!=first[k] for k in
                    ('direction','capacity','plan_sha256','seconds')) or
                    type(r['seconds']) is not int or r['restored'] is not True for r in pair)):
            raise ValueError('Unmatched, unordered or unrestored trial')
        arms={r['arm']:metrics(r) for r in pair}
        pairs.append(arms)
        order.reverse()
    summary={}
    for key in pairs[0]['A']:
        diffs=[p['B'][key]-p['A'][key] for p in pairs if None not in (p['A'][key],p['B'][key])]
        summary[key]=dict(n=len(diffs),median=statistics.median(diffs) if diffs else None,
                          minimum=min(diffs,default=None),maximum=max(diffs,default=None))
    return dict(pairs=pairs,adaptive_minus_static=summary,plan_sha256=first['plan_sha256'],
                direction=first['direction'],capacity=first['capacity'],seconds=first['seconds'])


if __name__=='__main__':
    try:
        if len(sys.argv)>41:
            raise ValueError
        print(json.dumps(compare([read_report(p) for p in sys.argv[1:]]),allow_nan=False))
    except (OSError,ValueError,TypeError,KeyError,RecursionError):
        sys.exit('Invalid or incomplete paired measurements. See docs/validation.md.')
