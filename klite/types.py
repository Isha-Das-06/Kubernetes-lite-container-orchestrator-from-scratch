"""
Core data types for the orchestrator.
Mirrors Kubernetes API conventions.
"""
from dataclasses import dataclass, asdict, field
from typing import Dict, List, Optional, Any
from enum import Enum
import json


class PodPhase(str, Enum):
    """Pod lifecycle phases."""
    PENDING = "Pending"
    RUNNING = "Running"
    SUCCEEDED = "Succeeded"
    FAILED = "Failed"
    UNKNOWN = "Unknown"


class ContainerState(str, Enum):
    """Container runtime state."""
    WAITING = "Waiting"
    RUNNING = "Running"
    TERMINATED = "Terminated"


@dataclass
class ResourceRequirements:
    """CPU and memory requests/limits."""
    cpu: str = "100m"  # millicores
    memory: str = "128Mi"  # memory in Mi

    @staticmethod
    def parse_cpu(cpu_str: str) -> int:
        """Parse CPU string (e.g., '100m') to millicores."""
        if cpu_str.endswith('m'):
            return int(cpu_str[:-1])
        return int(float(cpu_str) * 1000)

    @staticmethod
    def parse_memory(mem_str: str) -> int:
        """Parse memory string (e.g., '128Mi') to bytes."""
        multipliers = {
            'Ki': 1024,
            'Mi': 1024**2,
            'Gi': 1024**3,
            'K': 1000,
            'M': 1000**2,
            'G': 1000**3,
        }
        for suffix, mult in multipliers.items():
            if mem_str.endswith(suffix):
                return int(mem_str[:-len(suffix)]) * mult
        return int(mem_str)


@dataclass
class ContainerSpec:
    """Container specification."""
    name: str
    image: str
    command: List[str] = field(default_factory=list)
    args: List[str] = field(default_factory=list)
    env: Dict[str, str] = field(default_factory=dict)
    resources: ResourceRequirements = field(default_factory=ResourceRequirements)

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dict for JSON serialization."""
        return {
            'name': self.name,
            'image': self.image,
            'command': self.command,
            'args': self.args,
            'env': self.env,
            'resources': {
                'cpu': self.resources.cpu,
                'memory': self.resources.memory,
            }
        }

    @staticmethod
    def from_dict(data: Dict[str, Any]) -> 'ContainerSpec':
        """Create from dict."""
        resources_data = data.get('resources', {})
        resources = ResourceRequirements(
            cpu=resources_data.get('cpu', '100m'),
            memory=resources_data.get('memory', '128Mi')
        )
        return ContainerSpec(
            name=data['name'],
            image=data['image'],
            command=data.get('command', []),
            args=data.get('args', []),
            env=data.get('env', {}),
            resources=resources
        )


@dataclass
class PodSpec:
    """Pod specification."""
    containers: List[ContainerSpec] = field(default_factory=list)
    node_name: str = ""  # Assigned by scheduler
    restart_policy: str = "Always"
    replicas: int = 1  # Number of replicas to run

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dict for JSON serialization."""
        return {
            'containers': [c.to_dict() for c in self.containers],
            'node_name': self.node_name,
            'restart_policy': self.restart_policy,
            'replicas': self.replicas,
        }

    @staticmethod
    def from_dict(data: Dict[str, Any]) -> 'PodSpec':
        """Create from dict."""
        containers = [
            ContainerSpec.from_dict(c) for c in data.get('containers', [])
        ]
        return PodSpec(
            containers=containers,
            node_name=data.get('node_name', ''),
            restart_policy=data.get('restart_policy', 'Always'),
            replicas=data.get('replicas', 1),
        )


@dataclass
class Pod:
    """Pod resource (similar to Kubernetes Pod)."""
    name: str
    namespace: str = "default"
    spec: PodSpec = field(default_factory=PodSpec)
    phase: PodPhase = PodPhase.PENDING
    message: str = ""
    actual_replicas: int = 0  # Number of running replicas
    created_at: str = ""
    container_ids: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dict for JSON serialization."""
        return {
            'name': self.name,
            'namespace': self.namespace,
            'spec': self.spec.to_dict(),
            'phase': self.phase.value,
            'message': self.message,
            'actual_replicas': self.actual_replicas,
            'created_at': self.created_at,
            'container_ids': self.container_ids,
        }

    @staticmethod
    def from_dict(data: Dict[str, Any]) -> 'Pod':
        """Create from dict."""
        spec = PodSpec.from_dict(data.get('spec', {}))
        return Pod(
            name=data['name'],
            namespace=data.get('namespace', 'default'),
            spec=spec,
            phase=PodPhase(data.get('phase', 'Pending')),
            message=data.get('message', ''),
            actual_replicas=data.get('actual_replicas', 0),
            created_at=data.get('created_at', ''),
            container_ids=data.get('container_ids', []),
        )


@dataclass
class Container:
    """Running container instance."""
    id: str  # Unique container ID
    pod_name: str
    container_name: str
    pid: int = 0  # Process ID
    state: ContainerState = ContainerState.WAITING
    ip_address: str = ""  # Assigned by networking
    node_name: str = ""

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dict."""
        return {
            'id': self.id,
            'pod_name': self.pod_name,
            'container_name': self.container_name,
            'pid': self.pid,
            'state': self.state.value,
            'ip_address': self.ip_address,
            'node_name': self.node_name,
        }


@dataclass
class NodeSpec:
    """Node specification."""
    cpu_capacity: str = "1000m"  # 1 CPU
    memory_capacity: str = "512Mi"

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dict."""
        return {
            'cpu_capacity': self.cpu_capacity,
            'memory_capacity': self.memory_capacity,
        }


@dataclass
class Node:
    """Node resource (simulated)."""
    name: str
    spec: NodeSpec = field(default_factory=NodeSpec)
    cpu_allocated: int = 0  # millicores
    memory_allocated: int = 0  # bytes
    pod_count: int = 0
    status: str = "Ready"

    def to_dict(self) -> Dict[str, Any]:
        """Convert to dict."""
        return {
            'name': self.name,
            'spec': self.spec.to_dict(),
            'cpu_allocated': self.cpu_allocated,
            'memory_allocated': self.memory_allocated,
            'pod_count': self.pod_count,
            'status': self.status,
        }

    @staticmethod
    def from_dict(data: Dict[str, Any]) -> 'Node':
        """Create from dict."""
        spec_data = data.get('spec', {})
        spec = NodeSpec(
            cpu_capacity=spec_data.get('cpu_capacity', '1000m'),
            memory_capacity=spec_data.get('memory_capacity', '512Mi'),
        )
        return Node(
            name=data['name'],
            spec=spec,
            cpu_allocated=data.get('cpu_allocated', 0),
            memory_allocated=data.get('memory_allocated', 0),
            pod_count=data.get('pod_count', 0),
            status=data.get('status', 'Ready'),
        )

    def available_cpu(self) -> int:
        """Available CPU in millicores."""
        capacity = ResourceRequirements.parse_cpu(self.spec.cpu_capacity)
        return capacity - self.cpu_allocated

    def available_memory(self) -> int:
        """Available memory in bytes."""
        capacity = ResourceRequirements.parse_memory(self.spec.memory_capacity)
        return capacity - self.memory_allocated
