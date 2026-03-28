# Flashbots DevOps Infrastructure POC

**Senior DevOps Engineer POC for Flashbots**

This project demonstrates DevOps engineering capabilities directly relevant to Flashbots' block builder infrastructure — covering blockchain node monitoring, high-availability deployment automation, MEV infrastructure observability, and distributed systems operations.

## Modules

### `node_monitor/`
Prometheus-compatible exporter for Ethereum/blockchain node health monitoring.
- Tracks: sync status, peer count, block lag, fork detection
- Configurable alert thresholds and SLO definitions
- Supports L1 (Ethereum mainnet) and L2 (rollup) node types

### `deployment_automation/`
High-availability deployment automation for multi-cloud and bare-metal environments.
- Terraform module wrappers for EKS + bare-metal cluster provisioning
- Ansible playbook orchestration with health validation
- Zero-downtime rolling update strategies with automatic rollback

### `mev_observability/`
Observability pipeline for MEV/block builder latency profiling and anomaly detection.
- OpenTelemetry + Jaeger distributed tracing integration
- Block builder latency profiling (bid submission, bundle relay, block propagation)
- Anomaly detection engine with automated runbook triggers

### `infra_automation/`
General infrastructure automation tooling for DevOps operations.
- Infrastructure health CLI for on-call engineers
- Cost anomaly detection and alerting
- Configuration drift detection and remediation

## Test Coverage

80+ pytest tests across 4 test files covering all modules.

## Stack

- Python 3.10+
- Prometheus client library
- OpenTelemetry SDK
- Terraform (module definitions)
- Ansible (playbook patterns)
- pytest

## GitHub

https://github.com/ramagopalb/flashbots-devops-infrastructure-poc
