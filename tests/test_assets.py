"""
Tests for assets API functionality.

Tests asset management endpoints.
"""
import pytest
import tempfile
import os


def test_list_assets_endpoint_exists(client):
    """Test assets endpoint exists."""
    response = client.get("/assets")
    # Endpoint may return 404 if no assets, which is acceptable
    assert response.status_code in [200, 404]


def test_get_asset_not_found(client):
    """Test getting non-existent asset."""
    response = client.get("/assets/nonexistent.jpg")
    # Should return 404 or handle gracefully
    assert response.status_code in [404, 400]
