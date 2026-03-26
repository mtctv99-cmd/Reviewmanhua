"""
Tests for pipeline service functionality.

Tests pipeline execution and frame processing.
"""
import pytest
from unittest.mock import Mock
from app_backend.services.pipeline_service import PipelineService
from app_backend.services.project_service import ProjectService


def test_pipeline_service_initialization():
    """Test that PipelineService initializes correctly."""
    project_service = ProjectService()
    pipeline = PipelineService(project_service=project_service)

    assert pipeline is not None
    assert hasattr(pipeline, 'project_service')


def test_pipeline_service_has_required_methods():
    """Test that PipelineService has required methods."""
    project_service = ProjectService()
    pipeline = PipelineService(project_service=project_service)

    # Check for expected methods
    assert hasattr(pipeline, 'run_frame')
    assert hasattr(pipeline, 'run_batch')
    assert callable(getattr(pipeline, 'run_frame', None))
    assert callable(getattr(pipeline, 'run_batch', None))


def test_pipeline_service_with_project_service():
    """Test pipeline service integration with project service."""
    project_service = ProjectService()
    pipeline = PipelineService(project_service=project_service)

    assert pipeline.project_service is project_service
