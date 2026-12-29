"""合成 Prometheus 文本。确保慢段统计只报告白名单总数，不包含标签及重启前的横跨数据。"""
import io
import json
from contextlib import redirect_stdout
import unittest
from unittest.mock import patch

import edge_metrics as metrics


HEADER="""# HELP test arbitrary
process_start_time_seconds 42
process_cpu_time_ns_total 1e9
jvm_compilation_time_ms_total 120.0
jvm_gc_pause_seconds_sum{cause="test with spaces"} 0.04
jvm_gc_pause_seconds_sum{cause="other"} 0.02
"""


class EdgeMetrics(unittest.TestCase):
    def test_acquire_error_excludes_success_and_other_pools(self):
        timer="reactor_netty_connection_provider_pending_connections_time_seconds"
        sample=metrics.parse(HEADER+f"""
{timer}_count{{name="other",status="ERROR"}} 2
{timer}_count{{name="identity",status="ERROR"}} 1
{timer}_sum{{name="identity",status="ERROR"}} 0.25
{timer}_count{{name="identity",status="SUCCESS"}} 3
{timer}_sum{{name="identity",status="SUCCESS"}} 0.03
""")
        self.assertEqual(sample["identity_queue_count"],4)
        self.assertEqual(sample["identity_queue_error_count"],1)
        self.assertEqual(sample["identity_queue_error_ms"],250)
        self.assertEqual(metrics.delta(metrics.parse(HEADER),sample)["identity_queue_success_avg_ms"],10)

    def test_units_aggregation_and_allowlist(self):
        start=metrics.parse(HEADER)
        self.assertEqual(start["cpu_ms"],1000)
        self.assertEqual(start["gc_ms"],60)
        after=metrics.parse(HEADER+"""
http_server_requests_seconds_sum{uri="/admin/v1/identity",status="403"} 0.02
http_server_requests_seconds_count{uri="/admin/v1/identity",status="403"} 1
http_server_requests_seconds_sum{uri="/admin/v1/identity",status="200"} 0.04
http_server_requests_seconds_count{uri="/admin/v1/identity",status="200"} 3
http_server_requests_seconds_sum{uri="/admin/v1/projects/{p}",label="private"} 0.2
http_server_requests_seconds_count{uri="/admin/v1/projects/{p}",label="private"} 2
http_server_requests_seconds_sum{uri="/actuator/prometheus"} 60
nexus_identity_verification_seconds_sum 0.416
nexus_identity_verification_seconds_count 4
reactor_netty_connection_provider_pending_connections_time_seconds_count{name="other"} 10
reactor_netty_connection_provider_pending_connections_time_seconds_count{name="identity",status="SUCCESS"} 3
reactor_netty_connection_provider_pending_connections_time_seconds_sum{name="identity",status="SUCCESS"} 0.3
nexus_identity_queue_timeouts_total 0
unknown{label="private"} 10
""")
        report=metrics.delta(start,after)
        self.assertEqual(report["identity_avg_ms"],15)
        self.assertEqual(report["reports_avg_ms"],100)
        self.assertEqual(report["verification_avg_ms"],104)
        self.assertEqual(report["identity_queue_avg_ms"],100)
        self.assertEqual(report["queue_timeouts"],0)
        self.assertNotIn("private",str(report))
        self.assertNotIn("jvm_start",report)

    def test_scheduling_and_rejections(self):
        after=metrics.parse(HEADER+"""
nexus_maintenance_delay_seconds_count{task="usage"} 2
nexus_maintenance_delay_seconds_sum{task="usage"} 0.2
http_server_requests_seconds_count{uri="/admin/v1/identity",status="503"} 3
http_server_requests_seconds_sum{uri="/admin/v1/identity",status="503"} 3
http_server_requests_seconds_count{uri="/admin/v1/projects/{p}",status="429"} 7
http_server_requests_seconds_sum{uri="/admin/v1/projects/{p}",status="429"} 2
""")
        report=metrics.delta(metrics.parse(HEADER),after)
        self.assertEqual(report["scheduler_delay_avg_ms"],100)
        self.assertEqual(report["identity_errors"],3)
        self.assertEqual(report["reports_limited"],7)

    def test_missing_counter_restart_and_invalid_data(self):
        for raw in ("",HEADER.replace("120.0","NaN"),HEADER.replace("1e9","-2")):
            self.assertRaises(ValueError,metrics.parse,raw)
        before=metrics.parse(HEADER)
        for after in (dict(before,jvm_start=43),dict(before,jit_ms=119),dict(before,pool_hold_count=1),
                      dict(before,forward_ms=60),{k:v for k,v in before.items() if k!="gc_ms"}):
            self.assertRaises(RuntimeError,metrics.delta,before,after)

    def test_proxy_errors_and_high_water_marks(self):
        cols=metrics.PROXY_COUNTERS+metrics.PROXY_MAXIMA
        header="# pxname,svname,"+",".join(cols)+",private\n"
        backend="console_reads,BACKEND,"+",".join("1" for _ in cols)+",private\n"
        before=metrics.proxy_metrics(header+backend+backend.replace("BACKEND","first"))
        report=metrics.proxy_delta(before,dict(before,qmax=6,hrsp_5xx=3))
        self.assertEqual(report["increments"]["hrsp_5xx"],2)
        self.assertEqual(report["since_start"]["qmax"],6)
        self.assertNotIn("private",str(report))
        for invalid in ("",backend*2,backend.replace(",1,",",-1,",1),backend.replace(",1,",",,",1)):
            self.assertRaises(ValueError,metrics.proxy_metrics,header+invalid)
        self.assertRaises(RuntimeError,metrics.proxy_delta,before,dict(before,stot=0))

    def test_end_of_level_and_four_round_segments(self):
        frames=[{port:dict(metrics.parse(HEADER),cpu_ms=i*12) for port in metrics.PORTS} for i in range(5)]
        for frame in frames:
            for port in metrics.PROXIES:
                frame[port]=dict.fromkeys(metrics.PROXY_COUNTERS+metrics.PROXY_MAXIMA,0)
        with patch.object(metrics,"snapshot",side_effect=frames) as read,redirect_stdout(io.StringIO()) as lines:
            observe=metrics.PhaseMetrics()
            for n in (50,500):
                for i in range(1,10):observe(n,i,9)
            self.assertEqual(read.call_count,5)
        with patch.object(metrics,"snapshot",side_effect=frames),redirect_stdout(io.StringIO()) as log:
            observe=metrics.PhaseMetrics(each=True,profile="C1",connections=24)
            for i in (1,2):observe(500,i,8)
        ctx=[json.loads(line.split(" ",3)[3])["context"] for line in log.getvalue().splitlines()]
        self.assertEqual([r["round"] for r in ctx],[1,2])
        self.assertEqual(ctx[0]["runId"],ctx[1]["runId"])
        self.assertEqual((ctx[0]["connections"],ctx[0]["profile"]),(24,"C1"))
        rows=[line.split(" ",3) for line in lines.getvalue().splitlines()]
        self.assertEqual([(int(n),int(i)) for _,n,i,_ in rows],[(50,9),(500,4),(500,8),(500,9)])
        for *_,raw in rows:
            self.assertEqual(json.loads(raw)["19134"]["cpu_ms"],12)


if __name__=="__main__":
    unittest.main()
