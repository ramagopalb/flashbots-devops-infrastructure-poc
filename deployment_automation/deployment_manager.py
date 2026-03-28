"""
deployment_manager.py — High-availability deployment automation.

Manages zero-downtime rolling updates, health validation, and
automatic rollback for Kubernetes and bare-metal environments.
"""
from dataclasses import dataclass, field
from typing import List, Optional, Dict, Callable
from enum import Enum
import time


class DeploymentStrategy(Enum):
    ROLLING = "rolling"
    BLUE_GREEN = "blue_green"
    CANARY = "canary"
    RECREATE = "recreate"


class DeploymentStatus(Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    ROLLED_BACK = "rolled_back"
    PAUSED = "paused"


class RollbackReason(Enum):
    HEALTH_CHECK_FAILED = "health_check_failed"
    TIMEOUT = "timeout"
    ERROR_RATE_EXCEEDED = "error_rate_exceeded"
    MANUAL = "manual"
    SLO_BREACH = "slo_breach"


@dataclass
class DeploymentConfig:
    name: str
    namespace: str
    image: str
    replicas: int
    strategy: DeploymentStrategy = DeploymentStrategy.ROLLING
    max_surge: int = 1
    max_unavailable: int = 0
    health_check_timeout_seconds: int = 120
    rollback_on_failure: bool = True
    canary_weight: int = 10
    labels: Dict[str, str] = field(default_factory=dict)
    annotations: Dict[str, str] = field(default_factory=dict)


@dataclass
class DeploymentResult:
    name: str
    status: DeploymentStatus
    start_time: float
    end_time: Optional[float] = None
    rollback_reason: Optional[RollbackReason] = None
    error_message: Optional[str] = None
    steps_completed: int = 0
    total_steps: int = 0

    @property
    def duration_seconds(self) -> Optional[float]:
        if self.end_time is None:
            return None
        return self.end_time - self.start_time

    @property
    def success(self) -> bool:
        return self.status == DeploymentStatus.SUCCEEDED


@dataclass
class HealthCheckResult:
    healthy: bool
    checks_passed: int
    checks_failed: int
    details: Dict[str, bool] = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)

    @property
    def pass_rate(self) -> float:
        total = self.checks_passed + self.checks_failed
        if total == 0:
            return 0.0
        return self.checks_passed / total


class RollingUpdatePlanner:
    """Plan rolling update steps for a deployment."""

    def __init__(self, config: DeploymentConfig):
        self.config = config

    def plan_steps(self) -> List[Dict]:
        steps = []
        total = self.config.replicas
        max_surge = self.config.max_surge
        max_unavailable = self.config.max_unavailable
        batch_size = max(1, min(max_surge, total))

        remaining = total
        step_num = 1
        while remaining > 0:
            current_batch = min(batch_size, remaining)
            steps.append({
                "step": step_num,
                "action": "update",
                "replicas": current_batch,
                "max_unavailable": max_unavailable,
                "description": f"Update {current_batch} replica(s) — step {step_num}",
            })
            remaining -= current_batch
            step_num += 1

        return steps

    def estimate_duration_seconds(self) -> int:
        steps = self.plan_steps()
        # Assume 30s per step for health checks
        return len(steps) * 30


class CanaryAnalyzer:
    """Analyze canary deployment metrics to determine promotion/rollback."""

    def __init__(self, error_threshold: float = 0.01, latency_threshold_ms: float = 500.0):
        if not 0 <= error_threshold <= 1:
            raise ValueError("error_threshold must be between 0 and 1")
        self.error_threshold = error_threshold
        self.latency_threshold_ms = latency_threshold_ms

    def analyze(self, canary_metrics: Dict) -> Dict:
        error_rate = canary_metrics.get("error_rate", 0.0)
        p99_latency_ms = canary_metrics.get("p99_latency_ms", 0.0)
        request_count = canary_metrics.get("request_count", 0)

        error_ok = error_rate <= self.error_threshold
        latency_ok = p99_latency_ms <= self.latency_threshold_ms
        sufficient_traffic = request_count >= 100

        recommendation = "promote" if (error_ok and latency_ok and sufficient_traffic) else "rollback"
        return {
            "recommendation": recommendation,
            "error_rate": error_rate,
            "error_rate_ok": error_ok,
            "p99_latency_ms": p99_latency_ms,
            "latency_ok": latency_ok,
            "request_count": request_count,
            "sufficient_traffic": sufficient_traffic,
            "reasons": [
                *(["error_rate_exceeded"] if not error_ok else []),
                *(["latency_exceeded"] if not latency_ok else []),
                *(["insufficient_traffic"] if not sufficient_traffic else []),
            ],
        }


class DeploymentValidator:
    """Validate deployment configurations before execution."""

    VALID_IMAGE_PATTERN_PARTS = (":", "/")
    MAX_REPLICAS = 1000
    VALID_NAMESPACES_PATTERN = r"^[a-z0-9][a-z0-9\-]*[a-z0-9]$"

    def validate(self, config: DeploymentConfig) -> List[str]:
        errors = []

        if not config.name:
            errors.append("Deployment name cannot be empty")
        if not config.namespace:
            errors.append("Namespace cannot be empty")
        if not config.image:
            errors.append("Image cannot be empty")
        if config.replicas <= 0:
            errors.append(f"Replicas must be positive, got {config.replicas}")
        if config.replicas > self.MAX_REPLICAS:
            errors.append(f"Replicas {config.replicas} exceeds maximum {self.MAX_REPLICAS}")
        if config.max_surge < 0:
            errors.append("max_surge cannot be negative")
        if config.max_unavailable < 0:
            errors.append("max_unavailable cannot be negative")
        if config.strategy == DeploymentStrategy.CANARY:
            if not 0 < config.canary_weight < 100:
                errors.append(f"canary_weight must be 1–99, got {config.canary_weight}")

        return errors

    def is_valid(self, config: DeploymentConfig) -> bool:
        return len(self.validate(config)) == 0


class RollbackManager:
    """Manage deployment rollbacks with reason tracking."""

    def __init__(self):
        self._history: List[Dict] = []

    def record_rollback(self, deployment_name: str, reason: RollbackReason,
                        from_version: str, to_version: str) -> Dict:
        entry = {
            "deployment": deployment_name,
            "reason": reason.value,
            "from_version": from_version,
            "to_version": to_version,
            "timestamp": time.time(),
        }
        self._history.append(entry)
        return entry

    def get_history(self, deployment_name: Optional[str] = None) -> List[Dict]:
        if deployment_name is None:
            return list(self._history)
        return [e for e in self._history if e["deployment"] == deployment_name]

    def rollback_count(self, deployment_name: str) -> int:
        return len(self.get_history(deployment_name))

    def most_common_reason(self, deployment_name: str) -> Optional[str]:
        history = self.get_history(deployment_name)
        if not history:
            return None
        reason_counts: Dict[str, int] = {}
        for entry in history:
            r = entry["reason"]
            reason_counts[r] = reason_counts.get(r, 0) + 1
        return max(reason_counts, key=lambda k: reason_counts[k])
