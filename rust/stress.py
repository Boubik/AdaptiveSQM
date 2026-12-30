"""Finite, synthetic worker sessions. No appliance data."""
import random
from replay import ack, encode, event, run, sample, scenarios, session, snapshot, start

MISSING = dict(quorum=False, ready=False, quality=False, raw=None, delay=None)


def rejected(case):
    cfg = session()
    e = start(cfg)
    yield encode(cfg), encode(snapshot(e))
    for t in range(1, 6 if str(case).endswith('ack') else 2):
        yield event(e, sample(e, t))
    if case == 'duplicate_ack':
        row = ack(e)
        yield event(e, row)
    elif case == 'wrong_ack':
        row = dict(ack(e), rates=e.rates)
    elif case == 'missing_ack':
        row = sample(e, 6)
    elif case == 'outage':
        for t in range(2, 6):
            yield event(e, sample(e, t, **MISSING))
        row = sample(e, 6, **MISSING)
    else:
        row = sample(e, 2)
        if isinstance(case, dict):
            row.update(case)
        elif case == 'duplicate':
            row = '{"at":2,' + encode(row)[1:]
        elif case == 'absent':
            del row['raw']
        elif case == 'oversized':
            row = encode(row).ljust(513)
        else:
            row = case
    yield event(e, row)
    if not e.closed:
        raise ValueError(f'negative case accepted: {case}')
    yield event(e, sample(e, 3))


def edges():
    for index, bad in enumerate([
            'missing_ack', 'duplicate_ack', 'wrong_ack', 'outage', 'duplicate',
            'absent', 'oversized', '{', 'NaN', '1e999', '[]', {'at': 1},
            {'at': 7}, {'at': -1}, {'rates': [100001, 20000]}, {'sequence': 3},
            {'traffic': [True, 1]}, {'traffic': [1, 100001]}, {'quality': 1},
            {'schema': True}, {'raw': None}, {'delay': 60001}, {'extra': 0},
            {'gain_state': 'confirm'}, {'gain_state': None}, {'quorum': False},
            {'increase_allowed': [0, False]}, {'learned_ceiling': [1, None]}]):
        yield f'reject-{index}-{bad}', rejected(bad)
    for profile in scenarios.sqm.PROFILES:
        for diag in (False, True):
            for rates in [(7, 2), (999, 1000), (9999, 10000), (155000, 31000),
                          (999999, 999000), (1000000, 1001000), (2000000, 2000000)]:
                rows = [dict(traffic=[rates[0]/1000, 0])] * 10
                rows += [dict(traffic=[0, rates[1]/1000], raw=110, delay=110)] * 15
                yield f'{profile}-{rates}-{diag}', run(session(rates, profile, diagnostics=diag), rows)
    for state in ('hold', 'no_gain', 'rollback', 'wait', 'confirm'):
        yield state, run(session(hints=(130000, None)), [{}]*5 + [
            dict(gain_state=state, traffic=[0, 0], learned_ceiling=[130000, None]),
            dict(learned_ceiling=[None, None])])
    for name, tail in [
            ('lost', [MISSING]*3 + [{}]*6),
            ('no-rtt', [dict(raw=None, delay=None)]*8),
            ('confirm', [dict(traffic=[103, 1], gain_state='wait')]*2 +
             [dict(traffic=[103, 1], gain_state='confirm')]),
            ('opposite', [dict(traffic=[1, 20], raw=100)]*2),
            ('unstable', [dict(traffic=[103, 1], raw=35)] + [dict(traffic=[103, 1])]*7)]:
        yield name, run(session(), [{}]*5 + tail)
    yield 'gated', run(session(), [dict(increase_allowed=[False, True])]*10)
    yield 'holds', run(session(holds=(10, 4)), [{}]*11)
    for kind, hits, high in [('repeated', {1, 5, 9}, 80),
                             ('chronic', set(range(1, 13, 2)), 35),
                             ('long', set(range(1, 79, 7)), 35)]:
        yield kind, run(session(), [dict(raw=high if t in hits else 1,
            delay=None, traffic=[65, 1]) for t in range(1, 85)])


    yield 'stale-gap', run(session(), [{}]*4 + [dict(at=7.6+i) for i in range(5)])
    yield 'mixed-feedback', run(session(), [dict(traffic=[99, 7], raw=70)]*2 +
                                      [dict(traffic=[0, 0])]*8)
    yield 'warm-up', run(session(hints=(None, 30000)),
        [dict(traffic=[0, 20], learned_ceiling=[None, 30000])]*5 +
        [dict(traffic=[0, 21], learned_ceiling=[None, 30000])]*3)
    yield 'repeated-no-gain', run(session(), [{}]*2200)
    # Samples at high cadence stress both window eviction and subsecond gates.
    yield 'dense', run(session(diagnostics=True), [
        dict(at=t/100., traffic=[0, 0], delay=0, raw=0) for t in range(1900)])


def sustained(seed, seconds):
    rng = random.Random(seed)
    cfg = session()
    last_write = None
    for offset in range(0, seconds, 3500):
        if last_write is not None:
            cfg['holds'] = [last_write+1800, last_write+30]
        e = start(cfg)
        def segment():
            nonlocal last_write
            yield encode(cfg), encode(snapshot(e))
            for tick in range(1, min(3500, seconds-offset)+1):
                at = offset+tick
                phase = tick % 240
                d, u = (v/1000 for v in e.rates)
                load = [(0.01, 0.01), (d, 0), (0, u), (d, u),
                        (0.65*d, 0), (0, 0.8*u)][phase//40]
                raw = rng.choice([1, 2, 5, 11, 25])
                if phase in (100, 101, 102, 103, 104, 170, 171):
                    raw = 40 if phase < 170 else 75
                kw = dict(traffic=load, raw=raw, delay=raw, quality=rng.random()>0.02,
                          ready=tick>4, increase_allowed=[True, phase != 85])
                if phase in (46, 47):
                    kw = MISSING
                if tick > 3460:
                    kw = dict(traffic=[0, 0])
                yield event(e, sample(e, at, **kw))
                if e.closed:
                    raise ValueError(f'unexpected closure at {at}')
                if e.pending:
                    yield event(e, ack(e))
                    last_write = at
            if e.ctl.probe and offset+3500 < seconds:
                raise ValueError('rotation during probe')
            cfg['rates'] = e.rates
        yield f'seed-{seed}-offset-{offset}', segment()
