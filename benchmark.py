#!/usr/bin/env python3
"""Benchmark core orchestrator operations."""
import time
import tempfile
from klite.node import NodeManager
from klite.scheduler import Scheduler
from klite.storage import KVStore
from klite.types import Pod, PodSpec, ContainerSpec, ResourceRequirements
from klite.network import NetworkManager


def benchmark_scheduler(num_pods=100):
    """Measure time to schedule N pods."""
    print(f"\n=== Scheduling {num_pods} pods ===")

    nm = NodeManager(num_nodes=3)
    scheduler = Scheduler(nm)

    pods = []
    for i in range(num_pods):
        spec = PodSpec(
            replicas=1,
            containers=[ContainerSpec(
                name="app",
                image="/bin/bash",
                resources=ResourceRequirements(cpu="50m", memory="64Mi")
            )]
        )
        pods.append(Pod(name=f"pod-{i}", spec=spec))

    start = time.time()
    for pod in pods:
        scheduler.schedule(pod)
    elapsed = time.time() - start

    avg_per_pod = (elapsed * 1000) / num_pods  # Convert to ms
    print(f"Total time: {elapsed*1000:.2f}ms")
    print(f"Average per pod: {avg_per_pod:.2f}ms")
    print(f"Throughput: {num_pods/elapsed:.0f} pods/sec")


def benchmark_network_assignment(num_containers=1000):
    """Measure time to assign IPs to containers."""
    print(f"\n=== Assigning IPs to {num_containers} containers ===")

    net = NetworkManager(num_nodes=3)

    containers = []
    for i in range(num_containers):
        from klite.types import Container, ContainerState
        c = Container(
            id=f"container-{i}",
            pod_name=f"pod-{i//10}",
            container_name="app",
            state=ContainerState.RUNNING,
            node_name=f"node-{i % 3}"
        )
        containers.append(c)

    start = time.time()
    for container in containers:
        net.assign_ip(container)
    elapsed = time.time() - start

    if elapsed > 0:
        avg_per_container = (elapsed * 1000) / num_containers
        print(f"Total time: {elapsed*1000:.2f}ms")
        print(f"Average per container: {avg_per_container:.3f}ms")
        print(f"Throughput: {num_containers/elapsed:.0f} containers/sec")
    else:
        print(f"Total time: < 1ms")
        print(f"Throughput: > {num_containers*1000} containers/sec")


def benchmark_storage(num_operations=100):
    """Measure storage set/get operations."""
    print(f"\n=== Storage operations ({num_operations} each) ===")

    with tempfile.TemporaryDirectory() as tmpdir:
        store = KVStore(tmpdir)

        # Benchmark writes
        start = time.time()
        for i in range(num_operations):
            store.set(f"pod-{i}", {
                "name": f"pod-{i}",
                "phase": "Running",
                "replicas": 3
            })
        write_elapsed = time.time() - start

        # Benchmark reads
        start = time.time()
        for i in range(num_operations):
            store.get(f"pod-{i}")
        read_elapsed = time.time() - start

        # Benchmark list
        start = time.time()
        store.list("pod-")
        list_elapsed = time.time() - start

        print(f"Write ({num_operations}): {write_elapsed*1000:.2f}ms ({num_operations/write_elapsed:.0f} ops/sec)")
        print(f"Read ({num_operations}): {read_elapsed*1000:.2f}ms ({num_operations/read_elapsed:.0f} ops/sec)")
        print(f"List: {list_elapsed*1000:.2f}ms")


if __name__ == "__main__":
    print("="*60)
    print("Kubernetes-lite Orchestrator Benchmark")
    print("="*60)

    try:
        benchmark_scheduler(1000)
        benchmark_network_assignment(10000)
        benchmark_storage(500)

        print("\n" + "="*60)
        print("Benchmark complete!")
        print("="*60)
    except Exception as e:
        print(f"\n[FAIL] Benchmark error: {e}")
        import traceback
        traceback.print_exc()
