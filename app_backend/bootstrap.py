from dataclasses import dataclass
from pathlib import Path


@dataclass(slots=True)
class BackendBootstrapConfig:
    host: str = "127.0.0.1"
    port: int = 8765
    workspace_root: Path = Path(__file__).resolve().parents[1]


CONFIG = BackendBootstrapConfig()
