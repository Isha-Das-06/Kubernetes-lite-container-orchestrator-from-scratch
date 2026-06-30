"""
Command-line interface for kubernetes-lite orchestrator.
Provides kubectl-like commands for pod and node management.
"""
import argparse
import sys
import json
import time
import requests
import yaml
from pathlib import Path
from typing import Optional
from .types import Pod, PodPhase, ContainerSpec, PodSpec, ResourceRequirements


class CLI:
    """Command-line interface."""

    def __init__(self, api_url: str = "http://localhost:8080"):
        """Initialize CLI with API server URL."""
        self.api_url = api_url

    def run(self, args: Optional[list] = None) -> int:
        """Parse and execute CLI commands."""
        parser = self._create_parser()
        parsed = parser.parse_args(args)

        try:
            if hasattr(parsed, 'func'):
                return parsed.func(parsed)
            else:
                parser.print_help()
                return 0
        except Exception as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1

    def _create_parser(self) -> argparse.ArgumentParser:
        """Create argument parser."""
        parser = argparse.ArgumentParser(
            description='Kubernetes-lite container orchestrator CLI',
            prog='klite'
        )
        parser.add_argument('--api', default='http://localhost:8080',
                          help='API server URL')

        subparsers = parser.add_subparsers(dest='command', help='Command to run')

        # Server commands
        server_parser = subparsers.add_parser('server', help='Start control plane')
        server_parser.add_argument('--port', type=int, default=8080,
                                 help='API server port')
        server_parser.set_defaults(func=self._cmd_server)

        # Pod commands
        pod_parser = subparsers.add_parser('pod', help='Manage pods')
        pod_subparsers = pod_parser.add_subparsers(dest='pod_command')

        # pod apply
        apply_parser = pod_subparsers.add_parser('apply', help='Create/update pod')
        apply_parser.add_argument('-f', '--file', required=True,
                                help='Pod manifest (YAML/JSON)')
        apply_parser.set_defaults(func=self._cmd_pod_apply)

        # pod list
        list_parser = pod_subparsers.add_parser('list', help='List pods')
        list_parser.set_defaults(func=self._cmd_pod_list)

        # pod get
        get_parser = pod_subparsers.add_parser('get', help='Get pod details')
        get_parser.add_argument('name', help='Pod name')
        get_parser.set_defaults(func=self._cmd_pod_get)

        # pod delete
        delete_parser = pod_subparsers.add_parser('delete', help='Delete pod')
        delete_parser.add_argument('name', help='Pod name')
        delete_parser.set_defaults(func=self._cmd_pod_delete)

        # Node commands
        node_parser = subparsers.add_parser('node', help='Manage nodes')
        node_subparsers = node_parser.add_subparsers(dest='node_command')

        # node list
        node_list = node_subparsers.add_parser('list', help='List nodes')
        node_list.set_defaults(func=self._cmd_node_list)

        # node describe
        node_desc = node_subparsers.add_parser('describe', help='Get node details')
        node_desc.add_argument('name', help='Node name')
        node_desc.set_defaults(func=self._cmd_node_describe)

        # Status command
        status_parser = subparsers.add_parser('status', help='Cluster status')
        status_parser.set_defaults(func=self._cmd_status)

        return parser

    def _cmd_server(self, args) -> int:
        """Start the control plane server."""
        from .storage import KVStore, FileWatcher
        from .scheduler import Scheduler
        from .runtime import ContainerRuntime
        from .network import NetworkManager
        from .node import NodeManager
        from .controller import Controller
        from .api import APIServer

        # Initialize components
        store = KVStore('/tmp/klite-store')
        node_manager = NodeManager(num_nodes=3)
        network_manager = NetworkManager(num_nodes=3)
        runtime = ContainerRuntime()
        scheduler = Scheduler(node_manager)
        controller = Controller(
            store=store,
            scheduler=scheduler,
            runtime=runtime,
            network=network_manager,
            node_manager=node_manager,
            sync_interval=2.0
        )

        # Start controller
        controller.start()

        # Setup watches
        watcher = FileWatcher(store, interval=1.0)
        store.watch(controller._reconcile_once)
        watcher.start()

        # Start API server
        api_server = APIServer(store, controller, node_manager, port=args.port)
        try:
            api_server.run(debug=False)
        except KeyboardInterrupt:
            print("\nShutting down...")
            controller.stop()
            watcher.stop()
        except Exception as e:
            print(f"Server error: {e}")
            controller.stop()
            watcher.stop()
            return 1

        return 0

    def _cmd_pod_apply(self, args) -> int:
        """Apply a pod manifest."""
        manifest_path = Path(args.file)
        if not manifest_path.exists():
            print(f"File not found: {args.file}", file=sys.stderr)
            return 1

        content = manifest_path.read_text()
        try:
            # Try YAML first, then JSON
            data = yaml.safe_load(content)
            if data is None:
                data = json.loads(content)
        except Exception as e:
            print(f"Failed to parse manifest: {e}", file=sys.stderr)
            return 1

        # Send to API
        try:
            resp = requests.post(
                f"{self.api_url}/pods",
                json=data,
                timeout=5
            )
            if resp.status_code == 201:
                result = resp.json()
                print(f"Pod '{result['name']}' created")
                print(f"Status: {result['phase']}")
                return 0
            elif resp.status_code == 409:
                print(f"Pod already exists")
                return 1
            else:
                error = resp.json().get('error', 'Unknown error')
                print(f"Error: {error}", file=sys.stderr)
                return 1
        except requests.exceptions.ConnectionError:
            print("Error: Cannot connect to API server", file=sys.stderr)
            return 1
        except Exception as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1

    def _cmd_pod_list(self, args) -> int:
        """List all pods."""
        try:
            resp = requests.get(f"{self.api_url}/pods", timeout=5)
            if resp.status_code != 200:
                print("Error retrieving pods", file=sys.stderr)
                return 1

            pods = resp.json().get('items', [])
            if not pods:
                print("No pods found")
                return 0

            print(f"{'NAME':<20} {'PHASE':<10} {'REPLICAS':<10} {'NODE':<15}")
            print("-" * 55)
            for pod in pods:
                print(f"{pod['name']:<20} {pod['phase']:<10} "
                      f"{pod['actual_replicas']}/{pod['replicas']:<8} {pod['node']:<15}")

            return 0
        except requests.exceptions.ConnectionError:
            print("Error: Cannot connect to API server", file=sys.stderr)
            return 1
        except Exception as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1

    def _cmd_pod_get(self, args) -> int:
        """Get pod details."""
        try:
            resp = requests.get(f"{self.api_url}/pods/{args.name}", timeout=5)
            if resp.status_code == 404:
                print(f"Pod '{args.name}' not found", file=sys.stderr)
                return 1
            elif resp.status_code != 200:
                print("Error retrieving pod", file=sys.stderr)
                return 1

            pod = resp.json()
            print(f"Name: {pod['name']}")
            print(f"Namespace: {pod['namespace']}")
            print(f"Phase: {pod['phase']}")
            print(f"Replicas: {pod['actual_replicas']}/{pod['replicas']}")
            print(f"Node: {pod['node']}")
            if pod['message']:
                print(f"Message: {pod['message']}")
            if pod['container_ids']:
                print(f"Containers: {', '.join(pod['container_ids'][:3])}")
            print(f"Created: {pod['created_at']}")

            return 0
        except requests.exceptions.ConnectionError:
            print("Error: Cannot connect to API server", file=sys.stderr)
            return 1
        except Exception as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1

    def _cmd_pod_delete(self, args) -> int:
        """Delete a pod."""
        try:
            resp = requests.delete(f"{self.api_url}/pods/{args.name}", timeout=5)
            if resp.status_code == 404:
                print(f"Pod '{args.name}' not found", file=sys.stderr)
                return 1
            elif resp.status_code == 200:
                print(f"Pod '{args.name}' deleted")
                return 0
            else:
                error = resp.json().get('error', 'Unknown error')
                print(f"Error: {error}", file=sys.stderr)
                return 1
        except requests.exceptions.ConnectionError:
            print("Error: Cannot connect to API server", file=sys.stderr)
            return 1
        except Exception as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1

    def _cmd_node_list(self, args) -> int:
        """List all nodes."""
        try:
            resp = requests.get(f"{self.api_url}/nodes", timeout=5)
            if resp.status_code != 200:
                print("Error retrieving nodes", file=sys.stderr)
                return 1

            nodes = resp.json().get('items', [])
            if not nodes:
                print("No nodes found")
                return 0

            print(f"{'NAME':<15} {'STATUS':<10} {'CPU':<15} {'MEMORY':<15} {'PODS':<5}")
            print("-" * 60)
            for node in nodes:
                print(f"{node['name']:<15} {node['status']:<10} "
                      f"{node['cpu_allocated']}/{node['cpu_capacity']:<12} "
                      f"{node['memory_allocated']:<15} {node['pod_count']:<5}")

            return 0
        except requests.exceptions.ConnectionError:
            print("Error: Cannot connect to API server", file=sys.stderr)
            return 1
        except Exception as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1

    def _cmd_node_describe(self, args) -> int:
        """Get node details."""
        try:
            resp = requests.get(f"{self.api_url}/nodes/{args.name}", timeout=5)
            if resp.status_code == 404:
                print(f"Node '{args.name}' not found", file=sys.stderr)
                return 1
            elif resp.status_code != 200:
                print("Error retrieving node", file=sys.stderr)
                return 1

            node = resp.json()
            print(f"Name: {node['name']}")
            print(f"Status: {node['status']}")
            print(f"CPU: {node['cpu_allocated']} / {node['cpu_capacity']}")
            print(f"Memory: {node['memory_allocated']} / {node['memory_capacity']}")
            print(f"Available CPU: {node['cpu_available']}")
            print(f"Available Memory: {node['memory_available']}")
            print(f"Pod Count: {node['pod_count']}")

            return 0
        except requests.exceptions.ConnectionError:
            print("Error: Cannot connect to API server", file=sys.stderr)
            return 1
        except Exception as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1

    def _cmd_status(self, args) -> int:
        """Get cluster status."""
        try:
            resp = requests.get(f"{self.api_url}/status", timeout=5)
            if resp.status_code != 200:
                print("Error retrieving status", file=sys.stderr)
                return 1

            data = resp.json()
            cluster = data['cluster']
            pods = data['pods']

            print("=== Cluster Status ===")
            print(f"Total CPU: {cluster['allocated_cpu_millicores']} / "
                  f"{cluster['total_cpu_millicores']}m")
            print(f"Total Memory: {cluster['allocated_memory_bytes']} / "
                  f"{cluster['total_memory_bytes']} bytes")
            print(f"Total Pods: {cluster['total_pod_count']}")

            print("\n=== Pod Status ===")
            print(f"Running: {pods['running']}")
            print(f"Pending: {pods['pending']}")
            print(f"Failed: {pods['failed']}")

            return 0
        except requests.exceptions.ConnectionError:
            print("Error: Cannot connect to API server", file=sys.stderr)
            return 1
        except Exception as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1


def main():
    """Entry point for CLI."""
    cli = CLI()
    sys.exit(cli.run())


if __name__ == '__main__':
    main()
