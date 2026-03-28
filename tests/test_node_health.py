"""
Tests for node_monitor.node_health — Ethereum node health monitoring.
"""
import pytest
import time
from node_monitor.node_health import (
    NodeType, SyncStatus, NodeConfig, NodeMetrics, SLOThresholds,
    BlockLagCalculator, PeerCountValidator, SyncStatusEvaluator,
    NodeHealthChecker, AlertThresholdManager,
)


# --- Fixtures ---

@pytest.fixture
def basic_config():
    return NodeConfig(
        node_id="node-01",
        node_type=NodeType.L1_MAINNET,
        rpc_endpoint="http://localhost:8545",
        max_block_lag=5,
        min_peers=10,
    )


@pytest.fixture
def builder_config():
    return NodeConfig(
        node_id="builder-01",
        node_type=NodeType.BUILDER,
        rpc_endpoint="http://builder:8545",
        max_block_lag=2,
        min_peers=25,
    )


@pytest.fixture
def healthy_metrics():
    return NodeMetrics(
        node_id="node-01",
        block_number=19_000_000,
        peer_count=25,
        sync_status=SyncStatus.SYNCED,
        is_mining=False,
        chain_id=1,
        gas_price_gwei=50.0,
        pending_tx_count=1200,
    )


@pytest.fixture
def default_slo():
    return SLOThresholds(
        max_block_lag=5,
        min_peer_count=10,
        max_sync_duration_seconds=300,
        min_availability_percent=99.9,
    )


# --- BlockLagCalculator Tests ---

class TestBlockLagCalculator:
    def test_zero_lag_when_synced(self):
        calc = BlockLagCalculator(network_head_block=1000)
        assert calc.calculate_lag(1000) == 0

    def test_positive_lag(self):
        calc = BlockLagCalculator(network_head_block=1000)
        assert calc.calculate_lag(990) == 10

    def test_lag_never_negative(self):
        calc = BlockLagCalculator(network_head_block=1000)
        assert calc.calculate_lag(1010) == 0

    def test_within_threshold_true(self):
        calc = BlockLagCalculator(network_head_block=1000)
        assert calc.is_within_threshold(997, max_lag=5) is True

    def test_within_threshold_false(self):
        calc = BlockLagCalculator(network_head_block=1000)
        assert calc.is_within_threshold(990, max_lag=5) is False

    def test_lag_percent_calculation(self):
        calc = BlockLagCalculator(network_head_block=1000)
        pct = calc.lag_percent(990)
        assert abs(pct - 1.0) < 0.001

    def test_lag_percent_zero_head(self):
        calc = BlockLagCalculator(network_head_block=0)
        assert calc.lag_percent(0) == 0.0

    def test_negative_node_block_raises(self):
        calc = BlockLagCalculator(network_head_block=1000)
        with pytest.raises(ValueError):
            calc.calculate_lag(-1)

    def test_negative_network_head_raises(self):
        calc = BlockLagCalculator(network_head_block=-1)
        with pytest.raises(ValueError):
            calc.calculate_lag(100)

    def test_large_block_numbers(self):
        calc = BlockLagCalculator(network_head_block=20_000_000)
        assert calc.calculate_lag(19_999_990) == 10


# --- PeerCountValidator Tests ---

class TestPeerCountValidator:
    def test_healthy_when_above_minimum(self):
        v = PeerCountValidator(min_peers=10)
        assert v.is_healthy(15) is True

    def test_healthy_at_exact_minimum(self):
        v = PeerCountValidator(min_peers=10)
        assert v.is_healthy(10) is True

    def test_unhealthy_below_minimum(self):
        v = PeerCountValidator(min_peers=10)
        assert v.is_healthy(5) is False

    def test_zero_peer_count(self):
        v = PeerCountValidator(min_peers=10)
        assert v.is_healthy(0) is False

    def test_deficit_calculation(self):
        v = PeerCountValidator(min_peers=10)
        assert v.deficit(6) == 4

    def test_deficit_zero_when_above_min(self):
        v = PeerCountValidator(min_peers=10)
        assert v.deficit(15) == 0

    def test_health_score_full(self):
        v = PeerCountValidator(min_peers=10)
        assert v.health_score(10) == 1.0

    def test_health_score_above_max_capped(self):
        v = PeerCountValidator(min_peers=10)
        assert v.health_score(20) == 1.0

    def test_health_score_partial(self):
        v = PeerCountValidator(min_peers=10)
        assert abs(v.health_score(5) - 0.5) < 0.001

    def test_negative_min_peers_raises(self):
        with pytest.raises(ValueError):
            PeerCountValidator(min_peers=-1)


# --- SyncStatusEvaluator Tests ---

class TestSyncStatusEvaluator:
    def test_synced_when_no_lag(self, basic_config, healthy_metrics):
        evaluator = SyncStatusEvaluator(basic_config)
        status = evaluator.evaluate(healthy_metrics, network_head=19_000_000)
        assert status == SyncStatus.SYNCED

    def test_synced_within_threshold(self, basic_config, healthy_metrics):
        evaluator = SyncStatusEvaluator(basic_config)
        status = evaluator.evaluate(healthy_metrics, network_head=19_000_003)
        assert status == SyncStatus.SYNCED

    def test_syncing_when_moderate_lag(self, basic_config):
        evaluator = SyncStatusEvaluator(basic_config)
        metrics = NodeMetrics(
            node_id="node-01", block_number=19_000_000, peer_count=5,
            sync_status=SyncStatus.SYNCING, is_mining=False, chain_id=1,
            gas_price_gwei=50.0, pending_tx_count=0,
        )
        status = evaluator.evaluate(metrics, network_head=19_000_010)
        assert status == SyncStatus.SYNCING

    def test_stalled_when_very_large_lag(self, basic_config):
        evaluator = SyncStatusEvaluator(basic_config)
        metrics = NodeMetrics(
            node_id="node-01", block_number=18_000_000, peer_count=5,
            sync_status=SyncStatus.STALLED, is_mining=False, chain_id=1,
            gas_price_gwei=50.0, pending_tx_count=0,
        )
        status = evaluator.evaluate(metrics, network_head=19_000_000)
        assert status == SyncStatus.STALLED

    def test_unknown_when_error(self, basic_config):
        evaluator = SyncStatusEvaluator(basic_config)
        metrics = NodeMetrics(
            node_id="node-01", block_number=0, peer_count=0,
            sync_status=SyncStatus.UNKNOWN, is_mining=False, chain_id=1,
            gas_price_gwei=0.0, pending_tx_count=0, error="connection refused",
        )
        status = evaluator.evaluate(metrics, network_head=19_000_000)
        assert status == SyncStatus.UNKNOWN


# --- NodeHealthChecker Tests ---

class TestNodeHealthChecker:
    def test_healthy_node(self, basic_config, default_slo, healthy_metrics):
        checker = NodeHealthChecker(basic_config, default_slo)
        result = checker.check_health(healthy_metrics, network_head=19_000_002)
        assert result["healthy"] is True
        assert result["block_lag"] <= 5

    def test_unhealthy_high_lag(self, basic_config, default_slo):
        checker = NodeHealthChecker(basic_config, default_slo)
        metrics = NodeMetrics(
            node_id="node-01", block_number=18_990_000, peer_count=25,
            sync_status=SyncStatus.SYNCING, is_mining=False, chain_id=1,
            gas_price_gwei=50.0, pending_tx_count=0,
        )
        result = checker.check_health(metrics, network_head=19_000_000)
        assert result["healthy"] is False
        assert result["block_lag"] > 5

    def test_unhealthy_low_peers(self, basic_config, default_slo):
        checker = NodeHealthChecker(basic_config, default_slo)
        metrics = NodeMetrics(
            node_id="node-01", block_number=19_000_000, peer_count=2,
            sync_status=SyncStatus.SYNCED, is_mining=False, chain_id=1,
            gas_price_gwei=50.0, pending_tx_count=0,
        )
        result = checker.check_health(metrics, network_head=19_000_000)
        assert result["peer_healthy"] is False

    def test_health_result_contains_expected_keys(self, basic_config, default_slo, healthy_metrics):
        checker = NodeHealthChecker(basic_config, default_slo)
        result = checker.check_health(healthy_metrics, network_head=19_000_000)
        for key in ("node_id", "healthy", "block_lag", "peer_count", "sync_status"):
            assert key in result


# --- AlertThresholdManager Tests ---

class TestAlertThresholdManager:
    def test_block_lag_ok(self):
        mgr = AlertThresholdManager()
        assert mgr.evaluate_block_lag(1) == "ok"

    def test_block_lag_warning(self):
        mgr = AlertThresholdManager()
        assert mgr.evaluate_block_lag(10) == "warning"

    def test_block_lag_critical(self):
        mgr = AlertThresholdManager()
        assert mgr.evaluate_block_lag(60) == "critical"

    def test_peer_count_ok(self):
        mgr = AlertThresholdManager()
        assert mgr.evaluate_peer_count(20) == "ok"

    def test_peer_count_warning(self):
        mgr = AlertThresholdManager()
        assert mgr.evaluate_peer_count(6) == "warning"

    def test_peer_count_critical(self):
        mgr = AlertThresholdManager()
        assert mgr.evaluate_peer_count(2) == "critical"

    def test_gas_price_ok(self):
        mgr = AlertThresholdManager()
        assert mgr.evaluate_gas_price(50.0) == "ok"

    def test_gas_price_warning(self):
        mgr = AlertThresholdManager()
        assert mgr.evaluate_gas_price(250.0) == "warning"

    def test_gas_price_critical(self):
        mgr = AlertThresholdManager()
        assert mgr.evaluate_gas_price(600.0) == "critical"

    def test_update_threshold(self):
        mgr = AlertThresholdManager()
        mgr.update_threshold("block_lag_warning", 10)
        assert mgr.thresholds["block_lag_warning"] == 10

    def test_update_unknown_key_raises(self):
        mgr = AlertThresholdManager()
        with pytest.raises(KeyError):
            mgr.update_threshold("nonexistent_key", 42)

    def test_custom_thresholds_applied(self):
        mgr = AlertThresholdManager({"block_lag_warning": 2, "block_lag_critical": 10})
        assert mgr.evaluate_block_lag(3) == "warning"
        assert mgr.evaluate_block_lag(15) == "critical"
