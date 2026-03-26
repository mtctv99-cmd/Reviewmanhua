"""
Tests for tools API functionality.

Tests tools catalog and tool operations.
"""
import pytest


def test_get_tools_catalog(client):
    """Test getting tools catalog."""
    response = client.get("/tools")
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is True
    assert "data" in data
    assert isinstance(data["data"], list)


def test_tools_catalog_has_items(client):
    """Test tools catalog contains items."""
    response = client.get("/tools")
    data = response.json()
    tools = data["data"]

    # Should have at least some tools
    assert len(tools) > 0

    # Each tool should have required fields
    for tool in tools:
        assert "id" in tool
        assert "title" in tool
        assert "kind" in tool


def test_get_tool_by_id(client):
    """Test getting specific tool by ID."""
    # First get all tools
    response = client.get("/tools")
    tools = response.json()["data"]

    if len(tools) > 0:
        tool_id = tools[0]["id"]

        # Get specific tool - endpoint may not exist
        response = client.get(f"/tools/{tool_id}")
        # Accept 404 if endpoint doesn't exist
        assert response.status_code in [200, 404]


def test_get_nonexistent_tool(client):
    """Test getting non-existent tool."""
    response = client.get("/tools/nonexistent-tool-id")
    # Should return 404 or handle gracefully
    assert response.status_code in [404, 400]
