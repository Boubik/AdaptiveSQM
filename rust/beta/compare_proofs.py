"""Offline developer comparison. Only synthetic replies and optional /usr/bin/true."""
import argparse
import json
from pathlib import Path
import statistics
import subprocess
import tempfile

import manage

CASE="""
import sys,json
sys.path.insert(0,'scripts')
import virtual_beta6_cost as c
from unittest.mock import patch
from test_beta6_evidence import Proof
class Synthetic(Proof):
    def setUp(self):
        super().setUp()
        self.adapter.route_reference=10-int(sys.argv[1])
        self.collector.renew_proofs=True
        fields=c.sqm.OPERATION_FIELDS+getattr(c.sqm,'DETAIL_FIELDS',())
        self.collector.operation_stats=dict.fromkeys(fields,0)
with patch.object(c,'Proof',Synthetic):
    rows=[c.transaction(True,spawn=sys.argv[2]=='yes') for _ in range(6)]
print(json.dumps([(sum(counts.values()),cpu*1000) for counts,cpu in rows[1:]]))
"""


def compare(spawn):
    with tempfile.TemporaryDirectory() as work:
        root=Path(work)
        trees={7:manage.load_seventh(root,True),
               8:manage.unpack(root,'AdaptiveSQM-Beta8-lab.tar.gz',manage.EIGHTH,'AdaptiveSQM-Beta')}
        for age in (5,22,32):
            results={7:[],8:[]}
            for version in (7,8,8,7):
                data=subprocess.check_output([*manage.PYTHON,'-c',CASE,str(age),'yes' if spawn else 'no'],
                                             cwd=trees[version],timeout=120)
                results[version].extend(json.loads(data))
            for version,rows in results.items():
                counts,cpu=zip(*rows)
                expected=75 if age==5 else 78 if (version,age)==(8,22) else 96
                manage.require(len(rows)==10 and set(counts)=={expected},'Unexpected command budget')
                print(json.dumps(dict(version=version,age_seconds=age,spawn_true=spawn,
                    commands=expected,median_cpu_ms=round(statistics.median(cpu),3),samples=len(rows))))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--spawn',action='store_true',help='Launch /usr/bin/true per modeled command')
    compare(parser.parse_args().spawn)
