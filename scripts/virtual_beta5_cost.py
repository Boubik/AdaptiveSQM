"""Run from either checkout. Disposable synthetic inputs and a stub WAN ABI."""
import json
from virtual_beta4_cost import bench, RULES, QUEUES, SCHED, sqm
from native_counter_source import WanReader, _cli_rule_lines


class Stub:
    @staticmethod
    def asqm_counter_abi():
        return 1

    @staticmethod
    def asqm_read_counters(*args):
        raise AssertionError('Expected a fused poll')

    asqm_read_wan=asqm_read_counters

    @staticmethod
    def asqm_read_link(name,index,rx,tx,buf):
        index._obj.value=7
        rx._obj.value=900
        tx._obj.value=800
        buf[:]=ROW
        return 0


ROW=bytes.fromhex('c0000201 ffffffff 00000000 c0000202 02')


def main():
    reader=WanReader(Stub())
    def fused():
        row,link=reader.collect_link('pppoe0')
        return row,link[0],link[1][0].hex()
    results={'fused_stub':bench(fused,30000)}
    for rows,n in ((10,500),(5000,10)):
        listing='500 allow ip from any to any // unrelated line\n'*rows+RULES
        def read():
            capture=[]
            inventory,_=sqm._inventory_and_snapshot(listing,QUEUES,SCHED,'igc0',
                ('igc0',)*3,_capture=capture)
            if not inventory['ready'] or capture!=RULES.splitlines():
                raise ValueError('Invalid fixture or shaping selection')
            return inventory,_cli_rule_lines(capture)
        results[str(rows)]=bench(read,n)
    print(json.dumps(results,sort_keys=True))


if __name__=='__main__':
    main()
