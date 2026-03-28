"""
Tests for node_monitor.prometheus_exporter — Prometheus metrics exporter.
"""
import pytest
from node_monitor.prometheus_exporter import (
    MetricSample, MetricFamily, NodeMetricsRegistry,
    LabelValidator, MetricFormatter,
)


# --- MetricFamily Tests ---

class TestMetricFamily:
    def test_create_gauge(self):
        mf = MetricFamily("test_metric", "A test gauge", "gauge")
        assert mf.name == "test_metric"
        assert mf.metric_type == "gauge"

    def test_create_counter(self):
        mf = MetricFamily("test_counter", "A counter", "counter")
        assert mf.metric_type == "counter"

    def test_invalid_metric_type_raises(self):
        with pytest.raises(ValueError):
            MetricFamily("bad_metric", "Help", "invalid_type")

    def test_add_sample(self):
        mf = MetricFamily("test_metric", "Help", "gauge")
        mf.add_sample({"node": "node-01"}, 42.0)
        assert len(mf.samples) == 1
        assert mf.samples[0].value == 42.0

    def test_add_multiple_samples(self):
        mf = MetricFamily("test_metric", "Help", "gauge")
        for i in range(5):
            mf.add_sample({"node": f"node-{i:02d}"}, float(i))
        assert len(mf.samples) == 5

    def test_clear_samples(self):
        mf = MetricFamily("test_metric", "Help", "gauge")
        mf.add_sample({"node": "node-01"}, 10.0)
        mf.clear()
        assert len(mf.samples) == 0

    def test_to_text_contains_help(self):
        mf = MetricFamily("eth_block_number", "Current block number", "gauge")
        mf.add_sample({"node": "n1"}, 1000.0)
        text = mf.to_text()
        assert "# HELP eth_block_number" in text

    def test_to_text_contains_type(self):
        mf = MetricFamily("eth_block_number", "Current block number", "gauge")
        mf.add_sample({"node": "n1"}, 1000.0)
        text = mf.to_text()
        assert "# TYPE eth_block_number gauge" in text

    def test_to_text_contains_metric_line(self):
        mf = MetricFamily("eth_block_number", "Current block number", "gauge")
        mf.add_sample({"node": "n1"}, 1000.0)
        text = mf.to_text()
        assert "eth_block_number{" in text

    def test_to_text_empty_samples(self):
        mf = MetricFamily("eth_block_number", "Help", "gauge")
        text = mf.to_text()
        assert "# HELP" in text
        assert "# TYPE" in text


# --- NodeMetricsRegistry Tests ---

class TestNodeMetricsRegistry:
    def test_registry_has_standard_metrics(self):
        registry = NodeMetricsRegistry()
        expected = [
            "eth_node_block_number",
            "eth_node_peer_count",
            "eth_node_block_lag",
            "eth_node_sync_status",
        ]
        for name in expected:
            assert name in registry.metric_names

    def test_get_existing_metric(self):
        registry = NodeMetricsRegistry()
        mf = registry.get("eth_node_block_number")
        assert mf is not None
        assert mf.metric_type == "gauge"

    def test_get_nonexistent_metric_raises(self):
        registry = NodeMetricsRegistry()
        with pytest.raises(KeyError):
            registry.get("nonexistent_metric")

    def test_register_new_metric(self):
        registry = NodeMetricsRegistry()
        mf = registry.register("custom_metric", "A custom metric", "counter")
        assert "custom_metric" in registry.metric_names
        assert mf.metric_type == "counter"

    def test_register_duplicate_raises(self):
        registry = NodeMetricsRegistry()
        with pytest.raises(ValueError):
            registry.register("eth_node_block_number", "Duplicate", "gauge")

    def test_clear_all(self):
        registry = NodeMetricsRegistry()
        registry.get("eth_node_block_number").add_sample({"node": "n1"}, 1000.0)
        registry.clear_all()
        for name in registry.metric_names:
            assert len(registry.get(name).samples) == 0

    def test_generate_output_empty(self):
        registry = NodeMetricsRegistry()
        output = registry.generate_output()
        assert output == ""

    def test_generate_output_with_data(self):
        registry = NodeMetricsRegistry()
        registry.get("eth_node_block_number").add_sample({"node": "n1"}, 1000.0)
        output = registry.generate_output()
        assert "eth_node_block_number" in output


# --- LabelValidator Tests ---

class TestLabelValidator:
    def test_valid_label_name(self):
        assert LabelValidator.validate_name("node_id") is True

    def test_reserved_prefix_rejected(self):
        assert LabelValidator.validate_name("__reserved") is False

    def test_empty_name_rejected(self):
        assert LabelValidator.validate_name("") is False

    def test_hyphen_in_name_rejected(self):
        assert LabelValidator.validate_name("node-id") is False

    def test_valid_label_value(self):
        assert LabelValidator.validate_value("node-01") is True

    def test_long_label_value_rejected(self):
        long_val = "x" * 300
        assert LabelValidator.validate_value(long_val) is False

    def test_validate_labels_dict_no_errors(self):
        errors = LabelValidator.validate_labels({"node_id": "n1", "region": "eu-west"})
        assert errors == []

    def test_validate_labels_dict_with_error(self):
        errors = LabelValidator.validate_labels({"__bad": "value"})
        assert len(errors) > 0


# --- MetricFormatter Tests ---

class TestMetricFormatter:
    def test_format_integer_float(self):
        assert MetricFormatter.format_float(42.0) == "42"

    def test_format_decimal(self):
        result = MetricFormatter.format_float(3.14159)
        assert "3.14159" in result or "3.1416" in result

    def test_format_positive_infinity(self):
        assert MetricFormatter.format_float(float("inf")) == "+Inf"

    def test_format_negative_infinity(self):
        assert MetricFormatter.format_float(float("-inf")) == "-Inf"

    def test_format_nan(self):
        import math
        assert MetricFormatter.format_float(float("nan")) == "NaN"

    def test_escape_backslash(self):
        result = MetricFormatter.escape_label_value("path\\to\\file")
        assert "\\\\" in result

    def test_escape_double_quote(self):
        result = MetricFormatter.escape_label_value('say "hello"')
        assert '\\"' in result

    def test_escape_newline(self):
        result = MetricFormatter.escape_label_value("line1\nline2")
        assert "\\n" in result

    def test_build_label_string_empty(self):
        result = MetricFormatter.build_label_string({})
        assert result == ""

    def test_build_label_string_single(self):
        result = MetricFormatter.build_label_string({"node": "n1"})
        assert 'node="n1"' in result

    def test_build_label_string_sorted(self):
        result = MetricFormatter.build_label_string({"z_label": "z", "a_label": "a"})
        assert result.index("a_label") < result.index("z_label")
