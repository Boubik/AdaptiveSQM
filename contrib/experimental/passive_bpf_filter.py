"""Classic BPF instruction generator for raw IPv4, offline only.

Returns immutable (code, jt, jf, k) records matching FreeBSD bpf_insn.
No ioctl, device, raw sockets, native packet capture or production wiring.
Caller must verify DLT_RAW and set the corresponding capture direction
before installing the read-only filter on a separately authorized adapter.
"""

LD_W_ABS=0x20
LD_H_ABS=0x28
LD_B_ABS=0x30
LD_B_IND=0x50
LD_H_IND=0x48
LD_W_IND=0x40
LD_LEN=0x80
LD_MEM=0x60
LDX_MEM=0x61
LDX_MSH=0xb1
ST=0x02
AND_K=0x54
RSH_K=0x74
LSH_K=0x64
ADD_X=0x0c
JEQ_K=0x15
JEQ_X=0x1d
JGE_K=0x35
JGT_K=0x25
JSET_K=0x45
RET_K=0x06
RET_A=0x16
MAX_SNAPLEN=120


def handshake_filter(local,direction):
    """Return exact raw IPv4, no-payload SYN/SYN+ACK filter instructions.

    No link-layer guessing. Kernel direction must be pinned independently.
    All jump targets are forward, all absolute/indirect loads bounded by
    the classic BPF VM. The accepted byte count equals the IP total length
    and the sum of the two header lengths. Checksum/offload semantics and
    TCP option content deliberately remain outside this filter.
    """
    if (type(local) is not bytes or len(local)!=4 or
            local[0] in (0,127) or local[0]>=224 or
            type(direction) is not str or direction not in ('in','out')):
        raise ValueError('Invalid raw IPv4 capture filter scope')
    address=int.from_bytes(local,'big')
    out=direction=='out'
    local_offset,remote_offset=(12,16) if out else (16,12)
    program=[]

    def op(code,k=0):
        program.append((code,0,0,k))

    def check(code,k,*,reject_true=False):
        # Resolve the reject branch only after all instructions exist.
        program.append((code,None if reject_true else 0,
                        0 if reject_true else None,k))

    op(LD_LEN)
    check(JGE_K,40)
    check(JGT_K,MAX_SNAPLEN,reject_true=True)
    op(ST,0)
    op(LD_B_ABS,0)
    op(AND_K,0xf0)
    check(JEQ_K,0x40)
    op(LD_B_ABS,0)
    op(AND_K,0x0f)
    check(JGE_K,5)
    op(LD_H_ABS,2)
    op(LDX_MEM,0)
    check(JEQ_X,0)
    op(LD_H_ABS,6)
    check(JSET_K,0xbfff,reject_true=True)
    op(LD_B_ABS,9)
    check(JEQ_K,6)
    op(LD_W_ABS,local_offset)
    check(JEQ_K,address)
    op(LD_W_ABS,remote_offset)
    check(JEQ_K,address,reject_true=True)
    op(LD_B_ABS,remote_offset)
    check(JEQ_K,0,reject_true=True)
    check(JEQ_K,127,reject_true=True)
    check(JGE_K,224,reject_true=True)
    op(LDX_MSH,0)
    op(LD_H_IND,0)
    check(JEQ_K,0,reject_true=True)
    op(LD_H_IND,2)
    check(JEQ_K,0,reject_true=True)
    if out:
        op(LD_W_IND,8)
        check(JEQ_K,0)
    op(LD_B_IND,13)
    # Accept exactly plain or RFC 3168 classic ECN setup flags.
    program.append((JEQ_K,1,0,2 if out else 18))
    check(JEQ_K,194 if out else 82)
    op(LD_B_IND,12)
    check(JSET_K,15,reject_true=True)
    op(RSH_K,4)
    check(JGE_K,5)
    op(LSH_K,2)
    op(ADD_X)
    op(LDX_MEM,0)
    check(JEQ_X,0)
    op(RET_A)
    reject=len(program)
    op(RET_K)
    result=tuple((code,reject-i-1 if jt is None else jt,
                  reject-i-1 if jf is None else jf,k)
                 for i,(code,jt,jf,k) in enumerate(program))
    if len(result)>64 or any(not 0<=v<=255 for _,jt,jf,_ in result for v in (jt,jf)):
        raise ValueError('Invalid generated BPF jump budget')
    return result
