"""
Reconciliation controller: watches desired state and converges actual state.
This is the core loop that makes the orchestrator work.
"""
import threading
import time
import uuid
from datetime import datetime
from typing import Dict, List, Optional

from .storage import KVStore
from .scheduler import Scheduler
from .runtime import ContainerRuntime
from .network import NetworkManager
from .node import NodeManager
from .types import Pod, PodPhase


class Controller:
    """
    Main reconciliation controller.
    Watches desired state in storage and converges actual state (running containers).
    """

    def __init__(
        self,
        store: KVStore,
        scheduler: Scheduler,
        runtime: ContainerRuntime,
        network: NetworkManager,
        node_manager: NodeManager,
        sync_interval: float = 5.0
    ):
        """Initialize controller."""
        self.store = store
        self.scheduler = scheduler
        self.runtime = runtime
        self.network = network
        self.node_manager = node_manager
        self.sync_interval = sync_interval

        self._running = False
        self._loop_thread: Optional[threading.Thread] = None
        self._lock = threading.RLock()

        # Track pod status
        self.pod_status: Dict[str, Pod] = {}

    def start(self) -> None:
        """Start the reconciliation loop."""
        with self._lock:
            if self._running:
                return

            self._running = True
            self._loop_thread = threading.Thread(target=self._run_loop, daemon=True)
            self._loop_thread.start()
            print("Controller started")

    def stop(self) -> None:
        """Stop the reconciliation loop."""
        with self._lock:
            self._running = False
        if self._loop_thread:
            self._loop_thread.join(timeout=10)
        self.runtime.cleanup_all()
        print("Controller stopped")

    def _run_loop(self) -> None:
        """Main reconciliation loop."""
        print("Reconciliation loop started")
        while self._running:
            try:
                self._reconcile_once()
                time.sleep(self.sync_interval)
            except Exception as e:
                print(f"Reconciliation error: {e}")
                time.sleep(self.sync_interval)

    def _reconcile_once(self) -> None:
        """One iteration of reconciliation."""
        # Get desired state from storage
        desired_pods = self._get_desired_state()

        # Reconcile each pod
        for pod_name, pod in desired_pods.items():
            self._reconcile_pod(pod_name, pod)

        # Clean up pods that no longer have desired state
        for pod_name in list(self.pod_status.keys()):
            if pod_name not in desired_pods:
                self._delete_pod(pod_name)

    def _get_desired_state(self) -> Dict[str, Pod]:
        """Get all desired pods from storage."""
        pods = {}
        desired_data = self.store.list("pod-")
        for key, data in desired_data.items():
            try:
                pod = Pod.from_dict(data)
                pods[pod.name] = pod
            except Exception as e:
                print(f"Failed to parse pod {key}: {e}")
        return pods

    def _reconcile_pod(self, pod_name: str, desired: Pod) -> None:
        """Reconcile a single pod to desired state."""
        actual = self.pod_status.get(pod_name)

        # Pod doesn't exist yet - create it
        if not actual:
            self._create_pod(desired)
            return

        # Pod exists - check if it needs updates
        if actual.spec.replicas != desired.spec.replicas:
            # Scale the pod
            self._scale_pod(desired)
        elif actual.phase != desired.phase:
            # Phase changed (e.g., desired delete)
            if desired.phase == PodPhase.FAILED:
                self._delete_pod(pod_name)

    def _create_pod(self, pod: Pod) -> None:
        """Create a new pod and its containers."""
        pod_name = pod.name

        # Schedule pod (assign to node)
        node_name = self.scheduler.schedule(pod)
        if not node_name:
            pod.phase = PodPhase.FAILED
            pod.message = "Failed to schedule pod - insufficient resources"
            self._update_pod_status(pod)
            return

        pod.spec.node_name = node_name
        pod.phase = PodPhase.PENDING
        pod.created_at = datetime.utcnow().isoformat()

        # Create containers
        container_ids = []
        for i in range(pod.spec.replicas):
            container = self._create_container_for_pod(pod, i)
            if container:
                container_ids.append(container.id)
                # Setup networking
                ip = self.network.assign_ip(container)
                self.network.setup_veth_pair(container)
            else:
                pod.phase = PodPhase.FAILED
                pod.message = f"Failed to create replica {i}"
                self._update_pod_status(pod)
                return

        pod.container_ids = container_ids
        pod.actual_replicas = len(container_ids)
        pod.phase = PodPhase.RUNNING
        pod.message = ""
        self._update_pod_status(pod)

    def _create_container_for_pod(self, pod: Pod, replica_idx: int) -> Optional:
        """Create a single container instance for a pod."""
        if not pod.spec.containers:
            return None

        container_spec = pod.spec.containers[0]
        container_name = f"{container_spec.name}-{replica_idx}"

        container = self.runtime.create_container(
            pod_name=pod.name,
            container_name=container_name,
            image=container_spec.image,
            command=container_spec.command,
            args=container_spec.args,
            env=container_spec.env,
            cpu=container_spec.resources.cpu,
            memory=container_spec.resources.memory,
            node_name=pod.spec.node_name
        )

        return container

    def _scale_pod(self, pod: Pod) -> None:
        """Scale pod to desired number of replicas."""
        actual = self.pod_status.get(pod.name)
        if not actual:
            return

        current_replicas = actual.actual_replicas
        desired_replicas = pod.spec.replicas

        if desired_replicas > current_replicas:
            # Scale up - add more replicas
            for i in range(current_replicas, desired_replicas):
                container = self._create_container_for_pod(pod, i)
                if container:
                    actual.container_ids.append(container.id)
                    ip = self.network.assign_ip(container)
                    self.network.setup_veth_pair(container)
                    actual.actual_replicas += 1

        elif desired_replicas < current_replicas:
            # Scale down - remove replicas
            for i in range(desired_replicas, current_replicas):
                if i < len(actual.container_ids):
                    container_id = actual.container_ids[i]
                    container = self.runtime.get_container(container_id)
                    if container:
                        self.network.cleanup_container_network(container)
                        self.runtime.delete_container(container_id)
            actual.container_ids = actual.container_ids[:desired_replicas]
            actual.actual_replicas = desired_replicas

        self._update_pod_status(actual)

    def _delete_pod(self, pod_name: str) -> None:
        """Delete a pod and all its containers."""
        pod = self.pod_status.get(pod_name)
        if not pod:
            return

        # Delete all containers
        for container_id in pod.container_ids:
            container = self.runtime.get_container(container_id)
            if container:
                self.network.cleanup_container_network(container)
                self.runtime.delete_container(container_id)

        # Release scheduler resources
        self.scheduler.unschedule(pod)

        # Update status
        pod.phase = PodPhase.FAILED
        pod.actual_replicas = 0
        pod.container_ids = []
        self._update_pod_status(pod)

        # Remove from storage
        self.store.delete(f"pod-{pod_name}")

        # Remove from local tracking
        del self.pod_status[pod_name]

    def _update_pod_status(self, pod: Pod) -> None:
        """Update pod status in storage and local tracking."""
        with self._lock:
            self.pod_status[pod.name] = pod
            self.store.set(f"pod-{pod.name}", pod.to_dict())

    def get_pod_status(self, pod_name: str) -> Optional[Pod]:
        """Get current status of a pod."""
        with self._lock:
            return self.pod_status.get(pod_name)

    def list_pods(self) -> Dict[str, Pod]:
        """List all pods and their status."""
        with self._lock:
            return {k: v for k, v in self.pod_status.items()}

    def get_pod_container_count(self, pod_name: str) -> int:
        """Get count of running containers for a pod."""
        pod = self.get_pod_status(pod_name)
        if not pod:
            return 0
        return len([c for c in self.runtime.list_containers(pod_name)])
