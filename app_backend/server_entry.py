import os
import sys

# Force UTF-8 on stdout/stderr BEFORE any logging is configured.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

import uvicorn

from app_backend.core.logger import setup_logger
from app_backend.main import create_app

logger = setup_logger(__name__)


def main() -> None:
    """Start the MK Studio backend server."""
    # Setup logging for all modules
    setup_logger("app_backend", level="INFO")
    setup_logger("MKStudio", level="INFO")
    setup_logger("uvicorn", level="INFO")

    host = os.environ.get("MK_STUDIO_BACKEND_HOST", "127.0.0.1")
    port = int(os.environ.get("MK_STUDIO_BACKEND_PORT", "8765"))

    logger.info(f"Starting MK Studio Backend on {host}:{port}")
    uvicorn.run(create_app(), host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
