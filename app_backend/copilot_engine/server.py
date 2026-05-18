import os

import uvicorn
from fastapi import FastAPI, HTTPException

from app_backend.copilot_engine.service import CopilotEngine, build_models_response


def create_app(engine: CopilotEngine | None = None) -> FastAPI:
    app = FastAPI(title="MK Studio Copilot Engine", version="0.1.0")
    app.state.copilot_engine = engine or CopilotEngine()

    @app.get("/")
    def root() -> dict:
        return {"app": "MK Studio Copilot Engine", "status": "running"}

    @app.get("/health")
    def health() -> dict:
        return {"ok": True, "status": "ready"}

    @app.get("/api/status")
    def status() -> dict:
        return app.state.copilot_engine.status()

    @app.get("/v1/models")
    def list_models() -> dict:
        return build_models_response()

    @app.post("/v1/chat/completions")
    async def chat_completions(payload: dict) -> dict:
        try:
            return await app.state.copilot_engine.complete_chat(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    return app


app = create_app()


def main() -> None:
    host = os.environ.get("MK_STUDIO_COPILOT_HOST", "127.0.0.1")
    port = int(os.environ.get("MK_STUDIO_COPILOT_PORT", "8001"))
    uvicorn.run("app_backend.copilot_engine.server:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    main()
