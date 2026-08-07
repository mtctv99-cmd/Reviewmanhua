import asyncio
import os
from collections.abc import Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse

# HF cache cho local embedding — phải chạy trước khi tải model embedding.
import app_backend.bootstrap  # noqa: F401
from app_backend.adapters.ai.embedding_factory import ensure_local_embedding_warmup
from app_backend.api.routes import (
    assets,
    bootstrap,
    download_crop,
    events,
    health,
    jobs,
    memory,
    pipeline,
    projects,
    render,
    settings,
    story,
    system,
    tools,
    tts,
)
from app_backend.services.omnivoice_tts import unload_omnivoice_model

_DEFAULT_ALLOWED_ORIGINS = "http://localhost:5173,http://127.0.0.1:5173"
_DEFAULT_ALLOWED_ORIGIN_REGEX = (
    r"^(https?://(localhost|127\.0\.0\.1)(:\d+)?|file://.*|app://.*|null)$"
)


def _split_env_list(raw: str) -> list[str]:
    return [item.strip() for item in raw.split(",") if item.strip()]


async def _run_embedding_warmup_background() -> None:
    try:
        await asyncio.to_thread(ensure_local_embedding_warmup)
    except Exception:
        import logging

        logging.getLogger(__name__).debug("Embedding warmup failed", exc_info=True)


async def _run_hardware_probe_background() -> None:
    try:
        from app_backend.utils.ffmpeg_locate import resolve_ffmpeg_bin, video_encoder_args

        bin_path = resolve_ffmpeg_bin()
        await asyncio.to_thread(video_encoder_args, bin_path)
    except Exception:
        import logging

        logging.getLogger(__name__).debug("Hardware probe failed", exc_info=True)


def _is_windows_client_disconnect(exc: BaseException | None) -> bool:
    return isinstance(exc, ConnectionResetError) and (
        getattr(exc, "winerror", None) == 10054 or getattr(exc, "errno", None) == 10054
    )


def _client_disconnect_exception_handler(
    previous_handler: Callable | None,
) -> Callable:
    def handle(loop: asyncio.AbstractEventLoop, context: dict) -> None:
        exc = context.get("exception")
        if _is_windows_client_disconnect(exc):
            return
        if previous_handler is not None:
            previous_handler(loop, context)
            return
        loop.default_exception_handler(context)

    return handle


@asynccontextmanager
async def _app_lifespan(app: FastAPI):
    loop = asyncio.get_running_loop()
    previous_exception_handler = loop.get_exception_handler()
    loop.set_exception_handler(_client_disconnect_exception_handler(previous_exception_handler))
    # Không block startup vì warmup local embedding có thể mất rất lâu lần đầu.
    app.state.embedding_warmup_task = asyncio.create_task(_run_embedding_warmup_background())
    app.state.hardware_probe_task = asyncio.create_task(_run_hardware_probe_background())
    try:
        yield
    finally:
        loop.set_exception_handler(previous_exception_handler)
        task = getattr(app.state, "embedding_warmup_task", None)
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        task_hw = getattr(app.state, "hardware_probe_task", None)
        if task_hw is not None and not task_hw.done():
            task_hw.cancel()
            try:
                await task_hw
            except asyncio.CancelledError:
                pass
        # Free OmniVoice singleton + accelerator memory on shutdown.
        try:
            unload_omnivoice_model()
        except Exception:
            pass


def create_app() -> FastAPI:
    app = FastAPI(
        title="MK Studio Backend",
        version="0.1.0",
        docs_url="/docs",
        redoc_url="/redoc",
        lifespan=_app_lifespan,
    )

    # Restrict CORS to local dev and trusted Electron desktop origins.
    # Packaged Electron can send either a full file:// URL or Origin: null.
    allowed_origins = _split_env_list(os.getenv("ALLOWED_ORIGINS", _DEFAULT_ALLOWED_ORIGINS))
    allowed_origin_regex = (
        os.getenv("ALLOWED_ORIGIN_REGEX", _DEFAULT_ALLOWED_ORIGIN_REGEX).strip() or None
    )

    # Middleware order matters: GZip first, then CORS
    app.add_middleware(GZipMiddleware, minimum_size=500)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_origin_regex=allowed_origin_regex,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-Request-ID"],
    )

    # Cache Control middleware for static assets
    @app.middleware("http")
    async def add_cache_headers(request: Request, call_next):
        response = await call_next(request)

        # Add cache headers for asset endpoints (images, thumbnails) if not already set by endpoint
        if request.url.path.startswith("/assets/"):
            if "Cache-Control" not in response.headers:
                response.headers["Cache-Control"] = "public, max-age=2592000, immutable"
        elif (
            request.url.path.startswith("/projects/current/frames/paginated")
            or request.url.path == "/projects/current"
        ):
            # Cache project/frame list for 5 seconds to prevent duplicate requests
            response.headers["Cache-Control"] = "private, max-age=5"

        return response

    @app.exception_handler(ValueError)
    async def handle_value_error(_request: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content={
                "ok": False,
                "data": None,
                "error": str(exc),
            },
        )

    app.include_router(health.router)
    app.include_router(bootstrap.router)
    app.include_router(assets.router)
    app.include_router(projects.router)
    app.include_router(pipeline.router)
    app.include_router(jobs.router)
    app.include_router(settings.router)
    app.include_router(tools.router)
    app.include_router(download_crop.router)
    app.include_router(tts.router)
    app.include_router(story.router)
    app.include_router(system.router)
    app.include_router(memory.router)
    app.include_router(events.router)
    app.include_router(render.router)
    return app


app = create_app()
