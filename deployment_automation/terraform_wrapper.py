"""
terraform_wrapper.py — Terraform module wrapper for EKS and bare-metal provisioning.

Provides configuration management and state validation utilities for
infrastructure-as-code operations targeting Flashbots' multi-cloud setup.
"""
from dataclasses import dataclass, field
from typing import List, Dict, Optional, Any
from enum import Enum
import json


class TerraformAction(Enum):
    PLAN = "plan"
    APPLY = "apply"
    DESTROY = "destroy"
    VALIDATE = "validate"
    OUTPUT = "output"
    STATE = "state"


class ProviderType(Enum):
    AWS = "aws"
    GCP = "gcp"
    BARE_METAL = "bare_metal"
    KUBERNETES = "kubernetes"


@dataclass
class TerraformVariable:
    name: str
    value: Any
    sensitive: bool = False
    description: str = ""

    def to_tfvars_line(self) -> str:
        if isinstance(self.value, str):
            return f'{self.name} = "{self.value}"'
        elif isinstance(self.value, bool):
            return f'{self.name} = {str(self.value).lower()}'
        elif isinstance(self.value, (int, float)):
            return f'{self.name} = {self.value}'
        else:
            return f'{self.name} = {json.dumps(self.value)}'


@dataclass
class TerraformModuleConfig:
    module_name: str
    source_path: str
    provider: ProviderType
    region: str
    variables: List[TerraformVariable] = field(default_factory=list)
    backend_bucket: str = ""
    backend_key: str = ""
    tags: Dict[str, str] = field(default_factory=dict)
    workspace: str = "default"

    def get_variable(self, name: str) -> Optional[TerraformVariable]:
        for var in self.variables:
            if var.name == name:
                return var
        return None

    def add_variable(self, var: TerraformVariable) -> None:
        existing = self.get_variable(var.name)
        if existing:
            self.variables.remove(existing)
        self.variables.append(var)

    def generate_tfvars(self) -> str:
        lines = []
        for var in sorted(self.variables, key=lambda v: v.name):
            if not var.sensitive:
                lines.append(var.to_tfvars_line())
        return "\n".join(lines)

    def generate_backend_config(self) -> Dict[str, str]:
        return {
            "bucket": self.backend_bucket,
            "key": self.backend_key,
            "region": self.region,
            "workspace": self.workspace,
        }


class TerraformStateValidator:
    """Validate Terraform state files for drift and integrity."""

    def __init__(self):
        self._known_resources: Dict[str, Dict] = {}

    def parse_state(self, state_json: str) -> Dict:
        try:
            state = json.loads(state_json)
        except json.JSONDecodeError as e:
            raise ValueError(f"Invalid state JSON: {e}")
        return state

    def extract_resources(self, state: Dict) -> List[Dict]:
        resources = []
        for resource in state.get("resources", []):
            for instance in resource.get("instances", []):
                resources.append({
                    "type": resource.get("type", ""),
                    "name": resource.get("name", ""),
                    "provider": resource.get("provider", ""),
                    "attributes": instance.get("attributes", {}),
                })
        return resources

    def detect_drift(self, planned_state: Dict, actual_state: Dict) -> List[Dict]:
        drifts = []
        planned_resources = {
            f"{r['type']}.{r['name']}": r
            for r in self.extract_resources(planned_state)
        }
        actual_resources = {
            f"{r['type']}.{r['name']}": r
            for r in self.extract_resources(actual_state)
        }

        for key in planned_resources:
            if key not in actual_resources:
                drifts.append({"drift_type": "missing", "resource": key})
            elif planned_resources[key]["attributes"] != actual_resources[key]["attributes"]:
                drifts.append({"drift_type": "modified", "resource": key})

        for key in actual_resources:
            if key not in planned_resources:
                drifts.append({"drift_type": "extra", "resource": key})

        return drifts

    def validate_required_tags(self, state: Dict, required_tags: List[str]) -> List[str]:
        missing = []
        for resource in self.extract_resources(state):
            attrs = resource.get("attributes", {})
            tags = attrs.get("tags", {}) or {}
            for tag in required_tags:
                if tag not in tags:
                    resource_id = f"{resource['type']}.{resource['name']}"
                    missing.append(f"{resource_id} missing tag: {tag}")
        return missing


class EKSClusterConfig:
    """Configuration builder for AWS EKS cluster Terraform modules."""

    def __init__(self, cluster_name: str, region: str, k8s_version: str = "1.28"):
        self.cluster_name = cluster_name
        self.region = region
        self.k8s_version = k8s_version
        self._node_groups: List[Dict] = []
        self._addons: List[str] = []

    def add_node_group(self, name: str, instance_type: str,
                       min_size: int, max_size: int, desired: int) -> "EKSClusterConfig":
        if min_size > max_size:
            raise ValueError(f"min_size {min_size} cannot exceed max_size {max_size}")
        if not (min_size <= desired <= max_size):
            raise ValueError(f"desired {desired} must be between min_size {min_size} and max_size {max_size}")
        self._node_groups.append({
            "name": name,
            "instance_type": instance_type,
            "min_size": min_size,
            "max_size": max_size,
            "desired_size": desired,
        })
        return self

    def add_addon(self, addon_name: str) -> "EKSClusterConfig":
        if addon_name not in self._addons:
            self._addons.append(addon_name)
        return self

    def to_terraform_vars(self) -> Dict:
        return {
            "cluster_name": self.cluster_name,
            "region": self.region,
            "kubernetes_version": self.k8s_version,
            "node_groups": self._node_groups,
            "cluster_addons": self._addons,
        }

    @property
    def node_group_count(self) -> int:
        return len(self._node_groups)

    @property
    def total_max_nodes(self) -> int:
        return sum(ng["max_size"] for ng in self._node_groups)
