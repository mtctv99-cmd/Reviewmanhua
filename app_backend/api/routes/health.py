import os
import psutil
from datetime import datetime, timezone

from fastapi import APIRouter, Depends

from app_backend.api.schemas.common import ApiResponse
from app_backend.dependencies import get_job_manager
from app_backend.jobs.manager import JobManager

router = APIRouter(tags=["health"])

# Track startup time
_startup_time = datetime.now(timezone.utc)


@router.get("/health", response_model=ApiResponse)
def get_health(job_manager: JobManager = Depends(get_job_manager)) -> ApiResponse:
    """
    Enhanced health check endpoint with system information.

    Returns:
        - status: Overall system status
        - service: Service name and version
        - timestamp: Current server time
        - uptime_seconds: Time since server started
        - jobs: Job queue statistics
        - system: System resource information
    """
    current_time = datetime.now(timezone.utc)
    uptime = (current_time - _startup_time).total_seconds()

    # Get job statistics
    jobs = job_manager.list_jobs()
    job_stats = {
        "total": len(jobs),
        "pending": sum(1 for j in jobs if j.get("status") == "pending"),
        "running": sum(1 for j in jobs if j.get("status") == "running"),
        "completed": sum(1 for j in jobs if j.get("status") == "completed"),
        "failed": sum(1 for j in jobs if j.get("status") == "failed"),
        "cancelled": sum(1 for j in jobs if j.get("status") == "cancelled"),
    }

    # Get system resources
    process = psutil.Process(os.getpid())
    memory_info = process.memory_info()

    system_info = {
        "memory_mb": round(memory_info.rss / 1024 / 1024, 2),
        "cpu_percent": process.cpu_percent(interval=0.1),
        "threads": process.num_threads(),
    }

    return ApiResponse(
        data={
            "status": "ok",
            "service": "mk-studio-backend",
            "version": "0.1.0",
            "timestamp": current_time.isoformat(),
            "uptime_seconds": round(uptime, 2),
            "jobs": job_stats,
            "system": system_info,
        }
    )
