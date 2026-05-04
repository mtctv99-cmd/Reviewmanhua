"""
Tests for jobs API endpoints.

Tests job listing, retrieval, and management operations.
"""

import pytest


def test_list_jobs_empty(client):
    """Test listing jobs when no jobs exist."""
    response = client.get("/jobs")
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is True
    assert "data" in data
    assert isinstance(data["data"], list)


def test_get_job_not_found(client):
    """Test getting a job that doesn't exist."""
    response = client.get("/jobs/nonexistent-job-id")
    assert response.status_code == 404
    data = response.json()
    assert "detail" in data


@pytest.mark.asyncio
async def test_cancel_job_not_found(client):
    """Test cancelling a job that doesn't exist."""
    response = client.post("/jobs/nonexistent-job-id/cancel")
    assert response.status_code == 404
    data = response.json()
    assert "detail" in data


@pytest.mark.asyncio
async def test_retry_job_not_found(client):
    """Test retrying a job that doesn't exist."""
    response = client.post("/jobs/nonexistent-job-id/retry")
    assert response.status_code == 404
    data = response.json()
    assert "detail" in data
