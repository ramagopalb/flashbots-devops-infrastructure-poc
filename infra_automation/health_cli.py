"""
health_cli.py — Infrastructure health CLI for on-call engineers.

Provides infrastructure health aggregation, cost anomaly detection,
configuration drift detection and remediation tooling.
"""
from dataclasses import dataclass, field
from typing import List, Dict, Optional, Any
from enum import Enum
import time


class HealthStatus(Enum):
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    CRITICAL = "critical"
    UNKNOWN = "unknown"


class CostAnomalyType(Enum):
    SPIKE = "spike"
    SUSTAINED_HIGH = "sustained_high"
    UNEXPECTED_SERVICE = "unexpected_service"
    BUDGET_BREACH = "budget_breach"


@dataclass
class ServiceHealth:
    service_name: str
    status: HealthStatus
    check_time: float = field(default_factory=time.time)
    details: Dict[str, Any] = field(default_factory=dict)
    latency_ms: Optional[float] = None
    error_rate: Optional[float] = None

    @property
    def is_healthy(self) -> bool:
        return self.status == HealthStatus.HEALTHY


@dataclass
class InfrastructureReport:
    report_id: str
    generated_at: float
    services: List[ServiceHealth] = field(default_factory=list)
    overall_status: HealthStatus = HealthStatus.UNKNOWN
    summary: str = ""

    def add_service(self, service: ServiceHealth) -> None:
        self.services.append(service)
        self._recalculate_overall()

    def _recalculate_overall(self) -> None:
        if not self.services:
            self.overall_status = HealthStatus.UNKNOWN
            return
        statuses = [s.status for s in self.services]
        if HealthStatus.CRITICAL in statuses:
            self.overall_status = HealthStatus.CRITICAL
        elif HealthStatus.DEGRADED in statuses:
            self.overall_status = HealthStatus.DEGRADED
        elif all(s == HealthStatus.HEALTHY for s in statuses):
            self.overall_status = HealthStatus.HEALTHY
        else:
            self.overall_status = HealthStatus.UNKNOWN

    @property
    def healthy_count(self) -> int:
        return sum(1 for s in self.services if s.is_healthy)

    @property
    def unhealthy_count(self) -> int:
        return len(self.services) - self.healthy_count

    @property
    def health_percentage(self) -> float:
        if not self.services:
            return 0.0
        return (self.healthy_count / len(self.services)) * 100


@dataclass
class CostDataPoint:
    service: str
    cost_usd: float
    timestamp: float
    region: str = ""
    tags: Dict[str, str] = field(default_factory=dict)


class CostAnomalyDetector:
    """Detect cost anomalies across infrastructure services."""

    def __init__(self, spike_threshold_percent: float = 50.0,
                 budget_limit_usd: float = 10000.0):
        if spike_threshold_percent <= 0:
            raise ValueError("spike_threshold_percent must be positive")
        if budget_limit_usd <= 0:
            raise ValueError("budget_limit_usd must be positive")
        self.spike_threshold_percent = spike_threshold_percent
        self.budget_limit_usd = budget_limit_usd
        self._history: List[CostDataPoint] = []

    def add_data_point(self, point: CostDataPoint) -> None:
        self._history.append(point)

    def detect_spikes(self, service: str) -> List[Dict]:
        service_points = sorted(
            [p for p in self._history if p.service == service],
            key=lambda x: x.timestamp
        )
        if len(service_points) < 2:
            return []
        anomalies = []
        for i in range(1, len(service_points)):
            prev = service_points[i - 1]
            curr = service_points[i]
            if prev.cost_usd == 0:
                continue
            change_pct = ((curr.cost_usd - prev.cost_usd) / prev.cost_usd) * 100
            if change_pct >= self.spike_threshold_percent:
                anomalies.append({
                    "type": CostAnomalyType.SPIKE.value,
                    "service": service,
                    "previous_cost": prev.cost_usd,
                    "current_cost": curr.cost_usd,
                    "change_percent": change_pct,
                    "timestamp": curr.timestamp,
                })
        return anomalies

    def check_budget(self, period_costs: Dict[str, float]) -> List[Dict]:
        total = sum(period_costs.values())
        breaches = []
        if total > self.budget_limit_usd:
            breaches.append({
                "type": CostAnomalyType.BUDGET_BREACH.value,
                "total_cost": total,
                "budget_limit": self.budget_limit_usd,
                "overage": total - self.budget_limit_usd,
            })
        return breaches

    def top_services_by_cost(self, n: int = 5) -> List[Dict]:
        service_totals: Dict[str, float] = {}
        for point in self._history:
            service_totals[point.service] = service_totals.get(point.service, 0) + point.cost_usd
        sorted_services = sorted(service_totals.items(), key=lambda x: x[1], reverse=True)
        return [{"service": s, "total_cost": c} for s, c in sorted_services[:n]]


class DriftDetector:
    """Detect configuration drift between desired and actual infrastructure state."""

    def __init__(self):
        self._desired_state: Dict[str, Any] = {}
        self._actual_state: Dict[str, Any] = {}

    def set_desired(self, resource_id: str, config: Dict) -> None:
        self._desired_state[resource_id] = config

    def set_actual(self, resource_id: str, config: Dict) -> None:
        self._actual_state[resource_id] = config

    def detect_drift(self) -> List[Dict]:
        drifts = []
        all_resources = set(self._desired_state.keys()) | set(self._actual_state.keys())

        for resource_id in all_resources:
            desired = self._desired_state.get(resource_id)
            actual = self._actual_state.get(resource_id)

            if desired is None:
                drifts.append({
                    "resource": resource_id,
                    "drift_type": "extra",
                    "message": "Resource exists in actual state but not desired",
                })
            elif actual is None:
                drifts.append({
                    "resource": resource_id,
                    "drift_type": "missing",
                    "message": "Resource exists in desired state but not actual",
                })
            elif desired != actual:
                changed_keys = [
                    k for k in set(desired.keys()) | set(actual.keys())
                    if desired.get(k) != actual.get(k)
                ]
                drifts.append({
                    "resource": resource_id,
                    "drift_type": "modified",
                    "changed_keys": changed_keys,
                    "message": f"Configuration differs in {len(changed_keys)} field(s)",
                })

        return drifts

    def has_drift(self) -> bool:
        return len(self.detect_drift()) > 0

    def drift_count(self) -> int:
        return len(self.detect_drift())

    def clear(self) -> None:
        self._desired_state.clear()
        self._actual_state.clear()


class HealthAggregator:
    """Aggregate health status from multiple infrastructure components."""

    def __init__(self):
        self._collectors: Dict[str, Any] = {}

    def register_collector(self, name: str, collector: Any) -> None:
        self._collectors[name] = collector

    def aggregate(self, health_data: Dict[str, HealthStatus]) -> HealthStatus:
        if not health_data:
            return HealthStatus.UNKNOWN
        statuses = list(health_data.values())
        if HealthStatus.CRITICAL in statuses:
            return HealthStatus.CRITICAL
        if HealthStatus.DEGRADED in statuses:
            return HealthStatus.DEGRADED
        if all(s == HealthStatus.HEALTHY for s in statuses):
            return HealthStatus.HEALTHY
        return HealthStatus.UNKNOWN

    def generate_report(self, services: List[ServiceHealth]) -> InfrastructureReport:
        import uuid
        report = InfrastructureReport(
            report_id=str(id(services)),
            generated_at=time.time(),
        )
        for service in services:
            report.add_service(service)
        counts = {
            "healthy": report.healthy_count,
            "unhealthy": report.unhealthy_count,
            "total": len(services),
        }
        report.summary = (
            f"Infrastructure health: {report.overall_status.value.upper()} | "
            f"{counts['healthy']}/{counts['total']} services healthy"
        )
        return report
