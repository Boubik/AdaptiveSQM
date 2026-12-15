"""Stopped passive lab scope checks; never a broker write authority."""
import hashlib
import json
import math
import re
import time


def cli_scope_fingerprint(interface,names,output,routes):
    """Same exact IPv4 route identity as the CLI broker, from one snapshot."""
    if (type(interface) is not str or type(names) is not tuple or len(names)!=3 or
            len(set(names))!=3 or type(output) is not str or type(routes) is not tuple or
            len(routes)!=len(names)):
        raise ValueError('Invalid passive CLI scope')
    addresses=sorted(re.findall(r'(?m)^\s*inet\s+([^\n]+)',output))
    if not addresses:
        raise ValueError('Missing passive CLI address')
    pairs=[]
    for name,row in zip(names,routes):
        if (type(row) is not tuple or len(row)!=2 or row[0]!=interface or
                type(row[1]) is not str):
            raise ValueError('Passive CLI route changed')
        pairs.append((name,row[1]))
    return hashlib.sha256(json.dumps([interface,addresses,pairs]).encode()).hexdigest()


class ScopeGuard:
    """Check native scope on every call and independently bracket periodically.

    Caller supplies fixed scope, vendor/lifecycle lease and exact CLI check.
    A native or CLI disagreement permanently retires the guard.
    """
    def __init__(self,native,cli,*,clock=time.monotonic):
        if not all(callable(v) for v in (native,cli,clock)):
            raise ValueError('Invalid passive scope guard')
        self.native,self.cli,self.clock=native,cli,clock
        self.pinned=None
        self.last=None
        self.last_parity=None
        self.checks=0
        self.parity_checks=0
        self.closed=False

    def __call__(self,*,force=False):
        if self.closed:
            raise ValueError('Passive native scope retired')
        try:
            at=self.clock()
            if (type(force) is not bool or type(at) not in (int,float) or
                    not math.isfinite(at) or at<0 or (self.last is not None and at<self.last)):
                raise ValueError('Invalid passive scope clock')
            bracket=(force or self.pinned is None or self.checks%10==0 or
                     at-self.last_parity>=2.)
            first=self.cli() if bracket else None
            observed=self.native()
            if self.pinned is not None and observed!=self.pinned:
                raise ValueError('Passive native scope changed')
            if bracket:
                last=self.cli()
                if first!=observed or last!=observed:
                    raise ValueError('Passive native scope parity mismatch')
            end=self.clock()
            if (type(end) not in (int,float) or not math.isfinite(end) or end<at or
                    (bracket and end-at>=2.) or
                    (not bracket and end-self.last_parity>=2.)):
                raise ValueError('Passive native scope deadline exceeded')
            self.pinned=observed
            self.last=end
            self.checks+=1
            if bracket:
                self.last_parity=at
                self.parity_checks+=1
        except BaseException:
            self.closed=True
            raise
