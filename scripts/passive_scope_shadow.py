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


def check_cli_scope(interface,names,route,local):
    """Stopped-lab scope: one fresh ifconfig and three exact route reads.

    Reuse the same interface observation for address and route fingerprint
    instead of rereading it immediately. This is not a broker write guard.
    Native echo retains separate before/after-round scope observations.
    """
    from native_echo_shadow import local_address
    from native_route_shadow import cli_route
    import adaptive_sqm as sqm
    if sqm.IFACE!=interface or tuple(sqm.TARGETS)!=names:
        raise ValueError('Stopped CLI scope changed')
    output=sqm.wan_interface_observation()
    if local_address(output)!=local:
        raise ValueError('Stopped CLI scope changed')
    values=[]
    for target in names:
        row=cli_route(target)
        if row[0]!=interface:
            raise ValueError('Stopped CLI scope changed')
        values.append(row)
    if (sqm.IFACE!=interface or tuple(sqm.TARGETS)!=names or
            cli_scope_fingerprint(interface,names,output,tuple(values))!=route):
        raise ValueError('Stopped CLI scope changed')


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
        self.last_parity_check=None
        self.checks=0
        self.parity_checks=0
        self.closed=False
        self.failure=None

    def __call__(self,*,force=False):
        if self.closed:
            raise ValueError('Passive native scope retired')
        stage='scope_clock'
        try:
            at=self.clock()
            if (type(force) is not bool or type(at) not in (int,float) or
                    not math.isfinite(at) or at<0 or (self.last is not None and at<self.last)):
                raise ValueError('Invalid passive scope clock')
            bracket=(force or self.pinned is None or
                     self.checks-self.last_parity_check>=10 or
                     at-self.last_parity>=2.)
            stage='scope_cli_before'
            first=self.cli() if bracket else None
            if bracket and self.pinned is not None and first!=self.pinned:
                stage='scope_parity'
                raise ValueError('Passive leading CLI scope changed')
            stage='scope_native'
            observed=self.native()
            stage='scope_changed'
            if self.pinned is not None and observed!=self.pinned:
                raise ValueError('Passive native scope changed')
            if bracket:
                stage='scope_parity'
                if first!=observed:
                    raise ValueError('Passive leading CLI scope mismatch')
                stage='scope_cli_after'
                last=self.cli()
                stage='scope_parity'
                if last!=observed:
                    raise ValueError('Passive native scope parity mismatch')
            stage='scope_deadline'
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
                self.last_parity_check=self.checks-1
                self.parity_checks+=1
        except BaseException:
            self.failure=stage
            self.closed=True
            raise
