"""Node management - simulated nodes with capacity tracking."""
import threading
from typing import Dict, Optional
from .types import Node, NodeSpec, ResourceRequirements


class NodeManager:
    """Manages simulated nodes and their resource allocation."""

    def __init__(self, num_nodes: int = 3):
        """Initialize with N simulated nodes."""
        self.nodes: Dict[str, Node] = {}
        self._lock = threading.RLock()

        # Create simulated nodes
        for i in range(num_nodes):
            node_name = f"node-{i}"
            node = Node(
                name=node_name,
                spec=NodeSpec(cpu_capacity="1000m", memory_capacity="512Mi"),
                status="Ready"
            )
            self.nodes[node_name] = node

    def get_node(self, name: str) -> Optional[Node]:
        """Get a node by name."""
        with self._lock:
            return self.nodes.get(name)

    def list_nodes(self) -> Dict[str, Node]:
        """List all nodes."""
        with self._lock:
            return {k: v for k, v in self.nodes.items()}

    def allocate_resources(
        self,
        node_name: str,
        cpu: str,
        memory: str
    ) -> bool:
        """
        Allocate resources on a node.
        Returns True if successful, False if insufficient resources.
        """
        with self._lock:
            node = self.nodes.get(node_name)
            if not node:
                return False

            cpu_millicores = ResourceRequirements.parse_cpu(cpu)
            memory_bytes = ResourceRequirements.parse_memory(memory)

            if (cpu_millicores > node.available_cpu() or
                memory_bytes > node.available_memory()):
                return False

            node.cpu_allocated += cpu_millicores
            node.memory_allocated += memory_bytes
            node.pod_count += 1
            return True

    def deallocate_resources(
        self,
        node_name: str,
        cpu: str,
        memory: str
    ) -> bool:
        """Release allocated resources from a node."""
        with self._lock:
            node = self.nodes.get(node_name)
            if not node:
                return False

            cpu_millicores = ResourceRequirements.parse_cpu(cpu)
            memory_bytes = ResourceRequirements.parse_memory(memory)

            node.cpu_allocated = max(0, node.cpu_allocated - cpu_millicores)
            node.memory_allocated = max(0, node.memory_allocated - memory_bytes)
            node.pod_count = max(0, node.pod_count - 1)
            return True

    def find_best_fit_node(self, cpu: str, memory: str) -> Optional[str]:
        """
        Find best-fit node using bin-packing algorithm.
        Returns node name with least available resources after allocation.
        """
        with self._lock:
            cpu_millicores = ResourceRequirements.parse_cpu(cpu)
            memory_bytes = ResourceRequirements.parse_memory(memory)

            best_node = None
            best_remaining = float('inf')

            for node_name, node in self.nodes.items():
                if (cpu_millicores <= node.available_cpu() and
                    memory_bytes <= node.available_memory()):
                    # Remaining capacity after allocation
                    remaining = (node.available_cpu() - cpu_millicores +
                                node.available_memory() - memory_bytes)
                    if remaining < best_remaining:
                        best_remaining = remaining
                        best_node = node_name

            return best_node

    def get_stats(self) -> Dict[str, any]:
        """Get overall cluster stats."""
        with self._lock:
            total_cpu = 0
            total_memory = 0
            allocated_cpu = 0
            allocated_memory = 0
            total_pods = 0

            for node in self.nodes.values():
                total_cpu += ResourceRequirements.parse_cpu(node.spec.cpu_capacity)
                total_memory += ResourceRequirements.parse_memory(node.spec.memory_capacity)
                allocated_cpu += node.cpu_allocated
                allocated_memory += node.memory_allocated
                total_pods += node.pod_count

            return {
                'total_cpu_millicores': total_cpu,
                'total_memory_bytes': total_memory,
                'allocated_cpu_millicores': allocated_cpu,
                'allocated_memory_bytes': allocated_memory,
                'available_cpu_millicores': total_cpu - allocated_cpu,
                'available_memory_bytes': total_memory - allocated_memory,
                'total_pod_count': total_pods,
            }
