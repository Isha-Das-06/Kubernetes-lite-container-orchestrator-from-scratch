# Architecture & Implementation Deep Dive

This document provides an in-depth view of the orchestrator's internal architecture, design decisions, and how components interact.

## System Overview

```
┌─────────────────────────────────────────────────────────────┐
│                    USER/DEVELOPER                           │
└────────────────────┬────────────────────────────────────────┘
                     │
        ┌────────────▼─────────────┐
        │  CLI Tool (klite/cli.py)  │
        │  - Parse commands         │
        │  - Call API               │
        └────────────┬──────────────┘
                     │ (HTTP REST)
        ┌────────────▼─────────────────────────┐
        │  API Server (klite/api.py)            │
        │  - POST /pods → create                │
        │  - GET /pods → list                   │
        │  - DELETE /pods/{name} → delete       │
        │  - GET /nodes → status                │
        └────────────┬──────────────────────────┘
                     │
        ┌────────────▼──────────────────────┐
        │  Storage (klite/storage.py)        │
        │  - Write desired state to disk     │
        │  - Read manifest files             │
        │  - Notify watchers of changes      │
        └────────────┬──────────────────────┘
                     │ (file notifications)
        ┌────────────▼──────────────────────────────┐
        │  Controller (klite/controller.py)          │
        │  - Watch for desired state changes       │
        │  - Compare with actual state             │
        │  - Orchestrate reconciliation            │
        └────┬──────────────────────────────────────┘
             │
        ┌────┴─────────────┬──────────────┬────────────────┐
        │                  │              │                │
   ┌────▼─────┐    ┌──────▼────┐  ┌─────▼──────┐  ┌──────▼───┐
   │ Scheduler │    │  Runtime  │  │ Network    │  │ Node     │
   │(scheduling)  │(containers)│  │(networking)│  │Mgr       │
   └────┬─────┘    └──────┬────┘  └─────┬──────┘  └──────┬───┘
        │                 │             │                │
        │        ┌────────┴─┬───────────┴────┐           │
        │        │          │                │           │
     ┌──▼──────────────────────────────────────────────────▼──┐
     │                                                        │
     │          Linux Kernel Primitives                       │
     │                                                        │
     │  ┌─────────────┐  ┌──────────────┐  ┌─────────────┐   │
     │  │ Namespaces  │  │  cgroups v2  │  │  iptables   │   │
     │  │  PID/UTS/   │  │ CPU, Memory  │  │   FORWARD   │   │
     │  │  MNT/NET    │  │   Limits     │  │   routing   │   │
     │  └─────────────┘  └──────────────┘  └─────────────┘   │
     │                                                        │
     └───────────────────────────────────────────────────────┘
```

## Component Architecture

### 1. Storage Layer (`klite/storage.py`)

**Purpose:** Persist desired state, notify watchers of changes.

```
Desired Pod Manifest
        │
        ▼
┌──────────────────┐
│  API Server      │
│  receives YAML   │
└────────┬─────────┘
         │
         ▼
┌──────────────────────────────┐
│  KVStore.set("pod-name",     │
│    {spec, status, ...})      │
└────────┬─────────────────────┘
         │
    ┌────▼──────────────┐
    │                   │
    ▼                   ▼
┌──────────────┐   ┌──────────────────┐
│ disk file:   │   │ notify_watchers()│
│ pod-name.    │   │ (triggers        │
│ json         │   │  reconcile)      │
└──────────────┘   └──────────────────┘
```

**Key Methods:**

```python
store.set(key, value)           # Write to disk
store.get(key)                  # Read from disk
store.delete(key)               # Delete from disk
store.list(prefix)              # List all matching keys
store.watch(callback)           # Register change callback
```

**Design Decisions:**

- **File-based, not DB** - Simple, visible, no dependencies
- **JSON format** - Human-readable, standard
- **Thread-safe** - Uses locks for concurrent access
- **Polling watch** - Works cross-platform (not just Linux inotify)

### 2. Scheduler (`klite/scheduler.py`)

**Purpose:** Place pods on nodes using bin-packing algorithm.

```
Pod: "my-app"
Spec: 100m CPU, 128Mi memory

         │
         ▼
    ┌─────────────────┐
    │ Find best-fit   │
    │ node (least     │
    │ remaining       │
    │ capacity)       │
    └────────┬────────┘
             │
      ┌──────┴──────────────────┐
      │                         │
  ┌───▼──┐  ┌───────┐  ┌───────▼──┐
  │node-0│  │node-1 │  │node-2    │
  │800m  │  │400m   │  │200m free │  ← BEST FIT
  └──────┘  └───────┘  └──────────┘
                        (least remaining)

Result: Pod → node-2
Update: node-2.cpu_allocated += 100m
```

**Algorithm:**

```python
def find_best_fit_node(pod):
    """
    Goal: Find node where pod fits with LEAST remaining capacity
    This packs pods tightly, leaving room for larger pods elsewhere
    """
    best_node = None
    best_remaining = infinity
    
    for node in all_nodes:
        if node.can_fit(pod):
            remaining = node.available_resources()
            if remaining < best_remaining:
                best_node = node
                best_remaining = remaining
    
    return best_node
```

**Why Bin-Packing?**

```
Strategy: FIRST-FIT (naive)
Node 0: 900m available → Pod 1 (100m) → 800m left
Node 1: 900m available → Pod 2 (100m) → 800m left
Node 2: 900m available → Pod 3 (100m) → 800m left
Node 3: 900m available → Pod 4 (800m) → 100m left
        Pod 5 (500m) → CANNOT FIT ✗

Strategy: BEST-FIT (kubernetes-lite)
Node 0: 900m available → Pod 1 (100m) → 800m left
Node 1: 900m available → Pod 2 (100m) → 800m left
Node 2: 900m available → Pod 3 (500m) → 400m left ← best fit here
Node 3: 900m available → Pod 4 (800m) → 100m left ← best fit here
        Pod 5 (100m) → CAN FIT in Node 0/1 ✓

Best-fit leaves contiguous free space, preventing fragmentation.
```

### 3. Runtime (`klite/runtime.py`)

**Purpose:** Create and manage containers in isolated namespaces.

```
┌─────────────────────────────────────────┐
│  ContainerRuntime.create_container()    │
└───────────────┬─────────────────────────┘
                │
    ┌───────────┴────────────┬─────────────┬─────────────┐
    │                        │             │             │
    ▼                        ▼             ▼             ▼
Setup cgroups         Prepare image   Setup environment  Setup namespace
─────────────         ─────────────   ─────────────────  ───────────────
cpu.max = X           image = path    env vars           unshare(CLONE_*)
memory.max = Y        command = []    HOME, PATH, etc.   NEWPID
                      args = []                          NEWUTS
                                                         NEWNET
                                                         NEWNS
                                                         NEWIPC

    │                        │             │             │
    └───────────┬────────────┴─────────────┴─────────────┘
                │
                ▼
        ┌──────────────────┐
        │  fork() process  │
        └────────┬─────────┘
                 │
    ┌────────────▼──────────────┐
    │ In child process:         │
    │ - Call unshare syscalls   │
    │ - Configure cgroup limits │
    │ - execve() the image      │
    └────────────┬──────────────┘
                 │
                 ▼
        ┌────────────────────┐
        │ Process running in │
        │ isolated namespace │
        └────────────────────┘
```

**Container States:**

```
CREATE → WAITING (cgroup setup)
              ↓
           RUNNING (process alive)
              ↓
        TERMINATED (process exited/killed)
```

**Namespace Isolation:**

```c
// What happens when container runs:
unshare(CLONE_NEWPID)    // New PID namespace
unshare(CLONE_NEWUTS)    // New hostname namespace  
unshare(CLONE_NEWNET)    // New network namespace
unshare(CLONE_NEWNS)     // New mount namespace
unshare(CLONE_NEWIPC)    // New IPC namespace

execve("/bin/bash")      // Container process starts
```

**From Container's View:**

```bash
# Inside container
$ ps aux
PID=1 (init)
PID=2 (my process)

$ hostname
my-app-0          # Set by namespace

$ ip a
1: lo (loopback)
2: veth123 (veth attached to bridge)

$ ls /proc
only see processes in this namespace
```

### 4. Networking (`klite/network.py`)

**Purpose:** Assign IPs, setup veth pairs, configure iptables for inter-pod communication.

```
Pod A (10.1.0.10)          Pod C (10.2.0.10)
      │                          │
      │ veth-a                   │ veth-c
      │                          │
┌─────▼─────────┐         ┌──────▼────────┐
│  br-node0     │         │   br-node1    │
│  10.1.0.1     │         │   10.2.0.1    │
└─────┬─────────┘         └──────┬────────┘
      │                          │
      └──────────┬───────────────┘
                 │
         ┌───────▼────────┐
         │ iptables rules:│
         │ FORWARD between│
         │ br-node0/node1 │
         └────────────────┘
```

**Subnet Assignment:**

```python
node_subnets = {
    "node-0": "10.1.0.0/24",      # 10.1.0.1-254
    "node-1": "10.2.0.0/24",      # 10.2.0.1-254
    "node-2": "10.3.0.0/24",      # 10.3.0.1-254
}

# Pod 1 on node-0: 10.1.0.10
# Pod 2 on node-0: 10.1.0.11
# Pod 3 on node-1: 10.2.0.10
```

**veth Pair Creation:**

```bash
# Create veth pair
ip link add veth-a type veth peer name veth-a-host

# One end to container namespace (happens in unshare):
ip link set veth-a netns container-ns
ip -n container-ns addr add 10.1.0.10/24 dev veth-a

# Other end to bridge:
ip link set veth-a-host master br-node0
ip link set veth-a-host up
```

**Inter-Pod Communication:**

```
Pod A → Pod C flow:
1. Pod A (10.1.0.10) sends packet to 10.2.0.10
2. veth-a moves to br-node0 bridge
3. br-node0 sees destination unknown locally
4. iptables FORWARD rule allows traffic to br-node1
5. br-node1 delivers to veth-c
6. Packet appears in Pod C ✓
```

### 5. Controller (`klite/controller.py`)

**Purpose:** Continuous reconciliation loop - ensure actual = desired state.

```
┌──────────────────────────────────┐
│  Main Reconciliation Loop         │
│  (runs every 5 seconds)           │
└───────────┬──────────────────────┘
            │
    ┌───────▼────────┐
    │ Read desired   │
    │ state from     │
    │ storage        │
    └───────┬────────┘
            │
    ┌───────▼────────────────┐
    │ For each desired pod:  │
    │ - Check if it exists   │
    │ - Check if it's running│
    │ - Compare replicas     │
    └───────┬────────────────┘
            │
    ┌───────▼────────────────────┐
    │ Three cases:               │
    │ 1. Pod doesn't exist       │
    │    → Create it             │
    │ 2. Pod exists, replicas OK │
    │    → No action             │
    │ 3. Pod exists, wrong count │
    │    → Scale up/down         │
    └───────┬────────────────────┘
            │
    ┌───────▼────────────────┐
    │ Update pod status      │
    │ (phase, replicas, etc) │
    │ Write to storage       │
    └───────────────────────┘
```

**Detailed Reconciliation for One Pod:**

```python
def reconcile_pod(desired_pod):
    actual_pod = get_actual_state(desired_pod.name)
    
    if actual_pod is None:
        # Pod doesn't exist - create it
        schedule_pod(desired_pod)
        create_containers(desired_pod)
        assign_ips(desired_pod)
        setup_networking(desired_pod)
        update_status(RUNNING)
        
    elif actual_pod.replicas != desired_pod.replicas:
        # Wrong number of replicas - scale
        if desired > actual:
            # Scale up: create more containers
            for i in range(actual, desired):
                create_container(pod, i)
        else:
            # Scale down: delete containers
            for i in range(desired, actual):
                delete_container(pod, i)
```

**State Transitions:**

```
User requests:
spec.replicas = 3

Desired state:
Pod "app" with 3 running containers

Actual state → Desired state:
0 containers → Schedule + Create container 0 → 1/3
1 container  → Create container 1              → 2/3
2 containers → Create container 2              → 3/3
3 containers → DONE (actual = desired)

If container crashes:
3 containers → 2 containers detected
2 containers → DIFFERENT from desired (3)
2 containers → Create new container → 3/3
```

### 6. API Server (`klite/api.py`)

**Purpose:** HTTP REST interface for cluster management.

```
Client Request
     │
     ▼
┌────────────────────────┐
│  Flask API Handler     │
│  /pods → list_pods()   │
│  /nodes → list_nodes() │
│  etc                   │
└────────┬───────────────┘
         │
    ┌────▼─────────────────┐
    │ Interact with:       │
    │ - Storage (get pods) │
    │ - Controller (status)│
    │ - NodeManager (cap)  │
    └────────┬─────────────┘
             │
             ▼
         ┌──────────┐
         │  JSON    │
         │ Response │
         └──────────┘
```

**Endpoint Mapping:**

```
POST   /pods              API._cmd_pod_apply()
GET    /pods              _list_pods()
GET    /pods/{name}       _get_pod()
DELETE /pods/{name}       _delete_pod()
GET    /nodes             _list_nodes()
GET    /nodes/{name}      _get_node()
GET    /status            _status()
GET    /health            _health()
```

## Data Flow Examples

### Example 1: Creating a Pod

```
User:
$ python3 main.py pod apply -f app.yaml

CLI:
1. Read app.yaml
2. Parse YAML
3. POST http://localhost:8080/pods with JSON body

API Server:
1. Receive POST /pods
2. Parse JSON
3. Create Pod object
4. store.set("pod-app", pod.to_dict())
5. Return 201 Created

Storage:
1. Write to /tmp/klite-store/pod-app.json
2. Call watchers()

Controller:
1. Receives change notification
2. read desired = store.get("pod-app")
3. actual = get_running_containers("app")
4. actual (0) != desired (N replicas)
5. schedule_pod(desired)
6. scheduler → find_best_fit_node()
7. runtime → create_containers() → start processes
8. network → assign_ips() + setup_veth()
9. Update pod status to RUNNING
10. store.set("pod-app", updated_pod)

CLI (user polls):
$ python3 main.py pod get app
GET http://localhost:8080/pods/app
API returns: phase=Running, actual_replicas=3
```

### Example 2: Scaling a Pod

```
User:
$ edit app.yaml (change replicas: 1 → 3)
$ python3 main.py pod apply -f app.yaml

Controller reconciliation:
1. desired.replicas = 3
2. actual.replicas = 1
3. 3 > 1 → Need to scale up
4. Create 2 more containers
5. Schedule each to best-fit node
6. Start each process
7. Assign IPs
8. Setup networking
9. Update actual_replicas = 3

Result:
- 3 containers running
- Spread across nodes (scheduler)
- All connected via overlay network
```

### Example 3: Pod Crash Recovery

```
Scenario: Pod container crashes (OOM)

Time 0: Pod running with 3 replicas
        actual_state = [container-a, container-b, container-c]

Time 5: One container dies (runs out of memory)
        actual_state = [container-a, container-b]

Controller reconciliation:
1. desired = 3 replicas (unchanged)
2. actual = 2 running
3. 3 != 2 → Mismatch
4. Schedule new container for replica
5. runtime → create_container()
6. Assign IP, setup networking
7. Start process
8. Update status

Time 10: actual_state = [container-a, container-b, container-new]
         actual = desired ✓
```

## Resource Management

### CPU Limits (cgroups)

```
Container request: 100m (0.1 CPU)
CPU limit: 100000 microseconds per second

If container tries 100% of host CPU:
┌──────────────────────────────┐
│ Host has 4 CPUs × 1M μs/s    │
│ = 4,000,000 μs/s total       │
│                              │
│ Container limit: 100,000 μs  │
│ = 2.5% of total              │
│                              │
│ Kernel scheduler limits it   │
│ to 2.5% usage                │
└──────────────────────────────┘
```

### Memory Limits (cgroups)

```
Container request: 128Mi = 134,217,728 bytes

If container tries to allocate 150Mi:
┌──────────────────────────────┐
│ memory.max = 134,217,728     │
│                              │
│ malloc(150Mi) requested      │
│ Allocator checks limit       │
│ 150Mi > 134Mi → DENIED       │
│ malloc() returns NULL        │
│ App gets OOM error           │
│ Kernel kills process if      │
│ no error handling            │
└──────────────────────────────┘
```

## Threading & Concurrency

```
Main Thread:
- CLI command handler
- API request handler
- Storage operations

Background Threads:
- File watcher (detects changes)
- Reconciliation loop (watches/reconciles)
- Flask API server (handles requests)

Synchronization:
- Lock on pod_status dict
- Lock on node resources
- Lock on container tracking
```

## Performance Characteristics

| Operation | Time |
|-----------|------|
| Schedule pod | < 10ms |
| Create container | 100-500ms |
| Reconciliation loop iteration | < 100ms |
| API endpoint response | < 50ms |
| Pod startup to running | 1-5 seconds |

## Failure Modes & Recovery

### Container Crashes
```
Container dies → Reconciliation detects mismatch
→ Reschedules pod → Creates new container ✓
```

### Node Runs Out of Memory
```
Can't allocate more containers
→ New pods stay PENDING
→ User can delete pods to free space
→ Or scale down existing pods
```

### Storage Corruption
```
Pod definition file deleted/corrupted
→ API still has in-memory copy
→ User can reapply manifest
→ Or manually recreate from API response
```

### Network Bridge Down
```
Veth pairs won't work
→ Pods still running (isolated)
→ Inter-pod traffic fails
→ Manual intervention needed to restart bridges
```

---

**Last Updated:** 2026  
**Status:** Educational proof-of-concept
