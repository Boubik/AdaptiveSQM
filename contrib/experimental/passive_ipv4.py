"""Offline raw IPv4 handshake normalizer. Not a BPF device or packet capturer.

Only complete, payload-free TCP SYN / SYN+ACK datagrams on the explicitly
pinned local IPv4 address are accepted. The caller must establish the WAN,
capture direction, timestamp and link-layer framing; no checksum assumption
is made because capture/offload positioning is not yet validated.
"""
import hashlib
import struct

MAX_HEADER_BYTES=120


class IPv4Handshake:
    def __init__(self,local,secret):
        if (type(local) is not bytes or len(local)!=4 or local[0] in (0,127) or
                local[0]>=224 or type(secret) is not bytes or len(secret)!=32):
            raise ValueError('Invalid passive IPv4 epoch')
        self.local=local
        self._secret=secret

    def normalize(self,packet,direction):
        """Return opaque flow key, kind and sequence/ACK or None.

        direction is trusted capture metadata ('out'/'in'), not inferred
        solely from TCP flags. Input begins at the IPv4 header. No packet
        bytes or clear endpoints are retained or returned.
        """
        if type(direction) is not str or direction not in ('out','in'):
            raise ValueError('Invalid passive direction')
        if type(packet) is not bytes or not 40<=len(packet)<=MAX_HEADER_BYTES:
            return None
        if packet[0]>>4!=4 or packet[9]!=6:
            return None
        ihl=(packet[0]&15)*4
        if not 20<=ihl<=60 or len(packet)<ihl+20:
            return None
        total,fragment=struct.unpack_from('!HH',packet,2)[0],struct.unpack_from('!H',packet,6)[0]
        if total!=len(packet) or fragment&0xbfff:
            return None
        tcp_len=(packet[ihl+12]>>4)*4
        if not 20<=tcp_len<=60 or ihl+tcp_len!=total:
            return None
        # RFC 3168 classic ECN setup: SYN with ECE+CWR or SYN+ACK
        # with ECE. Still reject reserved/AE bits, data and other flags.
        flags=(2,194) if direction=='out' else (18,82)
        if packet[ihl+12]&15 or packet[ihl+13] not in flags:
            return None
        src,dst=packet[12:16],packet[16:20]
        sport,dport,seq,ack=struct.unpack_from('!HHII',packet,ihl)
        if not sport or not dport:
            return None
        local,remote,lport,rport=(src,dst,sport,dport) if direction=='out' else (dst,src,dport,sport)
        if (local!=self.local or remote==local or remote[0] in (0,127) or remote[0]>=224 or
                (direction=='out' and ack!=0)):
            return None
        opaque=hashlib.blake2s(local+remote+struct.pack('!HH',lport,rport),
                               key=self._secret,digest_size=16).digest()
        return opaque,('syn' if direction=='out' else 'syn_ack'),(seq if direction=='out' else ack)
