"""
Tests for deployment_automation modules — deployment manager and Terraform wrapper.
"""
import pytest
import json
from deployment_automation.deployment_manager import (
    DeploymentStrategy, DeploymentStatus, RollbackReason,
    DeploymentConfig, DeploymentResult, HealthCheckResult,
    RollingUpdatePlanner, CanaryAnalyzer, DeploymentValidator, RollbackManager,
)
from deployment_automation.terraform_wrapper import (
    TerraformAction, ProviderType, TerraformVariable, TerraformModuleConfig,
    TerraformStateValidator, EKSClusterConfig,
)


# --- Fixtures ---

@pytest.fixture
def basic_deployment_config():
    return DeploymentConfig(
        name="flashbots-builder",
        namespace="flashbots",
        image="flashbots/builder:v1.2.0",
        replicas=3,
        strategy=DeploymentStrategy.ROLLING,
    )


@pytest.fixture
def canary_config():
    return DeploymentConfig(
        name="flashbots-builder",
        namespace="flashbots",
        image="flashbots/builder:v1.3.0-canary",
        replicas=10,
        strategy=DeploymentStrategy.CANARY,
        canary_weight=10,
    )


# --- DeploymentConfig Tests ---

class TestDeploymentConfig:
    def test_default_strategy_is_rolling(self, basic_deployment_config):
        assert basic_deployment_config.strategy == DeploymentStrategy.ROLLING

    def test_config_attributes(self, basic_deployment_config):
        assert basic_deployment_config.name == "flashbots-builder"
        assert basic_deployment_config.namespace == "flashbots"
        assert basic_deployment_config.replicas == 3

    def test_canary_weight_set(self, canary_config):
        assert canary_config.canary_weight == 10


# --- DeploymentResult Tests ---

class TestDeploymentResult:
    def test_duration_none_when_not_finished(self):
        result = DeploymentResult(
            name="test", status=DeploymentStatus.IN_PROGRESS,
            start_time=1000.0,
        )
        assert result.duration_seconds is None

    def test_duration_calculated(self):
        result = DeploymentResult(
            name="test", status=DeploymentStatus.SUCCEEDED,
            start_time=1000.0, end_time=1060.0,
        )
        assert result.duration_seconds == 60.0

    def test_success_true_for_succeeded(self):
        result = DeploymentResult(
            name="test", status=DeploymentStatus.SUCCEEDED, start_time=1000.0,
        )
        assert result.success is True

    def test_success_false_for_failed(self):
        result = DeploymentResult(
            name="test", status=DeploymentStatus.FAILED, start_time=1000.0,
        )
        assert result.success is False


# --- HealthCheckResult Tests ---

class TestHealthCheckResult:
    def test_pass_rate_all_passed(self):
        result = HealthCheckResult(healthy=True, checks_passed=10, checks_failed=0)
        assert result.pass_rate == 1.0

    def test_pass_rate_all_failed(self):
        result = HealthCheckResult(healthy=False, checks_passed=0, checks_failed=10)
        assert result.pass_rate == 0.0

    def test_pass_rate_mixed(self):
        result = HealthCheckResult(healthy=False, checks_passed=7, checks_failed=3)
        assert abs(result.pass_rate - 0.7) < 0.001

    def test_pass_rate_zero_total(self):
        result = HealthCheckResult(healthy=False, checks_passed=0, checks_failed=0)
        assert result.pass_rate == 0.0


# --- RollingUpdatePlanner Tests ---

class TestRollingUpdatePlanner:
    def test_single_step_for_small_deployment(self):
        config = DeploymentConfig(
            name="test", namespace="default", image="img:latest",
            replicas=3, max_surge=3,
        )
        planner = RollingUpdatePlanner(config)
        steps = planner.plan_steps()
        assert len(steps) == 1
        assert steps[0]["replicas"] == 3

    def test_multiple_steps_with_surge_1(self):
        config = DeploymentConfig(
            name="test", namespace="default", image="img:latest",
            replicas=5, max_surge=1,
        )
        planner = RollingUpdatePlanner(config)
        steps = planner.plan_steps()
        assert len(steps) == 5

    def test_all_steps_update_action(self, basic_deployment_config):
        planner = RollingUpdatePlanner(basic_deployment_config)
        steps = planner.plan_steps()
        for step in steps:
            assert step["action"] == "update"

    def test_total_replicas_covered(self, basic_deployment_config):
        planner = RollingUpdatePlanner(basic_deployment_config)
        steps = planner.plan_steps()
        total = sum(s["replicas"] for s in steps)
        assert total == basic_deployment_config.replicas

    def test_estimate_duration_positive(self, basic_deployment_config):
        planner = RollingUpdatePlanner(basic_deployment_config)
        duration = planner.estimate_duration_seconds()
        assert duration > 0


# --- CanaryAnalyzer Tests ---

class TestCanaryAnalyzer:
    def test_promote_on_good_metrics(self):
        analyzer = CanaryAnalyzer(error_threshold=0.01, latency_threshold_ms=500.0)
        result = analyzer.analyze({
            "error_rate": 0.001,
            "p99_latency_ms": 200.0,
            "request_count": 500,
        })
        assert result["recommendation"] == "promote"

    def test_rollback_on_high_error_rate(self):
        analyzer = CanaryAnalyzer(error_threshold=0.01, latency_threshold_ms=500.0)
        result = analyzer.analyze({
            "error_rate": 0.05,
            "p99_latency_ms": 200.0,
            "request_count": 500,
        })
        assert result["recommendation"] == "rollback"
        assert "error_rate_exceeded" in result["reasons"]

    def test_rollback_on_high_latency(self):
        analyzer = CanaryAnalyzer(error_threshold=0.01, latency_threshold_ms=500.0)
        result = analyzer.analyze({
            "error_rate": 0.001,
            "p99_latency_ms": 800.0,
            "request_count": 500,
        })
        assert result["recommendation"] == "rollback"
        assert "latency_exceeded" in result["reasons"]

    def test_rollback_on_insufficient_traffic(self):
        analyzer = CanaryAnalyzer()
        result = analyzer.analyze({
            "error_rate": 0.001,
            "p99_latency_ms": 100.0,
            "request_count": 10,
        })
        assert "insufficient_traffic" in result["reasons"]

    def test_result_contains_metrics(self):
        analyzer = CanaryAnalyzer()
        result = analyzer.analyze({"error_rate": 0.01, "p99_latency_ms": 100.0, "request_count": 200})
        assert "error_rate" in result
        assert "p99_latency_ms" in result


# --- DeploymentValidator Tests ---

class TestDeploymentValidator:
    def test_valid_config(self, basic_deployment_config):
        validator = DeploymentValidator()
        assert validator.is_valid(basic_deployment_config) is True

    def test_empty_name_invalid(self):
        config = DeploymentConfig(name="", namespace="ns", image="img:tag", replicas=1)
        validator = DeploymentValidator()
        errors = validator.validate(config)
        assert any("name" in e.lower() for e in errors)

    def test_zero_replicas_invalid(self):
        config = DeploymentConfig(name="test", namespace="ns", image="img:tag", replicas=0)
        validator = DeploymentValidator()
        errors = validator.validate(config)
        assert any("replica" in e.lower() for e in errors)

    def test_negative_max_surge_invalid(self):
        config = DeploymentConfig(name="test", namespace="ns", image="img:tag", replicas=1, max_surge=-1)
        validator = DeploymentValidator()
        errors = validator.validate(config)
        assert len(errors) > 0

    def test_canary_weight_out_of_range_invalid(self):
        config = DeploymentConfig(
            name="test", namespace="ns", image="img:tag", replicas=10,
            strategy=DeploymentStrategy.CANARY, canary_weight=0,
        )
        validator = DeploymentValidator()
        errors = validator.validate(config)
        assert len(errors) > 0


# --- RollbackManager Tests ---

class TestRollbackManager:
    def test_record_rollback(self):
        mgr = RollbackManager()
        entry = mgr.record_rollback("builder", RollbackReason.HEALTH_CHECK_FAILED, "v1.0", "v0.9")
        assert entry["deployment"] == "builder"
        assert entry["reason"] == "health_check_failed"

    def test_get_history_all(self):
        mgr = RollbackManager()
        mgr.record_rollback("builder", RollbackReason.TIMEOUT, "v1.0", "v0.9")
        mgr.record_rollback("relay", RollbackReason.MANUAL, "v2.0", "v1.9")
        assert len(mgr.get_history()) == 2

    def test_get_history_filtered(self):
        mgr = RollbackManager()
        mgr.record_rollback("builder", RollbackReason.TIMEOUT, "v1.0", "v0.9")
        mgr.record_rollback("relay", RollbackReason.MANUAL, "v2.0", "v1.9")
        history = mgr.get_history("builder")
        assert len(history) == 1

    def test_rollback_count(self):
        mgr = RollbackManager()
        mgr.record_rollback("builder", RollbackReason.TIMEOUT, "v1.0", "v0.9")
        mgr.record_rollback("builder", RollbackReason.SLO_BREACH, "v1.1", "v1.0")
        assert mgr.rollback_count("builder") == 2

    def test_most_common_reason(self):
        mgr = RollbackManager()
        mgr.record_rollback("builder", RollbackReason.TIMEOUT, "v1.0", "v0.9")
        mgr.record_rollback("builder", RollbackReason.TIMEOUT, "v1.1", "v1.0")
        mgr.record_rollback("builder", RollbackReason.MANUAL, "v1.2", "v1.1")
        assert mgr.most_common_reason("builder") == "timeout"

    def test_most_common_reason_no_history(self):
        mgr = RollbackManager()
        assert mgr.most_common_reason("nonexistent") is None


# --- TerraformVariable Tests ---

class TestTerraformVariable:
    def test_string_variable_tfvars(self):
        var = TerraformVariable("cluster_name", "flashbots-prod")
        assert var.to_tfvars_line() == 'cluster_name = "flashbots-prod"'

    def test_int_variable_tfvars(self):
        var = TerraformVariable("min_nodes", 3)
        assert var.to_tfvars_line() == "min_nodes = 3"

    def test_bool_variable_tfvars(self):
        var = TerraformVariable("enable_logging", True)
        assert "true" in var.to_tfvars_line()

    def test_sensitive_variable(self):
        var = TerraformVariable("db_password", "secret123", sensitive=True)
        assert var.sensitive is True


# --- TerraformModuleConfig Tests ---

class TestTerraformModuleConfig:
    def test_add_variable(self):
        config = TerraformModuleConfig(
            module_name="eks", source_path="./modules/eks",
            provider=ProviderType.AWS, region="eu-west-1",
        )
        var = TerraformVariable("cluster_name", "test")
        config.add_variable(var)
        assert config.get_variable("cluster_name") is not None

    def test_add_duplicate_variable_replaces(self):
        config = TerraformModuleConfig(
            module_name="eks", source_path="./modules/eks",
            provider=ProviderType.AWS, region="eu-west-1",
        )
        config.add_variable(TerraformVariable("k8s_version", "1.27"))
        config.add_variable(TerraformVariable("k8s_version", "1.28"))
        var = config.get_variable("k8s_version")
        assert var.value == "1.28"

    def test_generate_tfvars_excludes_sensitive(self):
        config = TerraformModuleConfig(
            module_name="eks", source_path="./modules/eks",
            provider=ProviderType.AWS, region="eu-west-1",
        )
        config.add_variable(TerraformVariable("cluster_name", "prod"))
        config.add_variable(TerraformVariable("secret_key", "s3cr3t", sensitive=True))
        tfvars = config.generate_tfvars()
        assert "cluster_name" in tfvars
        assert "secret_key" not in tfvars

    def test_generate_backend_config(self):
        config = TerraformModuleConfig(
            module_name="eks", source_path="./modules/eks",
            provider=ProviderType.AWS, region="eu-west-1",
            backend_bucket="tf-state-bucket", backend_key="eks/terraform.tfstate",
        )
        backend = config.generate_backend_config()
        assert backend["bucket"] == "tf-state-bucket"
        assert backend["region"] == "eu-west-1"


# --- TerraformStateValidator Tests ---

class TestTerraformStateValidator:
    def test_parse_valid_state(self):
        validator = TerraformStateValidator()
        state_json = json.dumps({"resources": [], "version": 4})
        result = validator.parse_state(state_json)
        assert result["version"] == 4

    def test_parse_invalid_json_raises(self):
        validator = TerraformStateValidator()
        with pytest.raises(ValueError):
            validator.parse_state("not valid json {{{")

    def test_extract_resources_empty(self):
        validator = TerraformStateValidator()
        state = {"resources": []}
        assert validator.extract_resources(state) == []

    def test_detect_no_drift(self):
        validator = TerraformStateValidator()
        state = json.dumps({"resources": [{"type": "aws_eks_cluster", "name": "main", "instances": [{"attributes": {"version": "1.28"}}], "provider": "aws"}]})
        parsed = validator.parse_state(state)
        drifts = validator.detect_drift(parsed, parsed)
        assert drifts == []

    def test_detect_drift_missing_resource(self):
        validator = TerraformStateValidator()
        planned = {"resources": [{"type": "aws_s3_bucket", "name": "logs", "instances": [{"attributes": {}}], "provider": "aws"}]}
        actual = {"resources": []}
        drifts = validator.detect_drift(planned, actual)
        assert any(d["drift_type"] == "missing" for d in drifts)


# --- EKSClusterConfig Tests ---

class TestEKSClusterConfig:
    def test_add_node_group(self):
        cluster = EKSClusterConfig("flashbots-prod", "eu-west-1")
        cluster.add_node_group("workers", "c5.2xlarge", 2, 10, 3)
        assert cluster.node_group_count == 1

    def test_add_multiple_node_groups(self):
        cluster = EKSClusterConfig("flashbots-prod", "eu-west-1")
        cluster.add_node_group("workers", "c5.2xlarge", 2, 10, 3)
        cluster.add_node_group("builders", "c5n.4xlarge", 1, 5, 2)
        assert cluster.node_group_count == 2

    def test_min_exceeds_max_raises(self):
        cluster = EKSClusterConfig("test", "eu-west-1")
        with pytest.raises(ValueError):
            cluster.add_node_group("ng", "t3.medium", 10, 5, 5)

    def test_desired_out_of_range_raises(self):
        cluster = EKSClusterConfig("test", "eu-west-1")
        with pytest.raises(ValueError):
            cluster.add_node_group("ng", "t3.medium", 2, 5, 10)

    def test_add_addon(self):
        cluster = EKSClusterConfig("test", "eu-west-1")
        cluster.add_addon("vpc-cni")
        assert "vpc-cni" in cluster.to_terraform_vars()["cluster_addons"]

    def test_add_duplicate_addon_ignored(self):
        cluster = EKSClusterConfig("test", "eu-west-1")
        cluster.add_addon("vpc-cni")
        cluster.add_addon("vpc-cni")
        assert cluster.to_terraform_vars()["cluster_addons"].count("vpc-cni") == 1

    def test_total_max_nodes(self):
        cluster = EKSClusterConfig("test", "eu-west-1")
        cluster.add_node_group("ng1", "t3.medium", 1, 5, 2)
        cluster.add_node_group("ng2", "c5.xlarge", 1, 10, 3)
        assert cluster.total_max_nodes == 15

    def test_to_terraform_vars_contains_cluster_name(self):
        cluster = EKSClusterConfig("flashbots-prod", "eu-west-1")
        vars_dict = cluster.to_terraform_vars()
        assert vars_dict["cluster_name"] == "flashbots-prod"
        assert vars_dict["region"] == "eu-west-1"
