"""Stream raw and bounded rc13 comparisons, one request in flight."""
from collections import Counter
import json
import subprocess
import tempfile
from replay import ROOT, cases, compare, fixtures

BINARY = ROOT / 'rust/controller/target/release/adaptive-sqm'


def check(traces):
    counts = Counter()
    with subprocess.Popen([BINARY], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, bufsize=1) as proc:
        for name, trace in traces:
            prefix = []
            counts['resets'] += 1
            for index, (data, expected) in enumerate(trace):
                prefix.append(('!' if not index else '') + data + '\n')
                proc.stdin.write(prefix[-1])
                actual = proc.stdout.readline()
                try:
                    compare(name, index, expected, actual)
                except ValueError as exc:
                    # Only synthetic inputs since the most recent rotation.
                    with tempfile.NamedTemporaryFile('w', delete=False) as failed:
                        failed.writelines(prefix)
                    raise ValueError(f'{name} step {index}, replay stdin {failed.name}') from exc
                state = json.loads(actual)
                counts['events'] += 1
                counts['rejects'] += state[0]
                counts['max_hist'] = max(counts['max_hist'], state[19])
                counts['max_telemetry'] = max(counts['max_telemetry'], state[21])
                if state[6] and not state[0]:
                    counts[state[6][2]] += 1
        proc.stdin.close()
        if proc.wait():
            raise RuntimeError('Rust replay failed')
    print(dict(counts), 'mismatches=0')


if __name__ == '__main__':
    fixtures()
    check(cases())
    from stress import edges, sustained
    import sys
    check(edges())
    check(sustained(13, 7000))
    if "--long" in sys.argv:
        check(sustained(40, 72*3600))
