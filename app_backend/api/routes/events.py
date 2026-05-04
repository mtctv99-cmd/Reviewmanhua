from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from app_backend.api.deps import get_container

router = APIRouter(prefix="/events", tags=["events"])


@router.get("/stream")
async def event_stream():
    container = get_container()
    return StreamingResponse(
        container.event_hub.stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
