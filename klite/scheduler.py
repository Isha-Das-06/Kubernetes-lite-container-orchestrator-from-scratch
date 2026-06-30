"""Bin-packing scheduler for pod placement across nodes."""
from typing import Optional
from .node import NodeManager
from .types import Pod


class Scheduler:
    """Bin-packing scheduler using first-fit-decreasing strategy."""

    def __init__(self, node_manager: NodeManager):
        """Initialize scheduler with node manager."""
        self.node_manager = node_manager

    def schedule(self, pod: Pod) -> Optional[str]:
        """
        Schedule a pod to a suitable node.
        Uses bin-packing: find node with best fit (least available resources after allocation).
        Returns node name if successful, None otherwise.
        """
        if not pod.spec.containers:
            return None

        # Get the first container's resource requirements
        container = pod.spec.containers[0]
        cpu = container.resources.cpu
        memory = container.resources.memory

        # Try to find a suitable node
        node_name = self.node_manager.find_best_fit_node(cpu, memory)

        if node_name:
            # Allocate resources on the selected node
            if self.node_manager.allocate_resources(node_name, cpu, memory):
                return node_name

        return None

    def unschedule(self, pod: Pod) -> bool:
        """Remove pod from a node, releasing resources."""
        if not pod.spec.node_name:
            return False

        if not pod.spec.containers:
            return False

        container = pod.spec.containers[0]
        cpu = container.resources.cpu
        memory = container.resources.memory

        return self.node_manager.deallocate_resources(
            pod.spec.node_name,
            cpu,
            memory
        )

    def can_schedule(self, pod: Pod) -> bool:
        """Check if a pod can be scheduled on any node."""
        if not pod.spec.containers:
            return False

        container = pod.spec.containers[0]
        cpu = container.resources.cpu
        memory = container.resources.memory

        return self.node_manager.find_best_fit_node(cpu, memory) is not None
