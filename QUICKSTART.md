# Quick Start Guide

Get Kubernetes-lite running in 5 minutes.

## Prerequisites

```bash
# Ubuntu/Debian
sudo apt-get update
sudo apt-get install -y python3 python3-pip

# Fedora/RHEL
sudo dnf install -y python3 python3-pip
```

## Installation

```bash
# Clone/navigate to project
cd "Kubernetes-lite container orchestrator from scratch"

# Install dependencies
pip install -r requirements.txt
```

## Run the System

### Terminal 1: Start the Control Plane

```bash
sudo python3 main.py server --port 8080
```

You should see:
```
Controller started
Reconciliation loop started
Starting API server on port 8080
```

### Terminal 2: Create Your First Pod

```bash
# Apply a simple pod
python3 main.py pod apply -f examples/simple-pod.yaml

# Check status
python3 main.py pod list

# Get detailed info
python3 main.py pod get hello-world
```

### Terminal 3: Monitor the System

```bash
# Check nodes
python3 main.py node list

# Get cluster status
python3 main.py status

# Watch pods (run repeatedly)
while true; do
  clear
  python3 main.py pod list
  sleep 2
done
```

## Common Commands

```bash
# List all pods
python3 main.py pod list

# Get pod details
python3 main.py pod get <pod-name>

# Delete a pod
python3 main.py pod delete <pod-name>

# List nodes
python3 main.py node list

# Node details
python3 main.py node describe <node-name>

# Cluster status
python3 main.py status
```

## Create Your Own Pod

Create `my-app.yaml`:

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: my-custom-app
spec:
  replicas: 2
  containers:
  - name: worker
    image: /bin/bash
    command: ["/bin/bash"]
    args:
    - "-c"
    - "while true; do echo 'Worker running'; sleep 10; done"
    resources:
      cpu: 100m
      memory: 64Mi
    env:
      APP_NAME: "my-app"
      LOG_LEVEL: "debug"
```

Apply it:

```bash
python3 main.py pod apply -f my-app.yaml
python3 main.py pod get my-custom-app
```

## Example Workflows

### 1. Scale an Application

```bash
# Create with 1 replica
python3 main.py pod apply -f examples/simple-pod.yaml

# Update the YAML to have 3 replicas:
# spec:
#   replicas: 3

# Reapply (controller will add 2 more)
python3 main.py pod apply -f examples/simple-pod.yaml

# Verify all 3 are running
python3 main.py pod get hello-world
```

### 2. Observe Scheduling

```bash
# Create pod with high resource requirements
cat > big-pod.yaml <<EOF
apiVersion: v1
kind: Pod
metadata:
  name: resource-heavy
spec:
  replicas: 3
  containers:
  - name: compute
    image: /bin/sleep
    args: ["3600"]
    resources:
      cpu: 200m
      memory: 256Mi
EOF

python3 main.py pod apply -f big-pod.yaml

# Check which nodes got it
python3 main.py pod get resource-heavy
python3 main.py node list
```

### 3. Clean Up

```bash
# Delete a pod
python3 main.py pod delete my-custom-app

# Verify deletion
python3 main.py pod get my-custom-app  # Should show not found
```

## Troubleshooting

### API Connection Refused

```bash
# Make sure server is running
ps aux | grep "main.py server"

# Check port 8080 is listening
sudo netstat -tlnp | grep 8080
```

### Pod Stuck in Pending

```bash
# Check node resources
python3 main.py node list

# Pod might not fit on any node
# Either delete other pods or create smaller pod
```

### Pod Not Running

```bash
# Check the message
python3 main.py pod get <pod-name>

# Common issues:
# - Invalid image path (must exist on host)
# - Insufficient resources on any node
# - Command doesn't exist
```

## Next Steps

1. Read the [full README](README.md) for architecture details
2. Review example manifests in `examples/`
3. Study the code in `klite/` to understand how it works
4. Try the test suite: `python3 test_basic.py`

## Key Files

- `klite/controller.py` - Core reconciliation loop
- `klite/scheduler.py` - Pod placement algorithm
- `klite/runtime.py` - Container execution
- `klite/network.py` - Pod networking
- `klite/api.py` - REST API server
- `klite/cli.py` - Command-line tool

## What's Happening Behind the Scenes?

1. **API Server** receives your `pod apply` request
2. **Storage** persists the desired state to disk
3. **Controller** watches for changes every 5 seconds
4. **Scheduler** finds best-fit nodes for new pods
5. **Runtime** creates containers in isolated namespaces
6. **Network** assigns IPs and sets up bridges
7. **Reconciliation** ensures actual state = desired state

All in ~2000 lines of Python!
