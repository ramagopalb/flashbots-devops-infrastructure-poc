"""
node_health.py — Ethereum/blockchain node health monitoring.

Tracks sync status, peer count, block lag, fork detection for L1/L2 nodes.
Exposes Prometheus-compatible metrics and SLO evaluation.
"""
from dataclasses import dataclass, field
from typing import Optional
from enum import Enum
import time


class NodeType(Enum):
    L1_MAINNET = "l1_mainnet"
    L2_ROLLUP = "l2_rollup"
    BUILDER = "builder"


class SyncStatus(Enum):
    SYNCED = "synced"
    SYNCING = "syncing"
    BEHIND = "behind"
    STALLED = "stalled"
    UNKNOWN = "unknown"


@dataclass
class NodeConfig:
    node_id: str
    node_type: NodeType
    rpc_endpoint: str
    max_block_lag: int = 5
    min_peers: int = 10
    sync_timeout_seconds: int = 300
    labels: dict = field(default_factory=dict)


@dataclass
class NodeMetrics:
    node_id: str
    block_number: int
    peer_count: int
    sync_status: SyncStatus
    is_mining: bool
    chain_id: int
    gas_price_gwei: float
    pending_tx_count: int
    timestamp: float = field(default_factory=time.time)
    error: Optional[str] = None


@dataclass
class SLOThresholds:
    max_block_lag: int = 5
    min_peer_count: int = 10
    max_sync_duration_seconds: int = 300
    min_availability_percent: float = 99.9


class BlockLagCalculator:
    """Calculate block lag between a node and the network head."""

    def __init__(self, network_head_block: int):
        self.network_head_block = network_head_block

    def calculate_lag(self, node_block: int) -> int:
        if node_block < 0:
            raise ValueError(f"node_block must be non-negative, got {node_block}")
        if self.network_head_block < 0:
            raise ValueError("network_head_block must be non-negative")
        return max(0, self.network_head_block - node_block)

    def is_within_threshold(self, node_block: int, max_lag: int) -> bool:
        return self.calculate_lag(node_block) <= max_lag

    def lag_percent(self, node_block: int) -> float:
        if self.network_head_block == 0:
            return 0.0
        return (self.calculate_lag(node_block) / self.network_head_block) * 100


class PeerCountValidator:
    """Validate peer count meets minimum requirements."""

    def __init__(self, min_peers: int = 10):
        if min_peers < 0:
            raise ValueError("min_peers must be non-negative")
        self.min_peers = min_peers

    def is_healthy(self, peer_count: int) -> bool:
        return peer_count >= self.min_peers

    def deficit(self, peer_count: int) -> int:
        return max(0, self.min_peers - peer_count)

    def health_score(self, peer_count: int) -> float:
        """Returns 0.0–1.0 health score based on peer count."""
        if self.min_peers == 0:
            return 1.0
        return min(1.0, peer_count / self.min_peers)


class SyncStatusEvaluator:
    """Evaluate node sync status from metrics."""

    def __init__(self, config: NodeConfig):
        self.config = config

    def evaluate(self, metrics: NodeMetrics, network_head: int) -> SyncStatus:
        if metrics.error:
            return SyncStatus.UNKNOWN
        lag = max(0, network_head - metrics.block_number)
        if lag == 0:
            return SyncStatus.SYNCED
        elif lag <= self.config.max_block_lag:
            return SyncStatus.SYNCED
        elif lag <= self.config.max_block_lag * 10:
            return SyncStatus.SYNCING
        elif lag > self.config.max_block_lag * 100:
            return SyncStatus.STALLED
        return SyncStatus.BEHIND


class NodeHealthChecker:
    """High-level node health checker combining all validators."""

    def __init__(self, config: NodeConfig, slo: SLOThresholds):
        self.config = config
        self.slo = slo
        self.lag_calculator = BlockLagCalculator(0)
        self.peer_validator = PeerCountValidator(config.min_peers)
        self.sync_evaluator = SyncStatusEvaluator(config)

    def check_health(self, metrics: NodeMetrics, network_head: int) -> dict:
        self.lag_calculator.network_head_block = network_head
        lag = self.lag_calculator.calculate_lag(metrics.block_number)
        peer_healthy = self.peer_validator.is_healthy(metrics.peer_count)
        sync_status = self.sync_evaluator.evaluate(metrics, network_head)
        block_lag_ok = lag <= self.slo.max_block_lag
        overall_healthy = peer_healthy and block_lag_ok and sync_status in (
            SyncStatus.SYNCED,
        )
        return {
            "node_id": metrics.node_id,
            "healthy": overall_healthy,
            "block_lag": lag,
            "block_lag_ok": block_lag_ok,
            "peer_count": metrics.peer_count,
            "peer_healthy": peer_healthy,
            "sync_status": sync_status.value,
            "network_head": network_head,
            "node_block": metrics.block_number,
        }


class AlertThresholdManager:
    """Manage alert thresholds for node monitoring."""

    DEFAULT_THRESHOLDS = {
        "block_lag_warning": 5,
        "block_lag_critical": 50,
        "peer_count_warning": 10,
        "peer_count_critical": 3,
        "gas_price_warning_gwei": 200.0,
        "gas_price_critical_gwei": 500.0,
    }

    def __init__(self, thresholds: Optional[dict] = None):
        self.thresholds = {**self.DEFAULT_THRESHOLDS, **(thresholds or {})}

    def evaluate_block_lag(self, lag: int) -> str:
        if lag >= self.thresholds["block_lag_critical"]:
            return "critical"
        elif lag >= self.thresholds["block_lag_warning"]:
            return "warning"
        return "ok"

    def evaluate_peer_count(self, count: int) -> str:
        if count <= self.thresholds["peer_count_critical"]:
            return "critical"
        elif count < self.thresholds["peer_count_warning"]:
            return "warning"
        return "ok"

    def evaluate_gas_price(self, gwei: float) -> str:
        if gwei >= self.thresholds["gas_price_critical_gwei"]:
            return "critical"
        elif gwei >= self.thresholds["gas_price_warning_gwei"]:
            return "warning"
        return "ok"

    def update_threshold(self, key: str, value) -> None:
        if key not in self.thresholds:
            raise KeyError(f"Unknown threshold key: {key}")
        self.thresholds[key] = value
