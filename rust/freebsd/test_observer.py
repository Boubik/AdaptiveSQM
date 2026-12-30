"""Linux process tests, no target data or native interface access."""
import ctypes
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import observer as ipc

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT/'rust'), str(ROOT/'contrib/experimental')]
from native_counter_source import CounterReader
import shadow

RATES = (200000, 40000)


def sample(rx=0, tx=0):
    return dict(schema=1, ifindex=7, counters=[rx, tx])


class CounterTests(unittest.TestCase):
    def test_freebsd_fixture(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Path(tmp)/'fixture.so'
            subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror',
                            '-fPIC', '-shared', '-fvisibility=hidden',
                            '-DASQM_COUNTER_FIXTURE', '-I', ROOT/'tests/fixtures',
                            ROOT/'contrib/experimental/native_counter_api.c',
                            '-o', lib], check=True, timeout=30)
            handle = ctypes.CDLL(str(lib))
            handle.fixture_mode.argtypes = [ctypes.c_uint]
            handle.fixture_mode.restype = None
            reader = CounterReader(handle)
            for mode in (1, 2, 3, 4, 5, 6, 7, 8, 9):
                handle.fixture_mode(mode)
                with self.assertRaises(ValueError):
                    reader.collect('pppoe0')
            handle.fixture_mode(0)
            row = reader.collect('pppoe0')
            self.assertEqual(row, sample(ipc.U64, 2**63))
            with ipc.observer() as worker:
                self.assertIsNone(worker.observe(sample(ipc.U64-125000, 2**63-62500), 0, RATES))
                self.assertEqual(worker.observe(row, 1000000, RATES), (1., .5))

    def test_shadow(self):
        shadow.pin()
        counts = [0, 0]
        with subprocess.Popen([shadow.BINARY], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True, bufsize=1) as policy:
            for profile in shadow.scenarios.sqm.PROFILES:
                for name, rows in shadow.adapter.cases():
                    observed = []
                    rx = tx = 0
                    with ipc.observer() as worker:
                        worker.observe(sample(), 0, RATES)
                        for seq, (down, up, *rest) in enumerate(rows, 1):
                            rx += round(down*125000)
                            tx += round(up*125000)
                            rates = worker.observe(sample(rx, tx), seq*1000000, RATES)
                            self.assertEqual(rates, (down, up))
                            observed.append((*rates, *rest))
                    for resets in ((), (4, 8)):
                        counts[0] += len(rows)
                        counts[1] += shadow.observe(policy, name, observed, profile, resets)
            policy.stdin.close()
            self.assertEqual(policy.wait(timeout=2), 0)
        self.assertEqual(counts, [664, 109])

    def test_validation(self):
        for row in (dict(sample(), schema=True), sample(True), sample(-1),
                    sample(2**64), dict(sample(), ifindex=0), dict(sample(), extra=0)):
            with self.assertRaises(ValueError):
                ipc.project(row, 0, RATES)
        for rate in (True, 0, 1000001, 2000001):
            with self.assertRaises(ValueError):
                ipc.project(sample(), 0, [rate, 1])

    def test_session_aborts(self):
        for row, at, rates in [(sample(), 1000000, RATES), (sample(1), 499999, RATES),
                               (sample(1), 2500001, RATES), (sample(1), 1000000, (1, 1)),
                               (dict(sample(1), ifindex=8), 1000000, RATES),
                               (sample(ipc.U64), 1000000, RATES)]:
            with ipc.observer() as worker:
                worker.observe(sample(1), 0, RATES)
                proc = worker.proc
                with self.assertRaises(ValueError):
                    worker.observe(row, at, rates)
                self.assertIsNotNone(proc.poll())
                with self.assertRaises(ValueError):
                    worker.observe(sample(1), 1000000, RATES)

    def test_forged_responses(self):
        for i in range(6):
            with ipc.observer() as worker:
                worker.observe(sample(), 0, RATES)
                reply = [b'SQD1', worker.session, 2, 1000000, 1, 1]
                reply[i] = 0 if i else b'SQB1'
                with patch.object(ipc, 'exchange', return_value=tuple(reply)):
                    with self.assertRaises(ValueError):
                        worker.observe(sample(1, 1), 1000000, RATES)
                self.assertIsNone(worker.proc)

    def test_refuse_privileged_launch(self):
        with patch.object(os, 'getresuid', return_value=(1000, 1000, 0)):
            with self.assertRaises(PermissionError):
                ipc.launch()

    def test_linux_descriptors_and_limits(self):
        with tempfile.TemporaryFile() as other:
            os.set_inheritable(other.fileno(), True)
            with ipc.observer() as worker:
                worker.observe(sample(), 0, RATES)
                path = Path('/proc')/str(worker.proc.pid)
                self.assertEqual(set(os.listdir(path/'fd')), {'0', '1', '2'})
                self.assertEqual((path/'environ').read_bytes(), b'')
                limits = (path/'limits').read_text()
                self.assertRegex(limits, r'Max core file size\s+0\s+0')
                self.assertRegex(limits, r'Max cpu time\s+5\s+5')

    def test_bad_streams(self):
        for code, error in [
                ('pass', EOFError),
                ("os.write(1,b'X')", EOFError),
                ("os.write(1,b'XX')", ValueError),
                ("os.write(1,b'\\x00$'+bytes(37))", ValueError),
                ("os.write(1,b'\\x00$'); time.sleep(3)", TimeoutError)]:
            proc = subprocess.Popen([sys.executable, '-I', '-S', '-c',
                                     'import os,time; os.read(0,54); '+code],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
            with patch.object(ipc, 'launch', return_value=proc), ipc.observer() as worker:
                with self.assertRaises(error):
                    worker.observe(sample(), 0, RATES)
                self.assertIsNotNone(proc.poll())

    def test_full_session(self):
        with ipc.observer() as worker:
            for seq in range(3600):
                worker.observe(sample(seq, seq), seq*1000000, RATES)
            with self.assertRaises(ValueError):
                worker.observe(sample(3600, 3600), 3600000000, RATES)


if __name__ == '__main__':
    unittest.main(verbosity=2)
