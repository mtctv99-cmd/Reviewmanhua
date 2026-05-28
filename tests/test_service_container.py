"""
Tests for service container functionality.

Tests service initialization and dependency injection.
"""

import pytest

from app_backend.services.service_container import ServiceContainer


@pytest.mark.skip(
    reason="review_agent feature WIP — ServiceContainer chưa expose review_agent_engine sau remove-legacy-pipeline."
)
def test_service_container_initializes_review_agent_engine(monkeypatch):
    runtime = {
        "base_url": "http://writer.local/v1",
        "api_key": "writer-key",
        "transport_override": "auto",
        "roles": {
            "vision": {
                "provider": "builtin_copilot",
                "base_url": "builtin://copilot",
                "api_key": "",
                "transport_override": "auto",
                "model": "copilot",
                "fallback_model": "",
                "copilot_pool_size": 1,
            },
            "writer": {
                "provider": "openai_compatible",
                "base_url": "http://writer.local/v1",
                "api_key": "writer-key",
                "transport_override": "auto",
                "model": "writer-model",
                "fallback_model": "",
            },
        },
        "review_agent_models": {
            "image_prompt": "writer",
            "embedding": "embedding",
        },
    }

    monkeypatch.setattr(
        "app_backend.services.service_container.Settings.resolve_ai_runtime",
        lambda: runtime,
    )
    monkeypatch.setattr(
        "app_backend.services.service_container.Settings.resolve_review_agent_model_role",
        lambda role, _runtime=None: "writer-model",
    )

    container = ServiceContainer()

    assert container.review_agent_engine is not None
    assert container.review_agent_engine._model == "writer-model"


def test_service_container_singleton():
    """Test that ServiceContainer is a singleton."""
    container1 = ServiceContainer.get_instance()
    container2 = ServiceContainer.get_instance()

    assert container1 is container2


def test_service_container_has_services():
    """Test that container has all required services."""
    container = ServiceContainer.get_instance()

    assert hasattr(container, "event_hub")
    assert hasattr(container, "project_service")
    assert hasattr(container, "download_crop_service")
    assert hasattr(container, "job_manager")


def test_service_container_event_hub():
    """Test event hub service."""
    container = ServiceContainer.get_instance()
    assert container.event_hub is not None


def test_service_container_project_service():
    """Test project service."""
    container = ServiceContainer.get_instance()
    assert container.project_service is not None


def test_service_container_job_manager():
    """Test job manager service."""
    container = ServiceContainer.get_instance()
    assert container.job_manager is not None


def test_service_container_download_crop_service():
    """Test download crop service."""
    container = ServiceContainer.get_instance()
    assert container.download_crop_service is not None
