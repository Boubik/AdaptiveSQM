import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import adaptive_sqm as sqm

def sample(ts=1):
    return dict(updated_at=ts,version=sqm.VERSION,worker_pid=10,supervisor_pid=20,
        mode='apply_service',profile='performance',snapshot_interval_seconds=3,
        limit_mbps=[200,41],traffic_mbps=[1,2],excess_rtt_ms=None,probe_replies=2,
        probe_quorum=True,baseline_ready=False,samples_total=10,missed_quorum_total=0,
        writes_total=0,worker_cpu_seconds=.3,worker_elapsed_seconds=10,
        subprocess_calls_total={'ipfw':12},secret='not stored')

class HistoryTests(unittest.TestCase):
    def test_packed_probe_history_round_trip_and_aliases(self):
        with tempfile.TemporaryDirectory() as state:
            path=Path(state)/'history.jsonl'
            probe=dict(probe_attempts=360,probe_no_reply_pct=0.,rtt_variation_ms=None,increase_allowed=False)
            sqm.append_history(state,dict(sample(1),probe_stats=probe))
            raw=json.loads(path.read_text())
            self.assertEqual(raw['probes_v1'],[360,0.,None,False])
            self.assertNotIn('probe_stats',raw)
            with path.open('a') as f:
                for bad in ([2,0,None,True],[363,0,2,True],[3,101,0,False],[3,False,1,False],
                            [6,0,-1,True],[3,0,None,1],None,{},[3,0,0,False,0]):
                    f.write(json.dumps(dict(raw,probes_v1=bad))+'\n')
                f.write(json.dumps(dict(raw,probe_stats=probe))+'\n')
                f.write(json.dumps(dict(sample(2),probe_stats=probe))+'\n')
            rows=sqm.read_history(state,20)
            self.assertEqual([r['updated_at'] for r in rows],[1,2])
            self.assertEqual([r['probe_stats'] for r in rows],[probe,probe])


    def test_compact_calls_mixed_segments_and_bad_vectors(self):
        calls=dict(ipfw=5,route=1,netstat=3,ping=4,ifconfig=2)
        with tempfile.TemporaryDirectory() as state:
            path=Path(state)/'history.jsonl'
            old=dict(sample(1),subprocess_calls_total=calls)
            (Path(state)/'history.previous.jsonl').write_text(json.dumps(old)+'\n')
            (Path(state)/'history.previous.jsonl').chmod(0o600)
            sqm.append_history(state,dict(old,updated_at=2))
            raw=json.loads(path.read_text())
            self.assertEqual(raw['calls_v1'],[1,2,3,4,5])
            self.assertNotIn('subprocess_calls_total',raw)
            with path.open('a') as f:
                for bad in ([1]*4,[1]*6,[True]*5,[-1]*5,[2**53]*5,[1.0]*5,{},None):
                    f.write(json.dumps(dict(raw,calls_v1=bad))+'\n')
                f.write(json.dumps(dict(raw,subprocess_calls_total=calls))+'\n')
            rows=sqm.read_history(state,20)
            self.assertEqual([r['updated_at'] for r in rows],[1,2])
            for row in rows:
                self.assertEqual(row['subprocess_calls_total'],calls)
                self.assertNotIn('calls_v1',row)

    def test_read_history_shares_only_immutable_tags_within_read(self):
        with tempfile.TemporaryDirectory() as state:
            for n in range(3):
                sqm.append_history(state,sample(n))
            rows=sqm.read_history(state,3)
            self.assertIs(rows[0]['profile'],rows[1]['profile'])
            rows[0]['limit_mbps'][0]=1
            self.assertEqual(rows[1]['limit_mbps'],[200,41])
            self.assertEqual(sqm.read_history(state,3)[0]['limit_mbps'],[200,41])

    def test_atomic_cleanup_only_on_unsuccessful_replace(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'data.json'
            with patch.object(sqm.os.path,'exists',side_effect=AssertionError):
                sqm.atomic_json(path,{'ok':True})
            with patch.object(sqm.os,'replace',side_effect=OSError):
                with self.assertRaises(OSError):
                    sqm.atomic_json(path,{'ok':False})
            self.assertEqual(list(path.parent.iterdir()),[path])
            self.assertEqual(json.loads(path.read_text()),{'ok':True})

    def test_decoder_reuse_keeps_duplicate_and_numeric_checks_per_row(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'history.jsonl'
            path.write_bytes(b'{"updated_at":1,"d":{"k":1}}\n'
                             b'{"updated_at":2,"d":{"k":2,"k":2}}\n'
                             b'{"updated_at":3,"d":{"k":1e999}}\n'
                             b'{"updated_at":4,"d":{"k":4}}\n')
            path.chmod(0o600)
            rows=sqm.read_history(folder,10)
            self.assertEqual([r['updated_at'] for r in rows],[1,4])
            rows[0]['d']['k']=5
            self.assertEqual(rows[1]['d']['k'],4)

    def test_period_and_projection(self):
        with tempfile.TemporaryDirectory() as d:
            p=sqm.MetricsPublisher(d)
            p.publish(sample(1),0)
            p.publish(sample(2),10)
            p.publish(sample(3),60)
            rows=sqm.read_history(d,10)
            self.assertEqual([r['updated_at'] for r in rows],[1,3])
            self.assertNotIn('secret',rows[0])
            self.assertIsNone(rows[0]['excess_rtt_ms'])
            self.assertEqual(json.loads((Path(d)/'metrics.json').read_text())['updated_at'],3)

    def test_sparse_recent_latency_round_trips_missing_and_zero(self):
        with tempfile.TemporaryDirectory() as state:
            sqm.append_history(state,sample(1))
            sqm.append_history(state,dict(sample(2),excess_rtt_ms=0.))
            path=Path(state)/'history.jsonl'
            first,second=map(json.loads,path.read_text().splitlines())
            self.assertNotIn('excess_rtt_ms',first)
            self.assertEqual(second['excess_rtt_ms'],0.)
            first['excess_rtt_ms']=None
            self.assertEqual(sqm.read_history(state,2),[first,second])

    def test_rotation_bounded_and_ordered(self):
        with tempfile.TemporaryDirectory() as d,patch.object(sqm,'HISTORY_BYTES',1200):
            for i in range(20): sqm.append_history(d,sample(i))
            files=list(Path(d).glob('history*.jsonl'))
            self.assertEqual(len(files),2)
            self.assertTrue(all(f.stat().st_size<=1200 for f in files))
            rows=sqm.read_history(d,2)
            self.assertEqual([x['updated_at'] for x in rows],[18,19])

    def test_corrupt_partial_lines_and_empty(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(sqm.read_history(d,5),[])
            sqm.append_history(d,sample())
            p=Path(d)/'history.jsonl'
            with p.open('ab') as f: f.write(b'bad\n{"updated_at":9')
            self.assertEqual(len(sqm.read_history(d,5)),1)

    def test_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            target=p/'untouched'
            target.write_text('untouched')
            (p/'history.jsonl').symlink_to(target)
            with self.assertRaises(OSError): sqm.append_history(p,sample())
            self.assertEqual(target.read_text(),'untouched')

    def test_history_failure_does_not_break_snapshot(self):
        with tempfile.TemporaryDirectory() as d,patch.object(sqm,'append_history',side_effect=OSError('full')),patch.object(sqm,'emit') as log:
            sqm.MetricsPublisher(d).publish(sample(),0)
            self.assertTrue((Path(d)/'metrics.json').exists())
            self.assertEqual(log.call_args.kwargs['event'],'history_error')

    def test_limits(self):
        for limit in (0,1441,True):
            with self.assertRaises(ValueError): sqm.read_history('/unused',limit)

    def test_short_burst_survives_idle_publication(self):
        import overview
        with tempfile.TemporaryDirectory() as d:
            p=sqm.MetricsPublisher(d)
            p.aggregate.add([0.1,0.1],[200,41])
            p.publish(sample(0),0)
            for i in range(1,61):
                traffic=[188.88,6.9] if 5<=i<=14 else ([1,40] if 15<=i<=24 else [0,0])
                rates=[205,41] if 9<=i<=14 else ([200,38.9] if i>=20 else [200,41])
                p.aggregate.add(traffic,rates,16 if 5<=i<=14 else None,55 if i==15 else None)
                if i==20: p.aggregate.limits([200,38.9])
                if i%10==0: p.publish(dict(sample(i),traffic_mbps=traffic,limit_mbps=rates),i)
            row=sqm.read_history(d,10)[-1]
            a=row['aggregate']
            self.assertEqual(a['samples'],60)
            self.assertEqual(a['traffic_peak_mbps'],[188.88,40])
            self.assertEqual(a['traffic_mean_mbps'],[31.647,7.817])
            self.assertEqual(a['limit_min_mbps'],[200,38.9])
            self.assertEqual(a['limit_max_mbps'],[205,41])
            self.assertEqual(a['excess_rtt_peak_ms'],16)
            self.assertEqual(a['raw_excess_rtt_peak_ms'],55)
            self.assertEqual(a['delay_samples'],10)
            self.assertEqual(row['traffic_mbps'],[0,0])
            self.assertEqual(overview.project(row)['aggregate'],a)
            self.assertNotIn('aggregate',json.loads((Path(d)/'metrics.json').read_text()))
            self.assertEqual(p.aggregate.count,0)

    def test_missing_latency_is_not_zero(self):
        import overview
        a=sqm.HistoryAggregate()
        a.add([0,0],[200,41])
        self.assertIsNone(a.summary()['raw_excess_rtt_peak_ms'])
        self.assertIsNone(a.summary()['excess_rtt_peak_ms'])
        self.assertEqual(a.summary()['delay_samples'],0)
        self.assertIsNone(overview.project(sample())['aggregate'])
        self.assertIsNone(overview.project(dict(sample(),aggregate={'samples':0}))['aggregate'])

    def test_limit_write_preserved_without_extra_traffic_sample(self):
        a=sqm.HistoryAggregate()
        a.add([180,2],[200,41],20,22)
        a.limits([205,41])
        a.limits([200,38.9])
        result=a.summary()
        self.assertEqual(result['samples'],1)
        self.assertEqual(result['traffic_mean_mbps'],[180,2])
        self.assertEqual(result['limit_max_mbps'],[205,41])
        self.assertEqual(result['limit_min_mbps'],[200,38.9])

    def test_bounded_history_io_and_cross_block_records(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'history.jsonl'
            one=b'{"updated_at":1}\n'
            two=b'{"updated_at":2}\n'
            path.write_bytes(one*20000+two)
            path.chmod(0o600)
            with patch.object(sqm.os,'pread',wraps=sqm.os.pread) as read:
                self.assertEqual(sqm.read_history(d,1),[dict(updated_at=2)])
                self.assertEqual(read.call_count,1)
                self.assertEqual(read.call_args.args[1],32768)
            for suffix in (0,1,2,7,len(two)-1,len(two),len(two)+1):
                path.write_bytes(one+b'x'*70000+b'\n'+two+b'x'*(32768-suffix))
                self.assertEqual(sqm.read_history(d,2),[dict(updated_at=1),dict(updated_at=2)])
            with patch.object(sqm.os,'pread',return_value=b''):
                with self.assertRaises(ValueError):
                    sqm.read_history(d,1)

    def test_recent_read_parses_only_requested_valid_tail(self):
        with tempfile.TemporaryDirectory() as d:
            for i in range(100):
                sqm.append_history(d,sample(i))
            path=Path(d)/'history.jsonl'
            with path.open('ab') as stream:
                stream.write(b'{"updated_at":true}\n'+b'['*1100+b'0'+b']'*1100+b'\n')
                stream.write(b'{"updated_at":1000')
            with patch.object(sqm.json.JSONDecoder,'decode',autospec=True,
                              side_effect=json.JSONDecoder.decode) as decode:
                rows=sqm.read_history(d,3)
                self.assertEqual([r['updated_at'] for r in rows],[97,98,99])
                self.assertEqual(decode.call_count,5)

    def test_archive_serializes_once_and_retains_durability(self):
        with tempfile.TemporaryDirectory() as d:
            a=sqm.HistoryAggregate()
            a.add([1.,2.],[200.,41.])
            row=dict(sample(100),aggregate=a.summary())
            with patch.object(sqm,'_history_encode',wraps=sqm._history_encode) as encode, \
                    patch.object(sqm.os,'fsync') as sync:
                sqm.append_archive(d,row)
                self.assertEqual(encode.call_count,1)
                self.assertEqual(sync.call_count,2)
            self.assertEqual(sqm.read_archive(d,'day',now=101)[0]['aggregate'],a.summary())

    def test_resource_intervals(self):
        import overview
        with tempfile.TemporaryDirectory() as state:
            a=sqm.HistoryAggregate()
            a.add([1.,2.],[200.,41.])
            rows=[dict(sample(i*60),aggregate=a.summary(),resource_window=[
                60000,3000000,1048576,1024*i,600000,0,0]) for i in range(1,16)]
            for row in rows:
                row['activity_window']=[60000,1,2,1,0]
            sqm.append_archive_batch(state,rows)
            r=sqm.archive_document(sqm.archive_path(state,0),0)['tiers']['3600'][0]
            self.assertEqual(overview.activity_rates(r),dict(seconds=900,inputs=1,outputs=2,fallbacks=15,recoveries=0))
            self.assertIsNone(overview.activity_rates(dict(activity_window=[60000,0,False,0,0])))
            self.assertEqual(overview.resource_rates(r),dict(seconds=900,payload_bytes=15*1048576,cpu=5,payload=60,
                peak=15,route=1,shaper=0,echo=0))
            for bad in ([True]*7,[0]*7,[],None):
                self.assertIsNone(overview.resource_rates(dict(resource_window=bad)))

    def test_sparse_history_and_mixed_activity_versions(self):
        import overview
        row=sample(1)
        self.assertNotIn('latency_windows',sqm.history_record(dict(row,latency_windows={})))
        self.assertEqual(sqm.history_record(dict(row,latency_windows={'rtt_p90_10s':0}))['latency_windows']['rtt_p90_10s'],0)
        full=dict(activity_window=[30000,1,1,0,0,25,10,9,7,90,10])
        self.assertEqual(overview.activity_rates(full)['native_pct'],90)
        self.assertEqual(overview.activity_rates(full)['native_sends'],3)
        other=dict(activity_window=full['activity_window'][:9]+[0,100])
        sqm.merge_resources(other,full)
        self.assertEqual(overview.activity_rates(full)['cli_pct'],55)
        zero=dict(activity_window=full['activity_window'][:9]+[0,0])
        self.assertNotIn('cli_pct',overview.activity_rates(zero))
        self.assertEqual(overview.activity_rates(zero)['native_sends'],0)
        new=dict(activity_window=[30000,1,1,0,0,25,10,9,7])
        sqm.merge_resources(new,full)
        self.assertNotIn('native_pct',overview.activity_rates(full))
        self.assertNotIn('native_sends',overview.activity_rates(full))
        self.assertEqual(overview.activity_rates(new)['fast'],14)
        sqm.merge_resources(new.copy(),new)
        self.assertEqual(overview.activity_rates(new)['load'],20)
        sqm.merge_resources(dict(activity_window=[60000,1,1,0,0]),new)
        self.assertNotIn('load',overview.activity_rates(new))

    def test_merged_windows_reject_duration_and_counter_overflow(self):
        for key,data in [('activity_window',[1800000,1,1,0,0]),('resource_window',[1800000,1,1,100,0,0,0])]:
            for i,n in ((0,1900001),(1,2**53-1)):
                row={key:data.copy()}
                row[key][i]=n
                sqm.merge_resources({key:data},row)
                self.assertNotIn(key,row)
            row={key:data.copy()}
            sqm.merge_resources({key:data},row)
            self.assertEqual(row[key][0],3600000)
            self.assertEqual(row[key][3],data[3])

    def test_command_deltas_share_only_common_coverage(self):
        import overview
        v=[30000,1,2,0,0,25,10,9,7,90,10,0,15]
        both=dict(activity_window=v+[3,0])
        self.assertEqual(overview.activity_rates(both)['total_calls'],28/30)
        self.assertEqual(overview.activity_rates(both)['ping_calls'],10/30)
        self.assertEqual(overview.activity_rates(dict(activity_window=v[:9]+[0]*6))['total_calls'],0)
        self.assertEqual(overview.activity_rates(both)['netstat_calls'],0)
        self.assertEqual(overview.activity_rates(both)['ifconfig_calls'],.1)
        self.assertIsNone(sqm.activity_window(dict(activity_window=v+[1])))
        self.assertIsNone(sqm.activity_window(dict(activity_window=v+[1,False])))
        sqm.merge_resources(dict(activity_window=v),both)
        self.assertEqual(overview.activity_rates(both)['ipfw_calls'],.5)
        self.assertNotIn('total_calls',overview.activity_rates(both))
        self.assertNotIn('netstat_calls',overview.activity_rates(both))
        row=dict(activity_window=v)
        self.assertEqual(overview.activity_rates(row)['ipfw_calls'],.5)
        self.assertEqual(overview.activity_rates(row)['route_calls'],0)
        sqm.merge_resources(dict(activity_window=v[:11]),row)
        self.assertNotIn('route_calls',overview.activity_rates(row))
        self.assertEqual(overview.activity_rates(row)['native_pct'],90)
        self.assertIsNone(overview.activity_rates(dict(activity_window=v[:-1])))
        self.assertIsNone(overview.activity_rates(dict(activity_window=v[:-1]+[False])))

    def test_batched_window_boundaries_and_partial_coverage(self):
        with tempfile.TemporaryDirectory() as state:
            rows=[]
            for i in range(30):
                a=sqm.HistoryAggregate()
                a.add([i,2],[200,41])
                row=dict(sample(i*60),aggregate=a.summary(),
                         activity_window=[60000,1,2,0,0,30,10,9,7,90,10,i,60],
                         resource_window=[60000,1,i,100+i,1,2,3])
                if i==15:
                    del row['resource_window']
                rows.append(row)
            before=json.dumps(rows)
            with patch.object(sqm,'combine_aggregates',wraps=sqm.combine_aggregates) as merge:
                sqm.append_archive_batch(state,rows)
                self.assertEqual(merge.call_count,43)
            self.assertEqual(json.dumps(rows),before)
            tiers=sqm.archive_document(sqm.archive_path(state,0),0)['tiers']
            self.assertEqual([r['aggregate']['traffic_mean_mbps'][0] for r in tiers['900']],[7,22])
            hour=tiers['3600'][0]
            self.assertNotIn("worker_pid",hour)
            self.assertNotIn("supervisor_pid",hour)
            self.assertEqual(sqm.history_record(rows[0])["worker_pid"],10)
            self.assertEqual(hour['aggregate']['traffic_mean_mbps'][0],14.5)
            self.assertEqual(hour['activity_window'][-2:], [435,1800])
            self.assertEqual(hour['resource_window'][:4],[1740000,29,420,129])

    def test_archive_batch_matches_individual_observations_and_reduces_syncs(self):
        with tempfile.TemporaryDirectory() as batched, tempfile.TemporaryDirectory() as individual:
            observations=[]
            for i,ts in enumerate((700,760,820,880,940,1000,1060,1120)):
                a=sqm.HistoryAggregate()
                a.add([float(i+1),2.],[200.,41.])
                observations.append(dict(sample(ts),aggregate=a.summary(),
                    resource_window=[60000,1000,20,110+i,1,2,3],
                    activity_window=[60000,1,2,0,0]+([1,1,2,2] if i!=3 else [])))
            with patch.object(sqm.os,'fsync') as sync:
                sqm.append_archive_batch(batched,observations)
                self.assertEqual(sync.call_count,2)
            for row in observations:
                sqm.append_archive(individual,row)
            self.assertEqual(sqm.archive_document(sqm.archive_path(batched,0),0),
                             sqm.archive_document(sqm.archive_path(individual,0),0))
            with self.assertRaises(ValueError):
                sqm.append_archive_batch(batched,[observations[0]]*(sqm.ARCHIVE_BATCH+1))

    def test_full_batch_crosses_midnight_and_keeps_each_minute(self):
        with tempfile.TemporaryDirectory() as state:
            a=sqm.HistoryAggregate()
            a.add([1.,2.],[200.,41.])
            rows=[dict(sample(86400+i*60),aggregate=a.summary()) for i in range(-15,15)]
            with patch.object(sqm.os,'fsync') as sync:
                sqm.append_archive_batch(state,rows)
                self.assertEqual(sync.call_count,4)
            for day in (0,1):
                tiers=sqm.archive_document(sqm.archive_path(state,day),day)['tiers']
                for items in tiers.values():
                    self.assertEqual(sum(r['aggregate']['samples'] for r in items),15)

    def test_archive_invalid_schema_and_deep_json_do_not_crash_overview(self):
        import overview
        with tempfile.TemporaryDirectory() as d:
            path=sqm.archive_path(d,0)
            for raw in (b'{"schema":true,"day":0,"tiers":{"900":[],"3600":[]}}',
                        b'{"schema":1,"schema":1,"day":0,"tiers":{"900":[],"3600":[]}}',
                        b'{"schema":1,"day":0,"tiers":{"900":[],"3600":[]},"x":NaN}',
                        b'['*1100+b'0'+b']'*1100):
                path.write_bytes(raw)
                path.chmod(0o600)
                with patch.object(sqm.time,'time',return_value=100.):
                    result=overview.overview(d,'day')
                self.assertFalse(result['history_available'])
                self.assertEqual(result['history'],[])


    def test_recent_history_rejects_ambiguous_json_and_preserves_raw_duplicate_timestamps(self):
        import overview
        with tempfile.TemporaryDirectory() as d:
            sqm.append_history(d,sample(1))
            sqm.append_history(d,dict(sample(1),traffic_mbps=[3,4]))
            sqm.append_history(d,sample(1.125))
            path=Path(d)/'history.jsonl'
            with path.open('ab') as stream:
                stream.write(b'{"updated_at":2,"updated_at":3}\n')
                stream.write(b'{"updated_at":4,"other":{"x":1,"x":2}}\n')
                stream.write(b'{"updated_at":5,"other":NaN}\n')
                stream.write(b'{"updated_at":6,"other":1e999}\n')
            rows=sqm.read_history(d,10)
            self.assertEqual([r['updated_at'] for r in rows],[1,1,1.125])
            self.assertEqual(rows[1]['traffic_mbps'],[3,4])
            projected=overview.overview(d)['history']
            self.assertEqual([r['updated_at'] for r in projected],[1,1.125])
            self.assertEqual(projected[0]['traffic_mbps'],[3,4])
            self.assertEqual(sqm.read_history(d,1)[0]['updated_at'],1.125)


    def test_archive_rejects_overflow_before_pruning_existing_days(self):
        with tempfile.TemporaryDirectory() as d,patch.object(sqm,'ARCHIVE_DAYS',2):
            a=sqm.HistoryAggregate()
            a.add([1.,2.],[200.,41.])
            for ts in (100,86500):
                sqm.append_archive(d,dict(sample(ts),aggregate=a.summary()))
            old=sqm.archive_path(d,0)
            original=old.read_bytes()
            with self.assertRaises(ValueError):
                sqm.append_archive(d,dict(sample(172900),aggregate=dict(a.summary(),
                    traffic_peak_mbps=[float('inf'),2.])))
            self.assertEqual(old.read_bytes(),original)
            self.assertFalse(sqm.archive_path(d,2).exists())
            sqm.append_archive(d,dict(sample(172900),aggregate=a.summary()))
            self.assertFalse(old.exists())
            self.assertTrue(sqm.archive_path(d,2).exists())

    def test_sparse_minute_preserves_zero_and_optional_projection(self):
        import overview
        data=sample(100)
        data.update(latency_windows={'rtt_p90_10s':0,'rtt_p90_30s':None},
                    raw_excess_rtt_ms=None,probe_stats={})
        minute=sqm.history_record(data)
        self.assertNotIn('raw_excess_rtt_ms',minute)
        self.assertNotIn('probe_stats',minute)
        self.assertEqual(minute['latency_windows'],{'rtt_p90_10s':0})
        self.assertEqual(overview.project(minute),overview.project(data))

    def test_compact_archive_preserves_dashboard_and_recent_identity(self):
        import overview
        with tempfile.TemporaryDirectory() as d:
            a=sqm.HistoryAggregate()
            a.add([1.,2.],[200.,41.])
            row=dict(sample(100),aggregate=a.summary(),raw_excess_rtt_ms=0.)
            sqm.append_archive(d,row)
            stored=sqm.read_archive(d,'day',now=101)[0]
            self.assertNotIn('version',stored)
            self.assertNotIn('excess_rtt_ms',stored)
            self.assertEqual(stored['raw_excess_rtt_ms'],0.)
            recent=sqm.history_record(row)
            self.assertEqual(recent['version'],sqm.VERSION)
            self.assertEqual(overview.project(stored),overview.project(dict(recent,bucket_start=0)))

    def test_archive_projects_one_sample_for_both_resolutions(self):
        with tempfile.TemporaryDirectory() as d:
            a=sqm.HistoryAggregate()
            a.add([1.,2.],[200.,41.])
            with patch.object(sqm,'history_record',wraps=sqm.history_record) as project:
                sqm.append_archive(d,dict(sample(100),aggregate=a.summary()))
                project.assert_called_once()
            doc=sqm.archive_document(sqm.archive_path(d,0),0)
            self.assertEqual(doc['tiers']['900'][0]['aggregate'],doc['tiers']['3600'][0]['aggregate'])
            path=sqm.archive_path(d,0)
            path.write_text('{"schema":1,"day":0,"tiers":{"900":[],"3600":[]},"x":1e999}')
            with self.assertRaises(ValueError):
                sqm.archive_document(path,0)
