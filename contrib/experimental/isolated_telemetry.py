"""Broker-only projection to existing overview field names, not live GUI wiring."""
import math
import time

import adaptive_sqm as sqm

KEYS={'sequence','observed_rates_kbit','verified_rates_kbit','traffic_mbps',
      'raw_excess_ms','excess_ms','baseline_ready','probe_quality','committed',
      'gain_confirmed'}


def number(v,maximum):
    return type(v) in (int,float) and math.isfinite(v) and 0<=v<=maximum


def rates(v):
    return type(v) is list and len(v)==2 and all(
        type(x) is int and 1<=x<=round(sqm.TECH_MAX*1000) for x in v)


class Projection:
    """Produce only locally measured or verified fields; leave unknowns absent."""
    def __init__(self):
        self.sequence=0
        self.previous=None
        self.writes=0
        self.gains=0

    def project(self,row,now=None):
        if (type(row) is not dict or set(row)!=KEYS or
                type(row['sequence']) is not int or row['sequence']!=self.sequence+1 or
                not rates(row['observed_rates_kbit']) or not rates(row['verified_rates_kbit']) or
                type(row['traffic_mbps']) is not list or len(row['traffic_mbps'])!=2 or
                not all(number(v,100000) for v in row['traffic_mbps']) or
                any(row[k] is not None and not number(row[k],60000)
                    for k in ('raw_excess_ms','excess_ms')) or
                any(type(row[k]) is not bool for k in ('baseline_ready','probe_quality',
                                                       'committed','gain_confirmed'))):
            raise ValueError('Invalid trusted telemetry projection')
        before,after=row['observed_rates_kbit'],row['verified_rates_kbit']
        changed=sum(a!=b for a,b in zip(before,after))
        if (changed!=int(row['committed']) or (self.previous is not None and before!=self.previous) or
                (row['gain_confirmed'] and row['committed'])):
            raise ValueError('Inconsistent verified rate projection')
        now=time.time() if now is None else now
        if not number(now,2**53):
            raise ValueError('Invalid publication time')
        self.sequence=row['sequence']
        self.previous=list(after)
        self.writes+=int(row['committed'])
        self.gains+=int(row['gain_confirmed'])
        return dict(schema=1,version=sqm.VERSION,updated_at=now,mode='apply_service',
                    limit_mbps=[v/1000 for v in after],traffic_mbps=list(row['traffic_mbps']),
                    excess_rtt_ms=row['excess_ms'],raw_excess_rtt_ms=row['raw_excess_ms'],
                    baseline_ready=row['baseline_ready'],probe_quorum=True,
                    samples_total=self.sequence,writes_total=self.writes,
                    independently_confirmed_gains=self.gains)
