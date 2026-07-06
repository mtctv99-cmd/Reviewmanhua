from __future__ import annotations

import threading

from app_backend.events.hub import EventHub
from app_backend.jobs.manager import JobManager
from app_backend.services.image_workflow_service import DownloadCropService
from app_backend.services.download_series_service import DownloadSeriesService
from app_backend.services.narration_pipeline_service import NarrationPipelineService
from app_backend.services.project_service import ProjectService
from app_backend.services.render_video_service import RenderVideoService
from app_backend.services.system_capabilities import SystemCapabilitiesService
from app_backend.services.tts_service import TtsService


class ServiceContainer:
    _instance: ServiceContainer | None = None
    _lock: threading.Lock = threading.Lock()

    def __init__(self) -> None:
        self.event_hub = EventHub()
        self.project_service = ProjectService()
        self.system_capabilities = SystemCapabilitiesService()
        self.tts_service = TtsService(self.project_service)
        self.render_video_service = RenderVideoService(self.project_service, self.tts_service)
        self.narration_pipeline_service = NarrationPipelineService(
            project_service=self.project_service,
            event_hub=self.event_hub,
        )
        self.download_series_service = DownloadSeriesService()
        self.download_crop_service = DownloadCropService(
            project_service=self.project_service,
            download_series_service=self.download_series_service,
            event_hub=self.event_hub,
        )
        self.job_manager = JobManager(
            event_hub=self.event_hub,
            project_service=self.project_service,
            narration_pipeline_service=self.narration_pipeline_service,
            render_video_service=self.render_video_service,
        )

    @property
    def story_context_service(self):
        from app_backend.core.story_context_service import StoryContextService

        return StoryContextService.get_instance()

    @classmethod
    def get_instance(cls) -> ServiceContainer:
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    @classmethod
    def reset_instance(cls) -> None:
        with cls._lock:
            cls._instance = None
