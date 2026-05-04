import os
import sys
from dataclasses import dataclass, field
from pathlib import Path


def _resolve_workspace_root() -> Path:
    """Repo root in dev; overridden via MK_STUDIO_WORKSPACE_ROOT when packaged."""
    env = os.environ.get("MK_STUDIO_WORKSPACE_ROOT")
    if env:
        return Path(env).resolve()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


@dataclass(slots=True)
class BackendBootstrapConfig:
    host: str = "127.0.0.1"
    port: int = 8765
    workspace_root: Path = field(default_factory=_resolve_workspace_root)


CONFIG = BackendBootstrapConfig()
