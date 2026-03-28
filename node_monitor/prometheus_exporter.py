"""
prometheus_exporter.py — Prometheus metrics exporter for node monitoring.

Formats node health data as Prometheus-compatible metric families.
"""
from dataclasses import dataclass
from typing import List, Dict, Optional
import time


@dataclass
class MetricSample:
    name: str
    labels: Dict[str, str]
    value: float
    timestamp: Optional[float] = None


class MetricFamily:
    """Represents a Prometheus metric family."""

    def __init__(self, name: str, help_text: str, metric_type: str):
        if metric_type not in ("gauge", "counter", "histogram", "summary"):
            raise ValueError(f"Invalid metric type: {metric_type}")
        self.name = name
        self.help_text = help_text
        self.metric_type = metric_type
        self.samples: List[MetricSample] = []

    def add_sample(self, labels: Dict[str, str], value: float,
                   timestamp: Optional[float] = None) -> None:
        self.samples.append(MetricSample(
            name=self.name,
            labels=labels,
            value=value,
            timestamp=timestamp,
        ))

    def clear(self) -> None:
        self.samples = []

    def to_text(self) -> str:
        lines = [
            f"# HELP {self.name} {self.help_text}",
            f"# TYPE {self.name} {self.metric_type}",
        ]
        for sample in self.samples:
            label_str = ",".join(f'{k}="{v}"' for k, v in sorted(sample.labels.items()))
            ts_str = f" {int(sample.timestamp * 1000)}" if sample.timestamp else ""
            lines.append(f"{self.name}{{{label_str}}} {sample.value}{ts_str}")
        return "\n".join(lines)


class NodeMetricsRegistry:
    """Registry for all node monitoring metric families."""

    def __init__(self):
        self._families: Dict[str, MetricFamily] = {}
        self._init_metrics()

    def _init_metrics(self) -> None:
        metrics = [
            ("eth_node_block_number", "Current block number of the node", "gauge"),
            ("eth_node_peer_count", "Number of peers connected to the node", "gauge"),
            ("eth_node_block_lag", "Block lag behind network head", "gauge"),
            ("eth_node_sync_status", "Sync status of the node (1=synced, 0=not synced)", "gauge"),
            ("eth_node_gas_price_gwei", "Current gas price in Gwei", "gauge"),
            ("eth_node_pending_tx_count", "Number of pending transactions in mempool", "gauge"),
            ("eth_node_health_check_total", "Total number of health checks performed", "counter"),
            ("eth_node_health_check_failures_total", "Total number of failed health checks", "counter"),
            ("eth_node_is_mining", "Whether the node is actively mining/validating (1=yes)", "gauge"),
        ]
        for name, help_text, mtype in metrics:
            self._families[name] = MetricFamily(name, help_text, mtype)

    def get(self, name: str) -> MetricFamily:
        if name not in self._families:
            raise KeyError(f"Metric family '{name}' not found in registry")
        return self._families[name]

    def register(self, name: str, help_text: str, metric_type: str) -> MetricFamily:
        if name in self._families:
            raise ValueError(f"Metric family '{name}' already registered")
        family = MetricFamily(name, help_text, metric_type)
        self._families[name] = family
        return family

    def clear_all(self) -> None:
        for family in self._families.values():
            family.clear()

    def generate_output(self) -> str:
        parts = []
        for family in self._families.values():
            if family.samples:
                parts.append(family.to_text())
        return "\n\n".join(parts)

    @property
    def metric_names(self) -> List[str]:
        return list(self._families.keys())


class LabelValidator:
    """Validate Prometheus label names and values."""

    RESERVED_PREFIXES = ("__",)
    MAX_LABEL_VALUE_LENGTH = 256

    @classmethod
    def validate_name(cls, name: str) -> bool:
        if not name:
            return False
        for prefix in cls.RESERVED_PREFIXES:
            if name.startswith(prefix):
                return False
        return all(c.isalnum() or c == "_" for c in name)

    @classmethod
    def validate_value(cls, value: str) -> bool:
        return len(value) <= cls.MAX_LABEL_VALUE_LENGTH

    @classmethod
    def validate_labels(cls, labels: Dict[str, str]) -> List[str]:
        errors = []
        for key, val in labels.items():
            if not cls.validate_name(key):
                errors.append(f"Invalid label name: '{key}'")
            if not cls.validate_value(val):
                errors.append(f"Label value too long for key '{key}'")
        return errors


class MetricFormatter:
    """Format metric values for Prometheus exposition format."""

    @staticmethod
    def format_float(value: float) -> str:
        if value == float("inf"):
            return "+Inf"
        if value == float("-inf"):
            return "-Inf"
        if value != value:  # NaN check
            return "NaN"
        if value == int(value) and abs(value) < 1e15:
            return str(int(value))
        return f"{value:.6g}"

    @staticmethod
    def escape_label_value(value: str) -> str:
        return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")

    @staticmethod
    def build_label_string(labels: Dict[str, str]) -> str:
        if not labels:
            return ""
        parts = []
        for k in sorted(labels.keys()):
            escaped_val = MetricFormatter.escape_label_value(labels[k])
            parts.append(f'{k}="{escaped_val}"')
        return "{" + ",".join(parts) + "}"
