"""
tracing_pipeline.py — MEV infrastructure distributed tracing pipeline.

Provides OpenTelemetry-compatible span management, latency profiling
for block builder operations (bid submission, bundle relay, block propagation),
and anomaly detection with automated runbook triggers.
"""
from dataclasses import dataclass, field
from typing import List, Optional, Dict, Any, Callable
from enum import Enum
import time
import statistics


class SpanStatus(Enum):
    UNSET = "unset"
    OK = "ok"
    ERROR = "error"


class MEVOperationType(Enum):
    BID_SUBMISSION = "bid_submission"
    BUNDLE_RELAY = "bundle_relay"
    BLOCK_PROPAGATION = "block_propagation"
    SLOT_AUCTION = "slot_auction"
    PAYLOAD_DELIVERY = "payload_delivery"
    SIMULATION = "simulation"


@dataclass
class SpanEvent:
    name: str
    timestamp: float
    attributes: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Span:
    trace_id: str
    span_id: str
    operation_name: str
    start_time: float
    end_time: Optional[float] = None
    status: SpanStatus = SpanStatus.UNSET
    attributes: Dict[str, Any] = field(default_factory=dict)
    events: List[SpanEvent] = field(default_factory=list)
    parent_span_id: Optional[str] = None
    error_message: Optional[str] = None

    @property
    def duration_ms(self) -> Optional[float]:
        if self.end_time is None:
            return None
        return (self.end_time - self.start_time) * 1000

    def finish(self, status: SpanStatus = SpanStatus.OK,
               error: Optional[str] = None) -> None:
        self.end_time = time.time()
        self.status = status
        if error:
            self.error_message = error
            self.status = SpanStatus.ERROR

    def add_event(self, name: str, attributes: Optional[Dict] = None) -> SpanEvent:
        event = SpanEvent(
            name=name,
            timestamp=time.time(),
            attributes=attributes or {},
        )
        self.events.append(event)
        return event

    def set_attribute(self, key: str, value: Any) -> None:
        self.attributes[key] = value


class TraceContext:
    """Manages trace context for distributed request tracking."""

    def __init__(self, trace_id: str):
        self.trace_id = trace_id
        self._spans: List[Span] = []
        self._active_span: Optional[Span] = None

    def start_span(self, operation_name: str, span_id: str,
                   parent_id: Optional[str] = None) -> Span:
        span = Span(
            trace_id=self.trace_id,
            span_id=span_id,
            operation_name=operation_name,
            start_time=time.time(),
            parent_span_id=parent_id,
        )
        self._spans.append(span)
        self._active_span = span
        return span

    def finish_span(self, span_id: str, status: SpanStatus = SpanStatus.OK,
                    error: Optional[str] = None) -> Optional[Span]:
        for span in self._spans:
            if span.span_id == span_id:
                span.finish(status, error)
                return span
        return None

    def get_span(self, span_id: str) -> Optional[Span]:
        for span in self._spans:
            if span.span_id == span_id:
                return span
        return None

    @property
    def spans(self) -> List[Span]:
        return list(self._spans)

    @property
    def total_duration_ms(self) -> Optional[float]:
        finished = [s for s in self._spans if s.end_time is not None]
        if not finished:
            return None
        start = min(s.start_time for s in finished)
        end = max(s.end_time for s in finished)
        return (end - start) * 1000


class LatencyProfiler:
    """Profile latency for MEV block builder operations."""

    def __init__(self, operation_type: MEVOperationType):
        self.operation_type = operation_type
        self._samples: List[float] = []
        self._slo_p99_ms: float = 500.0
        self._slo_p95_ms: float = 200.0

    def set_slo(self, p95_ms: float, p99_ms: float) -> None:
        if p95_ms <= 0 or p99_ms <= 0:
            raise ValueError("SLO thresholds must be positive")
        if p95_ms > p99_ms:
            raise ValueError("p95 SLO cannot exceed p99 SLO")
        self._slo_p95_ms = p95_ms
        self._slo_p99_ms = p99_ms

    def record(self, latency_ms: float) -> None:
        if latency_ms < 0:
            raise ValueError(f"Latency cannot be negative: {latency_ms}")
        self._samples.append(latency_ms)

    def percentile(self, p: float) -> Optional[float]:
        if not self._samples:
            return None
        if not 0 < p <= 100:
            raise ValueError(f"Percentile must be between 0 and 100, got {p}")
        sorted_samples = sorted(self._samples)
        idx = int((p / 100) * len(sorted_samples))
        idx = min(idx, len(sorted_samples) - 1)
        return sorted_samples[idx]

    def mean(self) -> Optional[float]:
        if not self._samples:
            return None
        return statistics.mean(self._samples)

    def stddev(self) -> Optional[float]:
        if len(self._samples) < 2:
            return None
        return statistics.stdev(self._samples)

    def slo_compliance(self) -> Dict[str, Any]:
        p95 = self.percentile(95)
        p99 = self.percentile(99)
        return {
            "operation": self.operation_type.value,
            "sample_count": len(self._samples),
            "p95_ms": p95,
            "p99_ms": p99,
            "p95_slo_ok": (p95 <= self._slo_p95_ms) if p95 is not None else None,
            "p99_slo_ok": (p99 <= self._slo_p99_ms) if p99 is not None else None,
            "p95_slo_threshold_ms": self._slo_p95_ms,
            "p99_slo_threshold_ms": self._slo_p99_ms,
        }

    def clear(self) -> None:
        self._samples = []


class AnomalyDetector:
    """Statistical anomaly detection for MEV infrastructure metrics."""

    def __init__(self, window_size: int = 100, z_score_threshold: float = 3.0):
        if window_size <= 0:
            raise ValueError("window_size must be positive")
        if z_score_threshold <= 0:
            raise ValueError("z_score_threshold must be positive")
        self.window_size = window_size
        self.z_score_threshold = z_score_threshold
        self._baseline: List[float] = []

    def add_baseline(self, values: List[float]) -> None:
        self._baseline.extend(values)
        if len(self._baseline) > self.window_size:
            self._baseline = self._baseline[-self.window_size:]

    def is_anomaly(self, value: float) -> bool:
        if len(self._baseline) < 2:
            return False
        mean = statistics.mean(self._baseline)
        stddev = statistics.stdev(self._baseline)
        if stddev == 0:
            return False
        z_score = abs(value - mean) / stddev
        return z_score > self.z_score_threshold

    def z_score(self, value: float) -> Optional[float]:
        if len(self._baseline) < 2:
            return None
        mean = statistics.mean(self._baseline)
        stddev = statistics.stdev(self._baseline)
        if stddev == 0:
            return None
        return (value - mean) / stddev

    def detect_batch(self, values: List[float]) -> List[Dict]:
        results = []
        for val in values:
            zscore = self.z_score(val)
            results.append({
                "value": val,
                "z_score": zscore,
                "is_anomaly": self.is_anomaly(val),
            })
        return results


class RunbookTrigger:
    """Automated runbook trigger for MEV infrastructure incidents."""

    def __init__(self):
        self._triggers: Dict[str, Callable] = {}
        self._trigger_history: List[Dict] = []

    def register(self, event_type: str, handler: Callable) -> None:
        self._triggers[event_type] = handler

    def fire(self, event_type: str, context: Dict) -> Optional[Any]:
        if event_type not in self._triggers:
            return None
        handler = self._triggers[event_type]
        result = handler(context)
        self._trigger_history.append({
            "event_type": event_type,
            "context": context,
            "result": result,
            "timestamp": time.time(),
        })
        return result

    def get_history(self, event_type: Optional[str] = None) -> List[Dict]:
        if event_type is None:
            return list(self._trigger_history)
        return [e for e in self._trigger_history if e["event_type"] == event_type]

    @property
    def registered_events(self) -> List[str]:
        return list(self._triggers.keys())
