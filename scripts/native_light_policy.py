"""Explicit, stopped-only selector for continuous isolated WAN measurement."""
import json
import os
import platform
import sys
import native_rc5_acceptance as acceptance
import adaptive_sqm as sqm
import supervised_entry as entry
import native_light


def change(enable,load=False,fast=False):
    if type(fast) is not bool or (fast and not load):
        raise ValueError('Invalid fast policy')
    if type(load) is not bool or (load and not enable):
        raise ValueError('Invalid load mode')
    if type(enable) is not bool or platform.system()!='FreeBSD' or os.geteuid()!=0:
        raise ValueError('FreeBSD root required')
    state=entry.STATE
    path=state/'native-light.json'
    with acceptance.stopped_lease() as lease:
        lease()
        acceptance.mg.stopped_clean(state)
        row=dict(schema=1,mode='cli')
        if enable:
            before=acceptance.stopped_observation(lease)
            installed=entry.pinned_sources(entry.BASE)
            for name,(installed_path,data) in installed.items():
                if data!=(acceptance.ROOT/installed_path.relative_to(entry.BASE)).read_bytes():
                    raise ValueError('Checkout differs from installation')
            if not before.get('ok') or sqm.BINDING is None:
                raise ValueError('Explicit binding required')
            row=dict(schema=1,version=sqm.VERSION,binding=sqm.binding_token(sqm.BINDING),
                     mode='light',source=native_light.digest(installed['native_counter_api'][1]))
            if load:
                row.update(mode='load',route=native_light.digest(installed['native_route_api'][1]+b'\n'+installed['native_address_api'][1]+b'\n'+installed['native_echo_api'][1]))
            if fast:
                import native_combined_shadow
                result=native_combined_shadow.collect(5,5,held_lease=lease)
                if (result.get('maximum_rounding_bps')!=0 or result.get('ok') is not True or result.get('native_samples')!=25 or
                        result.get('fast_pair_only') is not True or result.get('selected_queue_semantics') is not True):
                    raise ValueError('Native parity failed')
                row.update(mode='fast',rules=native_light.shaper_digest(tuple(installed[k][1] for k in ('native_rule_api','native_topology_api','native_fq_api'))))
            if acceptance.stopped_observation(lease)!=before:
                raise ValueError('Scope changed')
        lease()
        sqm.atomic_json(path,row)
        if sqm.bounded_private_json(path,512)!=row:
            raise ValueError('Policy readback failed')
    return dict(ok=True,requested=row['mode'],service_started=False,shaper_written=False)


if __name__=='__main__':
    try:
        if sys.argv[1:] not in (['--enable'],['--enable-load'],['--enable-fast'],['--disable']):
            raise ValueError('Invalid policy selection')
        print(json.dumps(change(sys.argv[1]!='--disable',sys.argv[1] in ('--enable-load','--enable-fast'),sys.argv[1]=='--enable-fast')))
    except (ValueError,OSError,RuntimeError,TypeError,KeyError,OverflowError,RecursionError) as exc:
        print(json.dumps(dict(ok=False,reason='lifecycle_lock_busy' if isinstance(exc,BlockingIOError)
                             else 'check_stopped_state_installation_and_policy')))
        sys.exit(2)
