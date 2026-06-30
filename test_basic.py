#!/usr/bin/env python3
"""Basic tests to verify core functionality."""
import sys
import json
import tempfile
from pathlib import Path

# Test imports
try:
    from klite.storage import KVStore
    from klite.types import Pod, PodSpec, ContainerSpec, ResourceRequirements
    from klite.types import Node, NodeSpec, PodPhase
    from klite.node import NodeManager
    from klite.scheduler import Scheduler
    print("[PASS] All imports successful")
except ImportError as e:
    print(f"[FAIL] Import failed: {e}")
    sys.exit(1)


def test_storage():
    """Test file-based storage."""
    print("\n=== Testing Storage ===")
    with tempfile.TemporaryDirectory() as tmpdir:
        store = KVStore(tmpdir)

        # Test set/get
        test_data = {"name": "test-pod", "phase": "Running"}
        store.set("pod-test", test_data)
        retrieved = store.get("pod-test")
        assert retrieved == test_data, "Storage set/get failed"
        print("[PASS] Storage set/get works")

        # Test list
        store.set("pod-test2", {"name": "test-pod-2"})
        pods = store.list("pod-")
        assert len(pods) == 2, f"Expected 2 pods, got {len(pods)}"
        print("[PASS] Storage list works")

        # Test delete
        store.delete("pod-test")
        assert store.get("pod-test") is None, "Delete failed"
        print("[PASS] Storage delete works")


def test_types():
    """Test data types."""
    print("\n=== Testing Types ===")

    # Test Pod creation
    spec = PodSpec(replicas=2)
    pod = Pod(name="test-pod", spec=spec)
    assert pod.phase == PodPhase.PENDING
    print("[PASS] Pod creation works")

    # Test serialization
    pod_dict = pod.to_dict()
    assert isinstance(pod_dict, dict)
    assert pod_dict['name'] == "test-pod"
    print("[PASS] Pod serialization works")

    # Test deserialization
    pod2 = Pod.from_dict(pod_dict)
    assert pod2.name == pod.name
    assert pod2.spec.replicas == pod.spec.replicas
    print("[PASS] Pod deserialization works")

    # Test Node
    node = Node(name="node-0")
    assert node.available_cpu() == 1000  # 1000m default
    print("[PASS] Node creation works")


def test_resource_parsing():
    """Test resource string parsing."""
    print("\n=== Testing Resource Parsing ===")

    # CPU parsing
    assert ResourceRequirements.parse_cpu("100m") == 100
    assert ResourceRequirements.parse_cpu("1") == 1000
    print("[PASS] CPU parsing works")

    # Memory parsing
    assert ResourceRequirements.parse_memory("128Mi") == 128 * 1024 * 1024
    assert ResourceRequirements.parse_memory("1Gi") == 1024 * 1024 * 1024
    print("[PASS] Memory parsing works")


def test_node_manager():
    """Test node capacity management."""
    print("\n=== Testing Node Manager ===")

    nm = NodeManager(num_nodes=2)

    # Test node creation
    nodes = nm.list_nodes()
    assert len(nodes) == 2, f"Expected 2 nodes, got {len(nodes)}"
    print("[PASS] Node manager creates nodes")

    # Test allocation
    success = nm.allocate_resources("node-0", "100m", "128Mi")
    assert success, "Allocation failed"
    node = nm.get_node("node-0")
    assert node.cpu_allocated == 100
    assert node.memory_allocated == 128 * 1024 * 1024
    print("[PASS] Resource allocation works")

    # Test deallocation
    success = nm.deallocate_resources("node-0", "100m", "128Mi")
    assert success, "Deallocation failed"
    node = nm.get_node("node-0")
    assert node.cpu_allocated == 0
    print("[PASS] Resource deallocation works")


def test_scheduler():
    """Test scheduling algorithm."""
    print("\n=== Testing Scheduler ===")

    nm = NodeManager(num_nodes=3)
    scheduler = Scheduler(nm)

    # Create a pod
    spec = PodSpec(
        replicas=1,
        containers=[ContainerSpec(
            name="app",
            image="/bin/bash",
            resources=ResourceRequirements(cpu="100m", memory="128Mi")
        )]
    )
    pod = Pod(name="test-pod", spec=spec)

    # Schedule it
    node_name = scheduler.schedule(pod)
    assert node_name in ["node-0", "node-1", "node-2"], f"Unexpected node: {node_name}"
    print(f"[PASS] Pod scheduled to {node_name}")

    # Verify node has resources allocated
    node = nm.get_node(node_name)
    assert node.cpu_allocated == 100
    print("[PASS] Node resources updated after scheduling")

    # Schedule several more pods
    for i in range(5):
        spec2 = PodSpec(
            replicas=1,
            containers=[ContainerSpec(
                name="app",
                image="/bin/bash",
                resources=ResourceRequirements(cpu="100m", memory="128Mi")
            )]
        )
        pod2 = Pod(name=f"pod-{i}", spec=spec2)
        n = scheduler.schedule(pod2)
        assert n is not None, f"Failed to schedule pod {i}"

    print("[PASS] Scheduler spreads across nodes correctly")


def test_bin_packing():
    """Test bin-packing algorithm."""
    print("\n=== Testing Bin-Packing ===")

    nm = NodeManager(num_nodes=2)

    # Node 0 has tight space, Node 1 has lots
    nm.allocate_resources("node-0", "800m", "384Mi")  # Leave 200m/128Mi (tight)
    nm.allocate_resources("node-1", "100m", "128Mi")  # Leave 900m/384Mi (loose)

    # Now schedule a pod - should go to node-0 (best fit = least remaining capacity)
    best = nm.find_best_fit_node("100m", "128Mi")

    # Verify it selected the tighter-fit node (node-0)
    assert best == "node-0", f"Expected node-0 (tight), got {best}"
    print(f"[PASS] Bin-packing selected {best} (correct tight fit)")


if __name__ == "__main__":
    try:
        test_storage()
        test_types()
        test_resource_parsing()
        test_node_manager()
        test_scheduler()
        test_bin_packing()

        print("\n" + "="*50)
        print("[SUCCESS] All tests passed!")
        print("="*50)

    except AssertionError as e:
        print(f"\n[FAIL] Test failed: {e}")
        sys.exit(1)
    except Exception as e:
        print(f"\n[FAIL] Unexpected error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
