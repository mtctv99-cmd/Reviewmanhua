"""
Tests for service container functionality.

Tests service initialization and dependency injection.
"""
import pytest
from app_backend.services.service_container import ServiceContainer


def test_service_container_singleton():
    """Test that ServiceContainer is a singleton."""
    container1 = ServiceContainer.get_instance()
    container2 = ServiceContainer.get_instance()

    assert container1 is container2


def test_service_container_has_services():
    """Test that container has all required services."""
    container = ServiceContainer.get_instance()

    assert hasattr(container, 'event_hub')
    assert hasattr(container, 'project_service')
    assert hasattr(container, 'pipeline_service')
    assert hasattr(container, 'download_crop_service')
    assert hasattr(container, 'job_manager')


def test_service_container_event_hub():
    """Test event hub service."""
    container = ServiceContainer.get_instance()
    assert container.event_hub is not None


def test_service_container_project_service():
    """Test project service."""
    container = ServiceContainer.get_instance()
    assert container.project_service is not None


def test_service_container_pipeline_service():
    """Test pipeline service."""
    container = ServiceContainer.get_instance()
    assert container.pipeline_service is not None


def test_service_container_job_manager():
    """Test job manager service."""
    container = ServiceContainer.get_instance()
    assert container.job_manager is not None


def test_service_container_download_crop_service():
    """Test download crop service."""
    container = ServiceContainer.get_instance()
    assert container.download_crop_service is not None
