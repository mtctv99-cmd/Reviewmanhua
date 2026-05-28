import asyncio

import pytest

from app_backend.core.ports.ai_ports import AIProviderError
from app_backend.events.hub import EventHub
from app_backend.streaming_pipeline.models import BatchLocalContext, Evidence, PermanentContext
from app_backend.streaming_pipeline.pools.base import PoolPausedError
from app_backend.streaming_pipeline.pools.summary import SummaryPoolWorker
from app_backend.streaming_pipeline.pools.vision import VisionPoolWorker
from app_backend.streaming_pipeline.service import StreamingPipelineService, _AccountRotator, _RotatingCopilotClient


class PausedVisionPoolWorker(VisionPoolWorker):
    async def _call_with_retry(self, messages, validate_fn, max_retries=1):
        raise PoolPausedError("vision", "all accounts limited")


class PausedSummaryPoolWorker(SummaryPoolWorker):
    async def _call_with_retry(self, messages, validate_fn, max_retries=1):
        raise PoolPausedError("summary", "all accounts limited")


class PartialSummaryPoolWorker(SummaryPoolWorker):
    async def _call_with_retry(self, messages, validate_fn, max_retries=1):
        response = {
            "character_registry": {
                "char_001": {
                    "id": "char_001",
                    "display_name": "Khương Thái Hằng",
                    "visual_descriptors": ["thanh niên tóc đen"],
                    "usage_rule": "can_name",
                    "character_reference_lock": "Khương Thái Hằng",
                }
            },
            "ocr_classification": [[{"text": "Đại sảnh", "type": "narration_text"}]],
        }
        validated = validate_fn(response)
        assert validated is not None
        return validated, False


class FakeManager:
    file_path = "D:/fake/project.mkstudio"


class FakeProjectService:
    manager = FakeManager()

    def list_frames(self):
        return [{"index": 165, "path": "missing.png"}]


class PausedStreamingPipelineService(StreamingPipelineService):
    def _load_settings(self, project_dir):
        return object()

    def _create_orchestrator(self, *, project_dir, settings):
        class PausedOrchestrator:
            async def run_all_batches(self, **kwargs):
                raise PoolPausedError("vision", "all accounts limited")

        return PausedOrchestrator(), []


def test_vision_pause_does_not_create_extraction_failed_evidence():
    worker = PausedVisionPoolWorker(None, EventHub(), pool_name="vision")

    async def run():
        return await worker.process_batch(
            frames=[{"index": 165, "path": "missing.png"}],
            permanent_ctx=PermanentContext.empty(),
            batch_local_ctx=BatchLocalContext.empty(),
        )

    with pytest.raises(PoolPausedError):
        asyncio.run(run())


def test_summary_pause_does_not_return_fallback_batch():
    worker = PausedSummaryPoolWorker(None, EventHub(), pool_name="summary")
    evidence = Evidence(
        frame_index=165,
        visual_event="Thanh niên bị chặn lại ở đại sảnh.",
        ocr_blocks=[],
        characters_visible=[],
        scene="Đại sảnh",
    )

    async def run():
        return await worker.process_batch(
            evidence_list=[evidence],
            unmatched_chars=[],
            permanent_ctx=PermanentContext.empty(),
        )

    with pytest.raises(PoolPausedError):
        asyncio.run(run())


def test_summary_normalizes_partial_response_instead_of_fallback():
    worker = PartialSummaryPoolWorker(None, EventHub(), pool_name="summary")
    evidence = Evidence(
        frame_index=12,
        visual_event="Thanh niên bước vào đại sảnh.",
        ocr_blocks=["Đại sảnh"],
        characters_visible=[],
        scene="Đại sảnh",
    )

    async def run():
        return await worker.process_batch(
            evidence_list=[evidence],
            unmatched_chars=[],
            permanent_ctx=PermanentContext.empty(),
        )

    updated_ctx, enriched_batch = asyncio.run(run())

    assert "char_001" in updated_ctx.character_registry
    assert enriched_batch.tempo_plan == ["medium"]
    assert enriched_batch.enriched_evidence[0].ocr_classification == [
        {"text": "Đại sảnh", "type": "narration_text"}
    ]


def test_service_returns_paused_when_orchestrator_pauses():
    service = PausedStreamingPipelineService(FakeProjectService(), EventHub())

    async def run():
        return await service.run_batch()

    result = asyncio.run(run())

    assert result["status"] == "paused"
    assert result["reason"] == "all_rate_limited"
    assert result["total_frames"] == 1
    assert result["narrations"] == []


def test_rotating_client_rate_limit_keeps_retry_loop_alive_when_all_accounts_cooling(tmp_path):
    rotator = _AccountRotator([{"id": "acc_1", "email": "one@example.com"}])
    client = _RotatingCopilotClient(
        rotator=rotator,
        pool_name="vision",
        profile_root=tmp_path,
    )
    client._active_account = {"id": "acc_1", "email": "one@example.com"}

    client.rotate_on_rate_limit()

    assert client._active_client is None
    assert client._active_account is None
    with pytest.raises(AIProviderError, match="Tất cả tài khoản"):
        client.chat_completion([])


def test_headless_login_required_rotates_to_account_with_password(tmp_path):
    class LoginRequiredClient:
        def chat_completion(self, messages, **kwargs):
            raise AIProviderError("login required", error_code="login_required", retryable=False)

        def close(self):
            return None

    rotator = _AccountRotator(
        [
            {"id": "acc_empty", "email": "empty@example.com", "password": ""},
            {"id": "acc_ready", "email": "ready@example.com", "password": "secret"},
        ]
    )
    client = _RotatingCopilotClient(
        rotator=rotator,
        pool_name="vision",
        profile_root=tmp_path,
        headless=True,
    )
    client._active_account = {"id": "acc_empty", "email": "empty@example.com", "password": ""}
    client._active_client = LoginRequiredClient()
    built = []

    def fake_build(account):
        built.append(account["id"])
        return LoginRequiredClient()

    client._build_client = fake_build

    with pytest.raises(AIProviderError, match="login required"):
        client.chat_completion([])

    assert built == ["acc_ready"]
