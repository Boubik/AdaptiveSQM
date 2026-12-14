#!/usr/bin/env python3
"""Offline synthetic throughput-ramp baseline for the next release.

Uses only the disposable virtual native backend, local controller channel
and private temporary receipts. No real interface, account or IPFW writes.
This is an idealized load trace, not a physical capacity prediction.
"""
import argparse
import json
import tempfile
from virtual_regulation_fixture import Virtual,LocalClient

RATES=(155000,30000)
FLOORS=(31000,6000)
CAPS=(200000,41000)


def ramp(direction,cycles=900,*,loaded=True,gain_retry=20):
    if direction not in (0,1) or type(cycles) is not int or not 20<=cycles<=3600:
        raise ValueError('Invalid offline scenario')
    with tempfile.TemporaryDirectory() as tmp:
        virtual=Virtual(tmp,rates=RATES,floors=FLOORS,caps=CAPS)
        client=LocalClient(rates=RATES,floors=FLOORS,caps=CAPS,gain_retry=gain_retry)
        cycle=virtual.cycle(client,lambda:None)
        cycle.start()
        first_write=None
        reached_cap=None
        confirmed=0
        checkpoints=[]
        for second in range(1,cycles+1):
            traffic=[.5,.2]
            if second>16 and loaded:
                traffic[direction]=virtual.live[1][direction]*.97
            virtual.advance(tuple(traffic))
            row=cycle.step()
            if row['committed']:
                if first_write is None:
                    first_write=second
                checkpoints.append(dict(second=second,limit_mbps=[v/1000 for v in virtual.policy.rates]))
            if row['gain_confirmed']:
                confirmed+=1
            if virtual.policy.rates[direction]==CAPS[direction] and reached_cap is None:
                reached_cap=second
        receipt=virtual.journal()
        return dict(direction=('down','up')[direction],synthetic=True,
                    loaded=loaded,gain_retry_seconds=gain_retry,cycles=cycles,first_write_second=first_write,
                    cap_reached_second=reached_cap,final_mbps=[v/1000 for v in virtual.policy.rates],
                    writes=len(virtual.writes),confirmed_gains=confirmed,
                    settled='unconfirmed_increase' not in receipt,
                    checkpoints=checkpoints)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--cycles',type=int,default=900,choices=range(20,3601),metavar='20..3600')
    args=parser.parse_args()
    print(json.dumps(dict(schema=1,scenarios=[ramp(i,args.cycles,gain_retry=retry) for i in (0,1) for retry in (20,8)],
          note='Synthetic flat RTT and 97% utilization of the virtual limit; not an appliance or line-capacity test.'),indent=2))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
