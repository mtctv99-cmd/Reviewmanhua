import os
import logging

import uvicorn

from app_backend.main import create_app


def _configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        force=True,
    )


def main() -> None:
    _configure_logging()
    host = os.environ.get("MK_STUDIO_BACKEND_HOST", "127.0.0.1")
    port = int(os.environ.get("MK_STUDIO_BACKEND_PORT", "8765"))
    uvicorn.run(create_app(), host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
