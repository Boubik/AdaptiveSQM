"""Synthetic replay for the exact current controller, with no native writes.

Read the dedicated pure computation module from the trusted checkout.
The child is not given the root-owned application directory or native API.
This is an experiment, not an installed worker or a live shadow service.
"""
import json
import math
from pathlib import Path


def computation_source(path):
    return Path(path).read_text(encoding='utf-8')


def cases():
    # Synthetic replay only. A proposal is applied only to a virtual rate pair.
    yield 'idle', [(1., 1., .4, .4, True, True)] * 12
    yield 'upload_congestion', [(1., 39., 85., 85., True, True)] * 12
    yield 'download_congestion', [(195., 1., 90., 90., True, True)] * 12
    yield 'upward_probe', [(195., 1., .5, .5, True, True)] * 16
    yield 'quality_loss', [(195., 1., .5, .5, True, True)] * 6 + [(195., 1., .5, .5, True, False)] * 5
    yield 'missing_rtt', [(195., 1., None, None, False, False)] * 10
    yield 'mixed_congestion', [(195., 39., 90., 90., True, True)] * 10


def make_sample(sequence, rates, row):
    down, up, delay, raw, ready, quality = row
    return dict(schema=1, sequence=sequence, rates=list(rates), traffic=[down, up],
                delay=delay, raw=raw, ready=ready, quality=quality)


def validate_sample(row, sequence):
    if (type(row) is not dict or set(row) != {'schema','sequence','rates','traffic','delay','raw','ready','quality'}
            or type(row['schema']) is not int or row['schema'] != 1
            or type(row['sequence']) is not int or row['sequence'] != sequence
            or not all(type(row[k]) is bool for k in ('ready','quality'))):
        raise ValueError('Invalid replay sample')
    for key, lo, hi in (('rates', .001, 2000), ('traffic', 0, 100000)):
        values = row[key]
        if type(values) is not list or len(values) != 2 or not all(
                type(v) in (int,float) and math.isfinite(v) and lo <= v <= hi for v in values):
            raise ValueError('Invalid replay rates')
    for k in ('delay','raw'):
        value = row[k]
        if value is not None and (type(value) not in (int,float) or not math.isfinite(value) or not 0 <= value <= 60000):
            raise ValueError('Invalid replay delay')
    if row['delay'] is not None and row['raw'] is None:
        raise ValueError('Missing raw delay')
    return row


def advance(ctl, row, now=None, apply=True):
    now = float(row['sequence']) if now is None else now
    rates = tuple(row['rates'])
    decision = ctl.step(now, rates, tuple(row['traffic']), row['delay'],
                        row['ready'], row['raw'], row['quality'])
    if decision is not None and apply:
        ctl.applied(now, rates, decision)
    # Hash all observable controller evidence rather than exposing telemetry.
    state = json.dumps([ctl.metrics, ctl.last_result, ctl.feedback_result,
                        ctl.probe, ctl.feedback, ctl.retry_delay, ctl.increase_scale,
                        ctl.blocked_until, ctl.down_until, ctl.no_response, ctl.increase_ready_samples,
                        ctl.adaptive_retry, ctl.retry_episode, ctl.retry_rearms],
                        sort_keys=True, separators=(',', ':'), allow_nan=False)
    import hashlib
    return dict(schema=1, sequence=row['sequence'], decision=list(decision) if decision else None,
                reason=ctl.reason, state=hashlib.sha256(state.encode('ascii')).hexdigest())


def advance_shadow(ctl, row, sequence):
    """Read-only shadow: never tell the controller a proposal was applied."""
    if type(row) is not dict or set(row) != {'sample','at','reset'}:
        raise ValueError('Invalid shadow envelope')
    if (type(row['at']) not in (int,float) or not math.isfinite(row['at']) or
            not 0 <= row['at'] <= 90 or type(row['reset']) is not bool):
        raise ValueError('Invalid shadow timing')
    sample = validate_sample(row['sample'], sequence)
    if row['reset']:
        ctl.reset()
    result = advance(ctl, sample, now=row['at'], apply=False)
    if result['decision'] is not None:
        # A discarded proposal is not an applied probe or cut. Start a
        # fresh evidence epoch rather than simulating an imaginary write.
        ctl.reset()
    return result
