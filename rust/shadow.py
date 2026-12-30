"""Offline-only comparison against rc13 advance_shadow. Never send an ACK."""
import json
import subprocess

from check import BINARY
from replay import Controller, adapter, compare, encode, pin, scenarios, session


class Observer(Controller):
    def applied(self, *args, **kwargs):
        raise AssertionError("an observer cannot apply a decision")


def exchange(proc, row):
    if row['kind'] not in ('reset', 'sample'):
        raise ValueError('unsupported observation')
    prefix = '!' if row['kind'] == 'reset' else ''
    proc.stdin.write(prefix + encode(row) + '\n')
    state = json.loads(proc.stdout.readline())
    if not state or state[0] or state[15] is not None or state[16] is not None:
        raise ValueError('rejected observation or unexpected probe/feedback')
    return state


def observe(proc, name, rows, profile, reset_at=()):
    rates = [200000, 40000]
    config = session(rates, profile)
    ctl = Observer((40., 8.), (400., 80.), *config['thresholds'])
    restart = True
    proposals = 0
    for seq, row in enumerate(rows, 1):
        if restart or seq in reset_at:
            state = exchange(proc, config)
            if state[1] or state[6] is not None or state[19]:
                raise ValueError('reset retained pending state or evidence')
            local = 0
        local += 1
        sample = adapter.make_sample(seq, [200., 40.], row)
        expected = adapter.advance_shadow(
            ctl, dict(sample=sample, at=seq, reset=seq in reset_at), seq)
        frame = dict(sample, kind='sample', sequence=local, rates=rates,
                     at=seq, quorum=True)
        state = exchange(proc, frame)
        raw = expected['decision']
        if raw is not None:
            raw[1] = round(raw[1]*1000)
        compare(f'{profile}/{name}', seq,
                encode([local, rates, raw, expected['reason']]),
                encode([state[1], state[5], state[7], state[8]]))
        # Rust starts fresh after its own discarded policy decision.
        restart = state[7] is not None
        proposals += restart
    # Discard even a proposal on the last sample of the trace.
    if exchange(proc, config)[6] is not None:
        raise ValueError('proposal survived end of trace')
    return proposals


def main():
    pin()
    samples = proposals = traces = 0
    with subprocess.Popen([BINARY], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, bufsize=1) as proc:
        for profile in scenarios.sqm.PROFILES:
            for name, rows in adapter.cases():
                for resets in ((), (4, 8)):
                    proposals += observe(proc, name, rows, profile, resets)
                    samples += len(rows)
                    traces += 1
        proc.stdin.close()
        if proc.wait() or not proposals:
            raise RuntimeError('observer failed or no proposal exercised')
    print(f'{traces} traces, {samples} observations, {proposals} discarded proposals, '
          '0 ACKs, 0 mismatches')


if __name__ == '__main__':
    main()
