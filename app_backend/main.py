import os

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app_backend.api.routes import (
    assets,
    bootstrap,
    download_crop,
    health,
    jobs,
    pipeline,
    projects,
    settings,
    tools,
)


def create_app() -> FastAPI:
    app = FastAPI(
        title="MK Studio Backend",
        version="0.1.0",
        docs_url="/docs",
        redoc_url="/redoc",
    )

    # CORS configuration - restrict to specific origins for security
    allowed_origins = os.getenv(
        "ALLOWED_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173,file://"
    ).split(",")

    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-Request-ID"],
    )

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
    return app


app = create_app()
