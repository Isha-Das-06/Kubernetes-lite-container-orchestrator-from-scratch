"""
REST API server for declarative pod management.
Provides CRUD operations for pods and read-only access to nodes.
"""
import json
import yaml
from flask import Flask, jsonify, request
from typing import Tuple, Dict, Any

from .storage import KVStore
from .controller import Controller
from .node import NodeManager
from .types import Pod, PodPhase, Node


class APIServer:
    """Flask-based REST API server."""

    def __init__(
        self,
        store: KVStore,
        controller: Controller,
        node_manager: NodeManager,
        port: int = 8080
    ):
        """Initialize API server."""
        self.store = store
        self.controller = controller
        self.node_manager = node_manager
        self.port = port
        self.app = Flask(__name__)
        self._setup_routes()

    def _setup_routes(self) -> None:
        """Setup Flask routes."""
        self.app.route('/health', methods=['GET'])(self._health)
        self.app.route('/pods', methods=['GET'])(self._list_pods)
        self.app.route('/pods', methods=['POST'])(self._create_pod)
        self.app.route('/pods/<name>', methods=['GET'])(self._get_pod)
        self.app.route('/pods/<name>', methods=['DELETE'])(self._delete_pod)
        self.app.route('/nodes', methods=['GET'])(self._list_nodes)
        self.app.route('/nodes/<name>', methods=['GET'])(self._get_node)
        self.app.route('/status', methods=['GET'])(self._status)

    def _health(self) -> Tuple[Dict[str, Any], int]:
        """Health check endpoint."""
        return jsonify({'status': 'ok'}), 200

    def _list_pods(self) -> Tuple[Dict[str, Any], int]:
        """List all pods."""
        try:
            pods = self.controller.list_pods()
            pod_list = [
                {
                    'name': pod.name,
                    'namespace': pod.namespace,
                    'phase': pod.phase.value,
                    'replicas': pod.spec.replicas,
                    'actual_replicas': pod.actual_replicas,
                    'node': pod.spec.node_name,
                    'message': pod.message,
                }
                for pod in pods.values()
            ]
            return jsonify({'items': pod_list}), 200
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    def _create_pod(self) -> Tuple[Dict[str, Any], int]:
        """Create a new pod from YAML or JSON."""
        try:
            # Try to parse as YAML first, then JSON
            content_type = request.content_type or 'application/json'

            if 'yaml' in content_type or request.path.endswith('.yaml'):
                pod_data = yaml.safe_load(request.data)
            else:
                pod_data = request.get_json()

            if not pod_data:
                return jsonify({'error': 'Empty request body'}), 400

            # Extract pod spec
            if 'metadata' in pod_data:
                # Kubernetes-like format
                name = pod_data['metadata'].get('name')
                namespace = pod_data['metadata'].get('namespace', 'default')
                spec_data = pod_data.get('spec', {})
            else:
                # Simple format
                name = pod_data.get('name')
                namespace = pod_data.get('namespace', 'default')
                spec_data = pod_data

            if not name:
                return jsonify({'error': 'Pod name is required'}), 400

            # Check if pod already exists
            existing = self.controller.get_pod_status(name)
            if existing:
                return jsonify({'error': f'Pod {name} already exists'}), 409

            # Create pod object
            from .types import PodSpec
            spec = PodSpec.from_dict(spec_data)
            pod = Pod(name=name, namespace=namespace, spec=spec)

            # Store desired state
            self.store.set(f"pod-{name}", pod.to_dict())

            return jsonify({
                'name': name,
                'namespace': namespace,
                'phase': pod.phase.value,
                'message': 'Pod created, waiting for scheduling'
            }), 201

        except Exception as e:
            return jsonify({'error': str(e)}), 400

    def _get_pod(self, name: str) -> Tuple[Dict[str, Any], int]:
        """Get a specific pod."""
        try:
            pod = self.controller.get_pod_status(name)
            if not pod:
                return jsonify({'error': f'Pod {name} not found'}), 404

            return jsonify({
                'name': pod.name,
                'namespace': pod.namespace,
                'phase': pod.phase.value,
                'replicas': pod.spec.replicas,
                'actual_replicas': pod.actual_replicas,
                'node': pod.spec.node_name,
                'message': pod.message,
                'created_at': pod.created_at,
                'container_ids': pod.container_ids,
            }), 200
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    def _delete_pod(self, name: str) -> Tuple[Dict[str, Any], int]:
        """Delete a pod."""
        try:
            pod = self.controller.get_pod_status(name)
            if not pod:
                return jsonify({'error': f'Pod {name} not found'}), 404

            # Mark for deletion
            pod.phase = PodPhase.FAILED
            self.controller._delete_pod(name)

            return jsonify({'message': f'Pod {name} deleted'}), 200
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    def _list_nodes(self) -> Tuple[Dict[str, Any], int]:
        """List all nodes."""
        try:
            nodes = self.node_manager.list_nodes()
            node_list = [
                {
                    'name': node.name,
                    'status': node.status,
                    'cpu_capacity': node.spec.cpu_capacity,
                    'memory_capacity': node.spec.memory_capacity,
                    'cpu_allocated': f"{node.cpu_allocated}m",
                    'memory_allocated': f"{node.memory_allocated}Mi",
                    'pod_count': node.pod_count,
                }
                for node in nodes.values()
            ]
            return jsonify({'items': node_list}), 200
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    def _get_node(self, name: str) -> Tuple[Dict[str, Any], int]:
        """Get a specific node."""
        try:
            node = self.node_manager.get_node(name)
            if not node:
                return jsonify({'error': f'Node {name} not found'}), 404

            return jsonify({
                'name': node.name,
                'status': node.status,
                'cpu_capacity': node.spec.cpu_capacity,
                'memory_capacity': node.spec.memory_capacity,
                'cpu_allocated': f"{node.cpu_allocated}m",
                'memory_allocated': f"{node.memory_allocated}Mi",
                'cpu_available': f"{node.available_cpu()}m",
                'memory_available': f"{node.available_memory()}Mi",
                'pod_count': node.pod_count,
            }), 200
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    def _status(self) -> Tuple[Dict[str, Any], int]:
        """Get overall cluster status."""
        try:
            stats = self.node_manager.get_stats()
            pods = self.controller.list_pods()

            return jsonify({
                'cluster': stats,
                'pods': {
                    'total': len(pods),
                    'running': sum(1 for p in pods.values() if p.phase == PodPhase.RUNNING),
                    'pending': sum(1 for p in pods.values() if p.phase == PodPhase.PENDING),
                    'failed': sum(1 for p in pods.values() if p.phase == PodPhase.FAILED),
                }
            }), 200
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    def run(self, debug: bool = False) -> None:
        """Start the API server."""
        print(f"Starting API server on port {self.port}")
        self.app.run(host='0.0.0.0', port=self.port, debug=debug, threaded=True)

    def run_threaded(self) -> None:
        """Start the API server in a background thread."""
        import threading
        thread = threading.Thread(target=lambda: self.run(debug=False), daemon=True)
        thread.start()
        return thread
