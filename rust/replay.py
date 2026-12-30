"""Generate offline v1 records. Only the left column is sent to Rust."""
from collections import deque
from pathlib import Path
import hashlib
import json
import statistics
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import replay_controller as scenarios
from contrib.experimental import controller_channel as channel, controller_replay as adapter
from sqm_controller import Controller


def pin():
    for line in (ROOT / 'rust/reference.sha256').read_text().splitlines():
        digest, path = line.split()
        if hashlib.sha256((ROOT / path).read_bytes()).hexdigest() != digest:
            raise ValueError(f'rc13 reference changed: {path}')


def encode(row):
    return json.dumps(row, separators=(',', ':'), allow_nan=False)


class Capture(Controller):
    raw_action = None

    def step(self, *args, **kwargs):
        decision = super().step(*args, **kwargs)
        if decision:
            i, rate, reason = decision
            self.raw_action = [i, round(rate * 1000), reason]
        return decision


def session(rates=(100000, 20000), profile='performance', holds=(0, 0),
            hints=(None, None), diagnostics=False):
    return dict(schema=1, kind='reset', rates=list(rates),
                floors=[max(1, v // 5) for v in rates],
                caps=[min(2000000, v * 2) for v in rates],
                thresholds=scenarios.sqm.PROFILES[profile], holds=holds,
                hints=hints, diagnostics=diagnostics)


def start(config):
    def mb(key):
        return tuple(v / 1000 if v is not None else None for v in config[key])
    ctl = Capture(mb('floors'), mb('caps'), *config['thresholds'],
                  diagnostic_history=config['diagnostics'])
    ctl.learned_hint = list(mb('hints'))
    return channel.Engine(ctl, config['rates'], config['floors'], config['caps'],
                          holds=config['holds'])


def sample(engine, at, traffic=(95, 2), delay=2, raw=2, **kw):
    row = dict(schema=1, kind='sample', sequence=engine.sequence+1,
               rates=engine.rates, at=at, traffic=traffic, delay=delay,
               raw=raw, ready=True, quality=True, quorum=True)
    row.update(kw)
    return row


def ack(engine):
    i, rate, _ = engine.pending[0]
    rates = engine.rates.copy()
    rates[i] = rate
    return dict(schema=1, sequence=engine.sequence, kind='applied', rates=rates)


def snapshot(e):
    c = e.ctl
    return [e.closed, e.sequence, e.last_at, e.missing, e.recovery, e.rates,
            list(e.pending[0]) if e.pending else None, c.raw_action, c.reason,
            c.retry_delay, c.increase_scale, c.blocked_until, c.down_until,
            c.no_response, c.learned_hint, c.probe, c.feedback,
            c.last_result, c.feedback_result, len(c.hist),
            c.hist[-1] if c.hist else None, len(c.telemetry)]


def event(e, row):
    data = row if isinstance(row, str) else encode(row)
    e.ctl.raw_action = None
    try:
        msg = channel.decode(data.encode())
        if isinstance(msg, dict) and msg.get('kind') == 'applied':
            e.acknowledge(msg)
        else:
            e.step(msg)
    except ValueError:
        e.close()
    return data, encode(snapshot(e))


def run(config, rows):
    e = start(config)
    yield encode(config), encode(snapshot(e))
    for at, row in enumerate(rows, 1):
        yield event(e, sample(e, **({'at': at} | row)))
        if e.closed:
            raise ValueError(f'unexpected reference rejection at {at}')
        if e.pending:
            yield event(e, ack(e))


def legacy(name, guarded):
    telemetry = scenarios.sqm.ProbeTelemetry()
    recent = deque(maxlen=3)
    recovering = False
    for _, traffic, raw, replies in scenarios.scenario(name):
        telemetry.add(replies)
        quorum = sum(x is not None for x in replies.values()) >= 2
        if not quorum:
            recent.clear()
        elif not recovering:
            recent.append(raw)
        recovering = not quorum
        yield dict(traffic=traffic, raw=raw if quorum else None,
                   delay=statistics.median(recent) if len(recent) == 3 else None,
                   quorum=quorum, ready=quorum,
                   quality=quorum and (not guarded or telemetry.increase_allowed()))


def cases():
    for name in scenarios.SCENARIOS:
        for guard in (False, True):
            rates = (500, 100) if name == 'low_speed' else (100000, 20000)
            yield f'{name}-{guard}', run(session(rates), legacy(name, guard))
    for name, rows in adapter.cases():
        yield 'adapter-'+name, run(session((200000, 40000)),
            (dict(traffic=[d, u], delay=f, raw=r, ready=b, quality=q)
             for d, u, f, r, b, q in rows))


def compare(name, step, expected, actual):
    # Python equates True with 1. Preserve boolean types, but allow a
    # diagnostic float and integer with exactly the same numeric value.
    def same(a, b):
        if type(a) is list:
            return (type(b) is list and len(a) == len(b) and
                    all(same(x, y) for x, y in zip(a, b)))
        if type(a) is dict:
            return (type(b) is dict and a.keys() == b.keys() and
                    all(same(x, b[k]) for k, x in a.items()))
        return (type(a) is bool) == (type(b) is bool) and a == b

    if not same(json.loads(expected), json.loads(actual)):
        raise ValueError(f'{name} step {step}: expected {expected}, got {actual}')


def fixtures():
    pin()
    def generate():
        return [(name, list(trace)) for name, trace in cases()]
    first = generate()
    if first != generate():
        raise ValueError('non-deterministic fixtures')
    name, rows = first[0]
    bad = json.loads(rows[1][1])
    bad[8] = 'mutated'
    try:
        compare(name, 1, encode(bad), rows[1][1])
    except ValueError as exc:
        if not str(exc).startswith(name+' step 1:'):
            raise
    else:
        raise ValueError('negative control missed')
    digest = hashlib.sha256(encode(first).encode()).hexdigest()
    if digest != 'be27025ba9f10f46492aa82260006c100e8e45ddf901ef8fa3051ac77cb3a243':
        raise ValueError(f'rc13 fixture drift: {digest}')
    print(len(first), 'traces', sum(len(t) for _, t in first), 'events', digest)


if __name__ == '__main__':
    fixtures()
