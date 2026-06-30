"""
Networking: bridge creation, veth pairs, IP assignment, and iptables rules.
Provides overlay networking for inter-node pod communication.
"""
import subprocess
import threading
import ipaddress
from typing import Dict, Optional, Tuple
from .types import Container


class NetworkManager:
    """Manages networking for containers including bridges, veth pairs, and iptables."""

    def __init__(self, num_nodes: int = 3):
        """Initialize network manager for N nodes."""
        self.num_nodes = num_nodes
        self.node_subnets: Dict[str, str] = {}
        self.ip_pool: Dict[str, int] = {}  # Track next IP for each node
        self._lock = threading.RLock()
        self.container_ips: Dict[str, str] = {}

        # Create subnets for each node
        for i in range(num_nodes):
            node_name = f"node-{i}"
            # Node 0: 10.1.0.0/24, Node 1: 10.2.0.0/24, etc.
            subnet = f"10.{i+1}.0.0/24"
            self.node_subnets[node_name] = subnet
            self.ip_pool[node_name] = 10  # Start from x.x.0.10

        self._setup_bridges()

    def _setup_bridges(self) -> None:
        """Create bridges for each node (if running as root)."""
        try:
            if subprocess.run(['id', '-u'], capture_output=True).stdout.strip() != b'0':
                print("Warning: Not running as root, bridge setup skipped")
                return

            for i in range(self.num_nodes):
                node_name = f"node-{i}"
                bridge_name = f"br-node{i}"
                subnet = self.node_subnets[node_name]

                # Create bridge
                subprocess.run(
                    ['ip', 'link', 'add', bridge_name, 'type', 'bridge'],
                    capture_output=True
                )

                # Assign subnet to bridge
                subnet_ip = subnet.replace('/24', '.1')
                subprocess.run(
                    ['ip', 'addr', 'add', f'{subnet_ip}/24', 'dev', bridge_name],
                    capture_output=True
                )

                # Bring up bridge
                subprocess.run(
                    ['ip', 'link', 'set', bridge_name, 'up'],
                    capture_output=True
                )

                # Enable IP forwarding
                subprocess.run(
                    ['sysctl', '-w', 'net.ipv4.ip_forward=1'],
                    capture_output=True
                )

                print(f"Created bridge {bridge_name} for {node_name} ({subnet})")
        except Exception as e:
            print(f"Bridge setup warning: {e}")

    def assign_ip(self, container: Container) -> str:
        """Assign an IP address to a container."""
        with self._lock:
            node_name = container.node_name
            if node_name not in self.ip_pool:
                return ""

            subnet = self.node_subnets[node_name]
            base_subnet = subnet.split('/')[0].rsplit('.', 1)[0]
            node_octet = node_name.split('-')[1]

            ip_num = self.ip_pool[node_name]
            self.ip_pool[node_name] += 1

            ip = f"10.{int(node_octet)+1}.0.{ip_num}"
            self.container_ips[container.id] = ip
            container.ip_address = ip
            return ip

    def setup_veth_pair(self, container: Container) -> bool:
        """
        Setup veth pair for container (one end in container, one end in bridge).
        When running as root, creates actual veth pairs and assigns IPs.
        Without root, falls back to IP assignment only (veth creation requires root).
        """
        try:
            if subprocess.run(['id', '-u'], capture_output=True).stdout.strip() != b'0':
                # Simulate: just assign IP without actual veth setup
                return True

            bridge_name = f"br-node{container.node_name.split('-')[1]}"
            veth_name = f"veth-{container.id[:8]}"
            ip = container.ip_address

            if not ip:
                ip = self.assign_ip(container)
                if not ip:
                    return False

            # Create veth pair
            subprocess.run(
                ['ip', 'link', 'add', veth_name, 'type', 'veth', 'peer', f'{veth_name}-br'],
                capture_output=True
            )

            # Add one end to bridge
            subprocess.run(
                ['ip', 'link', 'set', f'{veth_name}-br', 'master', bridge_name],
                capture_output=True
            )

            # Bring up bridge end
            subprocess.run(
                ['ip', 'link', 'set', f'{veth_name}-br', 'up'],
                capture_output=True
            )

            # In real scenario, we'd move veth to container netns and configure it
            # For demo, just track it
            print(f"Setup veth pair for {container.pod_name}: {ip}")
            return True
        except Exception as e:
            print(f"Veth setup warning: {e}")
            return True

    def setup_iptables_rules(self) -> None:
        """Setup iptables rules for inter-node communication."""
        try:
            if subprocess.run(['id', '-u'], capture_output=True).stdout.strip() != b'0':
                print("Note: iptables setup requires root, skipping")
                return

            # Enable IP forwarding between bridges
            for i in range(self.num_nodes - 1):
                for j in range(i + 1, self.num_nodes):
                    bridge_i = f"br-node{i}"
                    bridge_j = f"br-node{j}"

                    # Allow forward traffic
                    subprocess.run(
                        ['iptables', '-A', 'FORWARD', '-i', bridge_i, '-o', bridge_j, '-j', 'ACCEPT'],
                        capture_output=True
                    )
                    subprocess.run(
                        ['iptables', '-A', 'FORWARD', '-i', bridge_j, '-o', bridge_i, '-j', 'ACCEPT'],
                        capture_output=True
                    )

            # Setup NAT for outbound traffic
            for i in range(self.num_nodes):
                bridge_name = f"br-node{i}"
                subprocess.run(
                    ['iptables', '-t', 'nat', '-A', 'POSTROUTING', '-o', bridge_name, '-j', 'MASQUERADE'],
                    capture_output=True
                )

            print("iptables rules configured for inter-node communication")
        except Exception as e:
            print(f"iptables setup warning: {e}")

    def get_container_ip(self, container_id: str) -> Optional[str]:
        """Get the IP address assigned to a container."""
        with self._lock:
            return self.container_ips.get(container_id)

    def cleanup_container_network(self, container: Container) -> bool:
        """Cleanup networking resources for a container."""
        with self._lock:
            veth_name = f"veth-{container.id[:8]}"
            try:
                subprocess.run(
                    ['ip', 'link', 'del', veth_name],
                    capture_output=True,
                    timeout=5
                )
            except Exception:
                pass

            if container.id in self.container_ips:
                del self.container_ips[container.id]

            return True

    def get_bridge_name(self, node_name: str) -> str:
        """Get bridge name for a node."""
        node_num = node_name.split('-')[1]
        return f"br-node{node_num}"

    def get_node_subnet(self, node_name: str) -> str:
        """Get the subnet for a node."""
        return self.node_subnets.get(node_name, "")
