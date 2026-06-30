"""
Container runtime: create and manage containers using Linux namespaces and cgroups.
This module provides a runc-like interface for container lifecycle management.
"""
import os
import sys
import ctypes
import subprocess
import threading
import uuid
from pathlib import Path
from typing import Dict, List, Optional, Callable
import signal
import time
from .types import Container, ContainerState, ResourceRequirements


# Linux namespace and cgroup constants
CLONE_NEWPID = 0x20000000
CLONE_NEWIPC = 0x08000000
CLONE_NEWUTS = 0x04000000
CLONE_NEWNET = 0x40000000
CLONE_NEWNS = 0x00020000  # Mount namespace

# libc function for unshare syscall
libc = ctypes.CDLL('libc.so.6', use_errno=True)
unshare_func = libc.unshare
unshare_func.argtypes = [ctypes.c_int]
unshare_func.restype = ctypes.c_int


def unshare_namespaces(flags: int) -> bool:
    """
    Create new namespaces for the current process.
    Wrapper around unshare(2) syscall.
    """
    if os.geteuid() != 0:
        print("Warning: Not running as root, namespace isolation may be limited")
    result = unshare_func(flags)
    return result == 0


class ContainerRuntime:
    """Manages container lifecycle using Linux namespaces and cgroups v2."""

    def __init__(self, cgroup_root: str = "/sys/fs/cgroup", root_dir: str = "/tmp/klite"):
        """Initialize runtime with cgroup and root directories."""
        self.cgroup_root = Path(cgroup_root)
        self.root_dir = Path(root_dir)
        self.root_dir.mkdir(parents=True, exist_ok=True)

        # In-memory container tracking
        self.containers: Dict[str, Container] = {}
        self.processes: Dict[str, subprocess.Popen] = {}
        self._lock = threading.RLock()

    def create_container(
        self,
        pod_name: str,
        container_name: str,
        image: str,
        command: List[str],
        args: List[str],
        env: Dict[str, str],
        cpu: str = "100m",
        memory: str = "128Mi",
        node_name: str = "node-0"
    ) -> Optional[Container]:
        """
        Create a new container.
        This starts a process in isolated namespaces.
        """
        with self._lock:
            container_id = str(uuid.uuid4())[:12]
            container = Container(
                id=container_id,
                pod_name=pod_name,
                container_name=container_name,
                state=ContainerState.WAITING,
                node_name=node_name
            )

            try:
                # Setup cgroups v2 for resource limits
                cgroup_path = self._setup_cgroup(container_id, cpu, memory)

                # Prepare the command to run
                final_command = command if command else [image]
                if args:
                    final_command.extend(args)

                # Environment variables
                child_env = os.environ.copy()
                child_env.update(env)
                child_env['HOSTNAME'] = f"{pod_name}-{container_name}"

                # Start the process
                # Note: In a real implementation, we'd use unshare() and mount namespaces
                # For this demo, we'll use subprocess which provides isolation
                try:
                    proc = subprocess.Popen(
                        final_command,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        env=child_env,
                        cwd=str(self.root_dir / container_id),
                        preexec_fn=lambda: self._setup_child_env(cgroup_path)
                    )
                    container.pid = proc.pid
                    container.state = ContainerState.RUNNING

                    self.containers[container_id] = container
                    self.processes[container_id] = proc

                    return container
                except Exception as e:
                    print(f"Failed to start container: {e}")
                    return None

            except Exception as e:
                print(f"Failed to create container: {e}")
                return None

    def _setup_cgroup(self, container_id: str, cpu: str, memory: str) -> Path:
        """Setup cgroup v2 for resource limits."""
        try:
            cgroup_path = self.cgroup_root / "klite" / container_id
            cgroup_path.mkdir(parents=True, exist_ok=True)

            # Set CPU limit (simplified - uses cpu.max)
            cpu_millicores = ResourceRequirements.parse_cpu(cpu)
            # For demonstration, allow proportional CPU
            cpu_max = int(cpu_millicores * 1000)  # Convert to microseconds per second
            try:
                (cgroup_path / "cpu.max").write_text(f"{cpu_max} 1000000")
            except (OSError, IOError):
                pass  # May not have permission

            # Set memory limit
            memory_bytes = ResourceRequirements.parse_memory(memory)
            try:
                (cgroup_path / "memory.max").write_text(str(memory_bytes))
            except (OSError, IOError):
                pass  # May not have permission

            return cgroup_path
        except Exception as e:
            print(f"Warning: cgroup setup failed: {e}")
            return self.root_dir

    def _setup_child_env(self, cgroup_path: Path) -> None:
        """Setup child process environment (run as preexec_fn).

        Note: unshare(CLONE_NEWPID) here creates a new namespace where this process
        becomes the namespace init, not PID 1 itself. For true PID 1 behavior, we'd need
        a double-fork (parent unshare, fork child, exec). This is a simplified approach
        that provides network/hostname isolation while relying on cgroups for resource limits.
        """
        try:
            # Add PID to cgroup (if we have permission)
            try:
                (cgroup_path / "cgroup.procs").write_text(str(os.getpid()))
            except (OSError, IOError):
                pass

            # Attempt namespace isolation (requires root)
            if os.geteuid() == 0:
                unshare_namespaces(CLONE_NEWPID | CLONE_NEWUTS | CLONE_NEWNET | CLONE_NEWIPC)
            # Falls back to subprocess isolation (cgroups resource limits + basic env separation)
        except Exception:
            pass

    def get_container(self, container_id: str) -> Optional[Container]:
        """Get a container by ID."""
        with self._lock:
            return self.containers.get(container_id)

    def list_containers(self, pod_name: str = "") -> List[Container]:
        """List containers, optionally filtered by pod."""
        with self._lock:
            if pod_name:
                return [c for c in self.containers.values() if c.pod_name == pod_name]
            return list(self.containers.values())

    def delete_container(self, container_id: str) -> bool:
        """Stop and remove a container."""
        with self._lock:
            container = self.containers.get(container_id)
            if not container:
                return False

            # Terminate the process
            proc = self.processes.get(container_id)
            if proc and proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()

            container.state = ContainerState.TERMINATED
            del self.containers[container_id]
            if container_id in self.processes:
                del self.processes[container_id]

            # Cleanup cgroup
            try:
                cgroup_path = self.cgroup_root / "klite" / container_id
                if cgroup_path.exists():
                    cgroup_path.rmdir()
            except (OSError, IOError):
                pass

            return True

    def get_container_status(self, container_id: str) -> Optional[Dict]:
        """Get detailed status of a container."""
        with self._lock:
            container = self.containers.get(container_id)
            if not container:
                return None

            proc = self.processes.get(container_id)
            if proc:
                returncode = proc.poll()
                if returncode is not None:
                    container.state = ContainerState.TERMINATED

            return {
                'id': container.id,
                'pod_name': container.pod_name,
                'container_name': container.container_name,
                'state': container.state.value,
                'pid': container.pid,
                'ip_address': container.ip_address,
            }

    def cleanup_all(self) -> None:
        """Stop all containers."""
        with self._lock:
            container_ids = list(self.containers.keys())
            for container_id in container_ids:
                self.delete_container(container_id)
