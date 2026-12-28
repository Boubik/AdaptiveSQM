"""Offline comparison of config.xml observation read brackets on synthetic data."""
import json
from pathlib import Path
import statistics
import sys
import tempfile
import time
import tracemalloc

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'contrib/experimental'))
import identity_system as identity


def measure():
    data=b'<opnsense><system/><plugin>'+b'a'*1200000+b'</plugin></opnsense>'
    identity.parse_config(data)
    revision=(b'<revision><time>1</time><username>test</username>'
              b'<description>fixture</description></revision>')
    before=data.replace(b'</opnsense>',revision+b'</opnsense>')
    after=before.replace(b'<time>1',b'<time>20')
    tracemalloc.start()
    try:
        if not identity.revision_only_change(before,after):
            raise ValueError('Revision comparison failed')
        revision_peak=tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    cpu=[[],[]]
    with tempfile.TemporaryDirectory() as directory:
        path=Path(directory)/'synthetic.xml'
        path.write_bytes(data)
        def read(snapshot=None):
            return identity.read_fixed(path,shared_lock=True,snapshot=True,cached=snapshot)
        for i in range(41):
            for mode in (i%2,1-i%2):
                start=time.process_time_ns()
                first=read()
                if first[1]!=data or read(first if mode else None)!=first:
                    raise ValueError('Unstable fixture')
                if i:
                    cpu[mode].append(time.process_time_ns()-start)
        compared=[]
        for _ in range(40):
            start=time.process_time_ns()
            checked=identity.read_fixed(path,shared_lock=True,snapshot=True,compare=data)
            if checked[1] is not data or read(checked)!=checked:
                raise ValueError('Incorrect comparison bracket')
            compared.append(time.process_time_ns()-start)
        peaks=[]
        for previous in (None,data):
            tracemalloc.start()
            try:
                _,doc=identity.read_fixed(path,shared_lock=True,snapshot=True,compare=previous)
                peaks.append(tracemalloc.get_traced_memory()[1])
            finally:
                tracemalloc.stop()
            if doc!=data or (previous is data and doc is not data):
                raise ValueError('Incorrect comparison')
        replacement=path.with_suffix('.next')
        replacement.write_bytes(data.replace(b'a',b'b'))
        replacement.replace(path)
        if read(first)[1]==data:
            raise ValueError('Missed replacement')
    return dict(mode='offline',bytes_per_document=len(data),pairs=len(cpu[0]),
                compared_pair_us=statistics.median(compared)/1000,revision_peak_bytes=revision_peak,
                full_read_peak_bytes=peaks[0],compared_read_peak_bytes=peaks[1],
                strict_median_us=statistics.median(cpu[0])/1000,
                reused_median_us=statistics.median(cpu[1])/1000,replacement_detected=True,
                note='Local process CPU for two locked reads and content checks only.')


if __name__=='__main__':
    print(json.dumps(measure(),sort_keys=True))
