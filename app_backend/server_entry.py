import os
import sys
import threading
import traceback

# Force UTF-8 on stdout/stderr BEFORE any logging is configured.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

# Capture thread-level crashes (asyncio.to_thread, ThreadPoolExecutor)
_default_excepthook = threading.excepthook
def _thread_excepthook(args):
    try:
        import logging
        logging.getLogger("MKStudio.ThreadCrash").error(
            "Thread %s crashed: %s\n%s",
            args.thread.name,
            args.exc_value,
            "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)),
        )
    except Exception:
        pass
    _default_excepthook(args)
threading.excepthook = _thread_excepthook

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
