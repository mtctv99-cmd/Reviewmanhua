from typing import Any

from pydantic import BaseModel, Field


class ApiResponse(BaseModel):
    ok: bool = True
    data: Any = None
    error: str | None = None


class JobAccepted(BaseModel):
    job_id: str = Field(..., description="Unique job id")
    status: str = Field(..., description="Initial job state")
