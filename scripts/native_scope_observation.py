"""Pinned route/address observer for stopped laboratory profiles only.

No route identity replacement or authority to write. Native comparisons
supplement the collector's existing independent CLI evidence.
"""
from ipaddress import IPv4Address
import re

from native_address_shadow import checked_rows


class PinnedScope:
    def __init__(self,interface,targets,local,route_reader,address_reader,cli_routes,cli_addresses):
        if (type(interface) is not str or not re.fullmatch(r'[A-Za-z0-9_]{1,15}',interface) or
                type(targets) is not tuple or len(targets)!=3 or len(set(targets))!=3 or
                any(type(v) is not str or str(IPv4Address(v))!=v for v in targets) or
                type(local) is not bytes or len(local)!=4 or
                not callable(cli_routes) or not callable(cli_addresses)):
            raise ValueError('Invalid native scope')
        self.interface,self.targets,self.local=interface,targets,local
        self.route_reader,self.address_reader=route_reader,address_reader
        self.cli_routes,self.cli_addresses=cli_routes,cli_addresses
        self.expected=None
        self.closed=False
        self.native_reads=0
        self.parity_checks=0
        self.address_checks=0
        self.failure=None

    def retire(self):
        self.closed=True
        self.route_reader=self.address_reader=self.cli_routes=self.cli_addresses=None

    def addresses(self):
        if self.closed:
            raise ValueError('Native scope retired')
        index,rows=self.address_reader.collect(self.interface)
        if (type(index) is not int or not 1<=index<=2**32-1 or
                type(rows) is not tuple or checked_rows(rows)!=rows or
                len(rows)!=1 or rows[0][:4]!=self.local):
            raise ValueError('Native address scope changed')
        return index,rows

    def read(self,*,verify=False):
        if self.closed or type(verify) is not bool:
            raise ValueError('Native scope unavailable')
        stage='scope_unpinned'
        try:
            if self.expected is None and not verify:
                raise ValueError('Native scope not pinned')
            stage='scope_cli_before'
            first=(self.cli_routes(),self.cli_addresses()) if verify else None
            stage='scope_address'
            index,rows=self.addresses()
            stage='scope_route'
            routes=tuple(self.route_reader.collect(t) for t in self.targets)
            for route in routes:
                if (type(route) is not tuple or len(route)!=3 or
                        route[0]!=self.interface or type(route[2]) is not int or route[2]!=index or
                        type(route[1]) is not str or
                        (route[1] and str(IPv4Address(route[1]))!=route[1])):
                    raise ValueError('Native route scope changed')
            stage='scope_address'
            if self.addresses()!=(index,rows):
                raise ValueError('Native address changed during route observation')
            observed=(index,rows,routes)
            if verify:
                stage='scope_cli_after'
                last=(self.cli_routes(),self.cli_addresses())
                stage='scope_parity'
                if first!=last or first!=(tuple(v[:2] for v in routes),rows):
                    raise ValueError('Native scope CLI parity failed')
            stage='scope_epoch'
            if self.expected is not None and observed!=self.expected:
                raise ValueError('Pinned native scope changed')
            self.expected=observed
            self.native_reads+=1
            self.parity_checks+=int(verify)
            return self.local
        except BaseException:
            self.failure=stage
            self.retire()
            raise

    def local_address(self,interface):
        """Fresh native address-only check around an owned echo round."""
        if self.closed or self.expected is None:
            raise ValueError('Native scope unavailable')
        try:
            if interface!=self.interface or self.addresses()!=self.expected[:2]:
                raise ValueError('Pinned native address changed')
            self.address_checks+=1
            return self.local
        except BaseException:
            self.failure='scope_address'
            self.retire()
            raise
