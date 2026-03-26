"""
Tests for bootstrap functionality.

Tests bootstrap endpoint and initialization.
"""
import pytest


def test_bootstrap_endpoint(client):
    """Test bootstrap endpoint returns required data."""
    response = client.get("/bootstrap")
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is True
    assert "data" in data


def test_bootstrap_contains_tools(client):
    """Test bootstrap returns tools catalog."""
    response = client.get("/bootstrap")
    data = response.json()

    assert "tools" in data["data"]
    tools = data["data"]["tools"]
    assert isinstance(tools, list)

    # Should have some tools
    assert len(tools) > 0

    # Each tool should have required fields
    for tool in tools:
        assert "id" in tool
        assert "title" in tool


def test_bootstrap_contains_project_info(client):
    """Test bootstrap returns project info."""
    response = client.get("/bootstrap")
    data = response.json()

    assert "project" in data["data"]
    project = data["data"]["project"]
    assert isinstance(project, dict)
    assert "has_project" in project
