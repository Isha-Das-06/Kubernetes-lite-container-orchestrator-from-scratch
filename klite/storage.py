"""
File-based KV store with inotify watch support.
Stores desired state as JSON files in a directory.
"""
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional


class KVStore:
    """Simple file-based key-value store for desired state."""

    def __init__(self, data_dir: str):
        """Initialize store with a data directory."""
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._watchers: List[Callable] = []

    def _get_path(self, key: str) -> Path:
        """Get file path for a key, sanitizing for safety."""
        # Sanitize key to prevent directory traversal
        safe_key = key.replace("..", "").replace("/", "_")
        return self.data_dir / f"{safe_key}.json"

    def set(self, key: str, value: Dict[str, Any]) -> None:
        """Write key-value pair to disk."""
        with self._lock:
            path = self._get_path(key)
            path.write_text(json.dumps(value, indent=2))
            self._notify_watchers()

    def get(self, key: str) -> Optional[Dict[str, Any]]:
        """Read key-value pair from disk."""
        with self._lock:
            path = self._get_path(key)
            if not path.exists():
                return None
            return json.loads(path.read_text())

    def delete(self, key: str) -> bool:
        """Delete a key from store."""
        with self._lock:
            path = self._get_path(key)
            if path.exists():
                path.unlink()
                self._notify_watchers()
                return True
            return False

    def list(self, prefix: str = "") -> Dict[str, Any]:
        """List all keys matching prefix."""
        with self._lock:
            result = {}
            for path in self.data_dir.glob("*.json"):
                key = path.stem
                if not prefix or key.startswith(prefix):
                    try:
                        result[key] = json.loads(path.read_text())
                    except (json.JSONDecodeError, IOError):
                        pass
            return result

    def watch(self, callback: Callable[[], None]) -> None:
        """Register callback to be called on any store change."""
        self._watchers.append(callback)

    def _notify_watchers(self) -> None:
        """Call all registered watchers."""
        for watcher in self._watchers:
            try:
                watcher()
            except Exception:
                pass


class FileWatcher(threading.Thread):
    """Background thread that monitors file changes using polling."""

    def __init__(self, store: KVStore, interval: float = 1.0):
        """Initialize file watcher."""
        super().__init__(daemon=True)
        self.store = store
        self.interval = interval
        self._running = False
        self._last_mtime: Dict[Path, float] = {}

    def start(self) -> None:
        """Start watching for changes."""
        self._running = True
        super().start()

    def stop(self) -> None:
        """Stop watching for changes."""
        self._running = False

    def run(self) -> None:
        """Watch for file changes (polling-based for cross-platform support)."""
        while self._running:
            try:
                for path in self.store.data_dir.glob("*.json"):
                    try:
                        current_mtime = path.stat().st_mtime
                        last_mtime = self._last_mtime.get(path, 0)

                        if current_mtime > last_mtime:
                            self._last_mtime[path] = current_mtime
                            self.store._notify_watchers()
                    except (OSError, IOError):
                        pass

                time.sleep(self.interval)
            except Exception:
                pass
