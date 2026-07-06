"""Job runner abstract interface."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from typing import Any

from app_backend.jobs.models import Job


class JobRunner(ABC):
    """Interface for executing a specific job type."""

    @abstractmethod
    async def execute(
        self,
        job: Job,
        *,
        cancel_check: Callable[[], bool],
        on_progress: Callable[[int, str], Awaitable[None]],
        job_id: str = "",
    ) -> Any:
        ...
