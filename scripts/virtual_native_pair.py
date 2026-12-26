"""Offline RC6 replay. No sockets, commands, persistent files or service lease."""
from collections import deque
import json
from pathlib import Path
import struct
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'contrib/experimental'))
import broker_evidence
import native_echo as echo
from native_counter_source import ReferenceEndpoint
from trusted_measurements import Collector, Evidence

LOCAL=bytes((192,0,2,10))
TARGETS=tuple(bytes((198,51,100,i)) for i in range(1,4))


class Link:
    def __init__(self):
        self.now=0
        self.values=(2**53+1,2**53+3)
        self.index=7
        self.calls=0

    def collect(self,interface):
        return dict(schema=1,ifindex=self.index,counters=list(self.values))

    def __call__(self):
        self.calls+=1
        return self.values

    def check(self,index):
        if index!=7:
            raise ValueError('Link drift')


class Replies:
    def __init__(self):
        self.queue=deque()
        self.now=0.
        self.sent=0
        self.drop=None
        self.last=None

    def send(self,i,request):
        if echo.checksum(request)!=0:
            raise ValueError('Bad request')
        self.sent+=1
        if i==self.drop:
            return
        body=bytes(4)+request[4:]
        body=bytes(2)+struct.pack('!H',echo.checksum(body))+body[4:]
        header=struct.pack('!BBHHHBBH4s4s',0x45,0,20+len(body),0,0,64,1,0,TARGETS[i],LOCAL)
        self.last=(i,header+body)
        self.queue.append(self.last)

    def receive(self,timeout):
        if self.queue:
            self.now+=.003
            return self.queue.popleft()
        self.now+=timeout
        return None


def replay(count=3500):
    if type(count) is not int or not 100<=count<=10000:
        raise ValueError('Invalid replay length')
    link=Link()
    wire=Replies()
    reader=broker_evidence.Reader(lambda:'a'*64,lambda:((10,20),(206.6,33.8),('down','up')),
        lambda:'b'*64,lambda route:None,clock=lambda:link.now)
    evidence=reader.collect()
    counter=ReferenceEndpoint(link,'pppoe0',link,clock=lambda:link.now,parity_interval=10)
    probe=echo.EchoSource(echo.EchoRounds(LOCAL,TARGETS,clock=lambda:wire.now),wire)
    collector=Collector(reader,counter,probe,evidence.identity,evidence.route,(40820,6460),
        compact_poll=True,lean_idle=True,lean_demand=True,verified_counters=lambda:counter.read(verify=True))
    full=light=discarded=missed=stale=0
    try:
        collector.prime(evidence.rates)
        for n in range(1,count+1):
            link.now=wire.now=n
            increments=(23000000,250000) if n%100>=83 else (50000,5000)
            link.values=tuple(x+y for x,y in zip(link.values,increments))
            wire.drop=2 if n%37==0 else None
            if wire.drop is not None:
                # Replay the previous round's valid third reply before fresh replies.
                wire.queue.append(wire.last)
                stale+=1
            previous=counter.last_bracketed
            sample=collector.poll(evidence.rates,previous_bracketed=previous)
            if sample is None:
                if previous or not counter.last_bracketed:
                    raise ValueError('Unexpected transition')
                discarded+=1
                continue
            if (sample.replies[2] is None)!=(wire.drop==2):
                raise ValueError('Unexpected reply acceptance')
            missed+=int(sample.replies[2] is None)
            if type(sample.evidence) is Evidence:
                if not previous or not counter.last_bracketed:
                    raise ValueError('Mixed full interval')
                full+=1
            else:
                light+=1
        if not (full and light and discarded and probe.completed==count and
                link.calls==counter.parity_checks and wire.sent==3*count):
            raise ValueError('Incomplete replay')
        return dict(ok=True,mode='offline_simulation',rounds=count,full=full,telemetry=light,
            transitions_discarded=discarded,reference_reads=link.calls,direct_reads=counter.direct_reads,
            simulated_echo_requests=wire.sent,stale_injected=stale,missing_on_emitted_samples=missed,
            native_backend_active=False,production_authorization=False)
    finally:
        collector.retire()
        probe.retire()
        counter.retire()


if __name__=='__main__':
    print(json.dumps(replay(),sort_keys=True))
