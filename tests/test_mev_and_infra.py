"""
Tests for mev_observability and infra_automation modules.
Covers: tracing pipeline, latency profiler, anomaly detector,
runbook triggers, health aggregator, cost anomaly detection, drift detection.
"""
import pytest
import time
from mev_observability.tracing_pipeline import (
    SpanStatus, MEVOperationType, SpanEvent, Span, TraceContext,
    LatencyProfiler, AnomalyDetector, RunbookTrigger,
)
from infra_automation.health_cli import (
    HealthStatus, CostAnomalyType, ServiceHealth, InfrastructureReport,
    CostAnomalyDetector, CostDataPoint, DriftDetector, HealthAggregator,
)


# --- Span Tests ---

class TestSpan:
    def test_span_initial_status(self):
        span = Span(
            trace_id="trace-001", span_id="span-001",
            operation_name="bid_submission", start_time=time.time(),
        )
        assert span.status == SpanStatus.UNSET

    def test_span_duration_none_before_finish(self):
        span = Span(
            trace_id="trace-001", span_id="span-001",
            operation_name="bid_submission", start_time=time.time(),
        )
        assert span.duration_ms is None

    def test_span_duration_after_finish(self):
        start = time.time()
        span = Span(
            trace_id="trace-001", span_id="span-001",
            operation_name="bid_submission", start_time=start,
        )
        span.finish()
        assert span.duration_ms is not None
        assert span.duration_ms >= 0

    def test_span_finish_sets_ok_status(self):
        span = Span(
            trace_id="t1", span_id="s1", operation_name="test", start_time=time.time(),
        )
        span.finish(SpanStatus.OK)
        assert span.status == SpanStatus.OK

    def test_span_finish_with_error(self):
        span = Span(
            trace_id="t1", span_id="s1", operation_name="test", start_time=time.time(),
        )
        span.finish(error="connection timeout")
        assert span.status == SpanStatus.ERROR
        assert span.error_message == "connection timeout"

    def test_span_add_event(self):
        span = Span(
            trace_id="t1", span_id="s1", operation_name="test", start_time=time.time(),
        )
        event = span.add_event("relay_received", {"builder": "flashbots"})
        assert event.name == "relay_received"
        assert len(span.events) == 1

    def test_span_set_attribute(self):
        span = Span(
            trace_id="t1", span_id="s1", operation_name="test", start_time=time.time(),
        )
        span.set_attribute("block_number", 19_000_000)
        assert span.attributes["block_number"] == 19_000_000


# --- TraceContext Tests ---

class TestTraceContext:
    def test_start_span(self):
        ctx = TraceContext("trace-001")
        span = ctx.start_span("bid_submission", "span-001")
        assert span.trace_id == "trace-001"
        assert span.span_id == "span-001"

    def test_finish_span(self):
        ctx = TraceContext("trace-001")
        ctx.start_span("bid_submission", "span-001")
        finished = ctx.finish_span("span-001", SpanStatus.OK)
        assert finished is not None
        assert finished.status == SpanStatus.OK

    def test_get_span(self):
        ctx = TraceContext("trace-001")
        ctx.start_span("relay", "span-002")
        span = ctx.get_span("span-002")
        assert span is not None

    def test_get_nonexistent_span_returns_none(self):
        ctx = TraceContext("trace-001")
        assert ctx.get_span("nonexistent") is None

    def test_spans_list(self):
        ctx = TraceContext("trace-001")
        ctx.start_span("bid", "s1")
        ctx.start_span("relay", "s2")
        assert len(ctx.spans) == 2

    def test_total_duration_ms_none_when_no_finished(self):
        ctx = TraceContext("trace-001")
        ctx.start_span("bid", "s1")
        assert ctx.total_duration_ms is None

    def test_parent_span_id(self):
        ctx = TraceContext("trace-001")
        parent = ctx.start_span("parent_op", "s-parent")
        child = ctx.start_span("child_op", "s-child", parent_id="s-parent")
        assert child.parent_span_id == "s-parent"


# --- LatencyProfiler Tests ---

class TestLatencyProfiler:
    def test_record_samples(self):
        profiler = LatencyProfiler(MEVOperationType.BID_SUBMISSION)
        for v in [10.0, 20.0, 30.0]:
            profiler.record(v)
        assert profiler.mean() is not None

    def test_mean_calculation(self):
        profiler = LatencyProfiler(MEVOperationType.BUNDLE_RELAY)
        for v in [10.0, 20.0, 30.0]:
            profiler.record(v)
        assert abs(profiler.mean() - 20.0) < 0.001

    def test_percentile_p50(self):
        profiler = LatencyProfiler(MEVOperationType.BID_SUBMISSION)
        for v in [10.0, 20.0, 30.0, 40.0, 50.0]:
            profiler.record(v)
        p50 = profiler.percentile(50)
        assert p50 is not None

    def test_percentile_empty_returns_none(self):
        profiler = LatencyProfiler(MEVOperationType.BID_SUBMISSION)
        assert profiler.percentile(99) is None

    def test_negative_latency_raises(self):
        profiler = LatencyProfiler(MEVOperationType.BID_SUBMISSION)
        with pytest.raises(ValueError):
            profiler.record(-1.0)

    def test_invalid_percentile_raises(self):
        profiler = LatencyProfiler(MEVOperationType.BID_SUBMISSION)
        profiler.record(100.0)
        with pytest.raises(ValueError):
            profiler.percentile(0)

    def test_slo_compliance_fields(self):
        profiler = LatencyProfiler(MEVOperationType.BID_SUBMISSION)
        profiler.set_slo(p95_ms=100.0, p99_ms=200.0)
        for v in [50.0, 60.0, 70.0, 80.0, 90.0]:
            profiler.record(v)
        compliance = profiler.slo_compliance()
        assert "p95_ms" in compliance
        assert "p99_ms" in compliance

    def test_slo_pass_when_within_threshold(self):
        profiler = LatencyProfiler(MEVOperationType.BID_SUBMISSION)
        profiler.set_slo(p95_ms=200.0, p99_ms=500.0)
        for _ in range(100):
            profiler.record(50.0)
        compliance = profiler.slo_compliance()
        assert compliance["p99_slo_ok"] is True

    def test_slo_fail_when_exceeds_threshold(self):
        profiler = LatencyProfiler(MEVOperationType.BID_SUBMISSION)
        profiler.set_slo(p95_ms=100.0, p99_ms=200.0)
        for _ in range(100):
            profiler.record(300.0)
        compliance = profiler.slo_compliance()
        assert compliance["p99_slo_ok"] is False

    def test_clear_resets_samples(self):
        profiler = LatencyProfiler(MEVOperationType.BID_SUBMISSION)
        profiler.record(100.0)
        profiler.clear()
        assert profiler.mean() is None

    def test_set_slo_invalid_raises(self):
        profiler = LatencyProfiler(MEVOperationType.BID_SUBMISSION)
        with pytest.raises(ValueError):
            profiler.set_slo(p95_ms=0, p99_ms=100.0)

    def test_set_slo_p95_gt_p99_raises(self):
        profiler = LatencyProfiler(MEVOperationType.BID_SUBMISSION)
        with pytest.raises(ValueError):
            profiler.set_slo(p95_ms=500.0, p99_ms=100.0)


# --- AnomalyDetector Tests ---

class TestAnomalyDetector:
    def test_no_anomaly_insufficient_baseline(self):
        detector = AnomalyDetector(window_size=100)
        detector.add_baseline([100.0])
        assert detector.is_anomaly(200.0) is False

    def test_anomaly_detected_with_baseline(self):
        detector = AnomalyDetector(z_score_threshold=2.0)
        # Use varied baseline so stddev > 0
        baseline = [100.0 + (i % 5) for i in range(50)]
        detector.add_baseline(baseline)
        assert detector.is_anomaly(10000.0) is True

    def test_normal_value_not_anomaly(self):
        detector = AnomalyDetector(z_score_threshold=3.0)
        baseline = [100.0 + i for i in range(50)]
        detector.add_baseline(baseline)
        assert detector.is_anomaly(125.0) is False

    def test_z_score_none_with_short_baseline(self):
        detector = AnomalyDetector()
        detector.add_baseline([100.0])
        assert detector.z_score(200.0) is None

    def test_z_score_calculated(self):
        detector = AnomalyDetector()
        # Use varied baseline so stddev > 0
        detector.add_baseline([100.0 + (i % 5) for i in range(50)])
        zscore = detector.z_score(100.0)
        assert zscore is not None

    def test_detect_batch_returns_all_results(self):
        detector = AnomalyDetector()
        values = [10.0, 20.0, 30.0]
        results = detector.detect_batch(values)
        assert len(results) == 3

    def test_invalid_window_size_raises(self):
        with pytest.raises(ValueError):
            AnomalyDetector(window_size=0)

    def test_invalid_z_score_threshold_raises(self):
        with pytest.raises(ValueError):
            AnomalyDetector(z_score_threshold=0)


# --- RunbookTrigger Tests ---

class TestRunbookTrigger:
    def test_register_and_fire(self):
        trigger = RunbookTrigger()
        trigger.register("high_block_lag", lambda ctx: "paged_oncall")
        result = trigger.fire("high_block_lag", {"node": "n1", "lag": 100})
        assert result == "paged_oncall"

    def test_fire_unregistered_returns_none(self):
        trigger = RunbookTrigger()
        result = trigger.fire("unknown_event", {})
        assert result is None

    def test_fire_adds_to_history(self):
        trigger = RunbookTrigger()
        trigger.register("slo_breach", lambda ctx: "escalated")
        trigger.fire("slo_breach", {"service": "builder"})
        history = trigger.get_history("slo_breach")
        assert len(history) == 1

    def test_get_all_history(self):
        trigger = RunbookTrigger()
        trigger.register("evt1", lambda ctx: None)
        trigger.register("evt2", lambda ctx: None)
        trigger.fire("evt1", {})
        trigger.fire("evt2", {})
        assert len(trigger.get_history()) == 2

    def test_registered_events(self):
        trigger = RunbookTrigger()
        trigger.register("high_latency", lambda ctx: None)
        assert "high_latency" in trigger.registered_events


# --- ServiceHealth and InfrastructureReport Tests ---

class TestInfrastructureReport:
    def test_empty_report_unknown_status(self):
        report = InfrastructureReport(report_id="r1", generated_at=time.time())
        assert report.overall_status == HealthStatus.UNKNOWN

    def test_all_healthy_services(self):
        report = InfrastructureReport(report_id="r1", generated_at=time.time())
        report.add_service(ServiceHealth("svc1", HealthStatus.HEALTHY))
        report.add_service(ServiceHealth("svc2", HealthStatus.HEALTHY))
        assert report.overall_status == HealthStatus.HEALTHY

    def test_one_critical_makes_overall_critical(self):
        report = InfrastructureReport(report_id="r1", generated_at=time.time())
        report.add_service(ServiceHealth("svc1", HealthStatus.HEALTHY))
        report.add_service(ServiceHealth("svc2", HealthStatus.CRITICAL))
        assert report.overall_status == HealthStatus.CRITICAL

    def test_degraded_status(self):
        report = InfrastructureReport(report_id="r1", generated_at=time.time())
        report.add_service(ServiceHealth("svc1", HealthStatus.HEALTHY))
        report.add_service(ServiceHealth("svc2", HealthStatus.DEGRADED))
        assert report.overall_status == HealthStatus.DEGRADED

    def test_healthy_count(self):
        report = InfrastructureReport(report_id="r1", generated_at=time.time())
        report.add_service(ServiceHealth("svc1", HealthStatus.HEALTHY))
        report.add_service(ServiceHealth("svc2", HealthStatus.CRITICAL))
        assert report.healthy_count == 1
        assert report.unhealthy_count == 1

    def test_health_percentage(self):
        report = InfrastructureReport(report_id="r1", generated_at=time.time())
        report.add_service(ServiceHealth("svc1", HealthStatus.HEALTHY))
        report.add_service(ServiceHealth("svc2", HealthStatus.HEALTHY))
        report.add_service(ServiceHealth("svc3", HealthStatus.CRITICAL))
        assert abs(report.health_percentage - 66.67) < 0.1


# --- CostAnomalyDetector Tests ---

class TestCostAnomalyDetector:
    def test_detect_spike(self):
        detector = CostAnomalyDetector(spike_threshold_percent=50.0)
        detector.add_data_point(CostDataPoint("ec2", 1000.0, 1000.0))
        detector.add_data_point(CostDataPoint("ec2", 2000.0, 2000.0))
        anomalies = detector.detect_spikes("ec2")
        assert len(anomalies) > 0
        assert anomalies[0]["type"] == CostAnomalyType.SPIKE.value

    def test_no_spike_within_threshold(self):
        detector = CostAnomalyDetector(spike_threshold_percent=50.0)
        detector.add_data_point(CostDataPoint("ec2", 1000.0, 1000.0))
        detector.add_data_point(CostDataPoint("ec2", 1100.0, 2000.0))
        anomalies = detector.detect_spikes("ec2")
        assert len(anomalies) == 0

    def test_budget_breach_detected(self):
        detector = CostAnomalyDetector(budget_limit_usd=1000.0)
        breaches = detector.check_budget({"ec2": 600.0, "rds": 600.0})
        assert len(breaches) > 0

    def test_no_budget_breach(self):
        detector = CostAnomalyDetector(budget_limit_usd=5000.0)
        breaches = detector.check_budget({"ec2": 1000.0, "rds": 500.0})
        assert len(breaches) == 0

    def test_top_services_by_cost(self):
        detector = CostAnomalyDetector()
        for service, cost in [("ec2", 500.0), ("rds", 300.0), ("s3", 100.0)]:
            detector.add_data_point(CostDataPoint(service, cost, time.time()))
        top = detector.top_services_by_cost(n=2)
        assert len(top) == 2
        assert top[0]["service"] == "ec2"

    def test_invalid_spike_threshold_raises(self):
        with pytest.raises(ValueError):
            CostAnomalyDetector(spike_threshold_percent=0)

    def test_invalid_budget_raises(self):
        with pytest.raises(ValueError):
            CostAnomalyDetector(budget_limit_usd=-1.0)


# --- DriftDetector Tests ---

class TestDriftDetector:
    def test_no_drift_when_states_match(self):
        detector = DriftDetector()
        config = {"instance_type": "c5.2xlarge", "count": 3}
        detector.set_desired("eks_node_group.workers", config)
        detector.set_actual("eks_node_group.workers", config)
        assert detector.has_drift() is False

    def test_drift_detected_missing_resource(self):
        detector = DriftDetector()
        detector.set_desired("aws_s3_bucket.logs", {"region": "eu-west-1"})
        drifts = detector.detect_drift()
        assert any(d["drift_type"] == "missing" for d in drifts)

    def test_drift_detected_extra_resource(self):
        detector = DriftDetector()
        detector.set_actual("aws_s3_bucket.unexpected", {"region": "us-east-1"})
        drifts = detector.detect_drift()
        assert any(d["drift_type"] == "extra" for d in drifts)

    def test_drift_detected_modified_resource(self):
        detector = DriftDetector()
        detector.set_desired("eks.cluster", {"version": "1.28"})
        detector.set_actual("eks.cluster", {"version": "1.27"})
        drifts = detector.detect_drift()
        assert any(d["drift_type"] == "modified" for d in drifts)

    def test_drift_count(self):
        detector = DriftDetector()
        detector.set_desired("res_a", {"val": 1})
        detector.set_desired("res_b", {"val": 2})
        assert detector.drift_count() == 2

    def test_clear_resets_state(self):
        detector = DriftDetector()
        detector.set_desired("res_a", {"val": 1})
        detector.clear()
        assert detector.drift_count() == 0


# --- HealthAggregator Tests ---

class TestHealthAggregator:
    def test_aggregate_all_healthy(self):
        agg = HealthAggregator()
        health_data = {"svc1": HealthStatus.HEALTHY, "svc2": HealthStatus.HEALTHY}
        assert agg.aggregate(health_data) == HealthStatus.HEALTHY

    def test_aggregate_with_critical(self):
        agg = HealthAggregator()
        health_data = {"svc1": HealthStatus.HEALTHY, "svc2": HealthStatus.CRITICAL}
        assert agg.aggregate(health_data) == HealthStatus.CRITICAL

    def test_aggregate_empty_returns_unknown(self):
        agg = HealthAggregator()
        assert agg.aggregate({}) == HealthStatus.UNKNOWN

    def test_generate_report(self):
        agg = HealthAggregator()
        services = [
            ServiceHealth("builder", HealthStatus.HEALTHY),
            ServiceHealth("relay", HealthStatus.HEALTHY),
        ]
        report = agg.generate_report(services)
        assert report.overall_status == HealthStatus.HEALTHY
        assert report.healthy_count == 2
        assert len(report.summary) > 0
