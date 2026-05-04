"""
Tests for API endpoints.

Tests the health check and basic API functionality.
"""


def test_health_endpoint(client):
    """Test that health endpoint returns OK with detailed info."""
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    # Health endpoint returns ApiResponse format
    assert data["ok"] is True
    assert data["data"] is not None

    # Check enhanced health data
    health_data = data["data"]
    assert health_data["status"] == "ok"
    assert health_data["service"] == "mk-studio-backend"
    assert health_data["version"] == "0.1.0"
    assert "timestamp" in health_data
    assert "uptime_seconds" in health_data
    assert health_data["uptime_seconds"] >= 0

    # Check job statistics
    assert "jobs" in health_data
    job_stats = health_data["jobs"]
    assert "total" in job_stats
    assert "pending" in job_stats
    assert "running" in job_stats
    assert "completed" in job_stats
    assert "failed" in job_stats
    assert "cancelled" in job_stats

    # Check system info
    assert "system" in health_data
    system_info = health_data["system"]
    assert "memory_mb" in system_info
    assert "cpu_percent" in system_info
    assert "threads" in system_info
    assert system_info["memory_mb"] > 0
    assert system_info["threads"] > 0


def test_cors_headers(client):
    """Test that CORS headers are set correctly."""
    response = client.options(
        "/health",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert response.status_code == 200
    assert "access-control-allow-origin" in response.headers


def test_cors_allows_packaged_electron_origins(client):
    """Packaged Electron can use file://, app://, or null origins."""
    for origin in (
        "file://",
        "file:///D:/MK%20Studio%20v1%20-%20Copy/app_desktop/dist/index.html",
        "null",
        "app://mk-studio",
    ):
        response = client.options(
            "/health",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "content-type,x-request-id",
            },
        )
        assert response.status_code == 200, origin
        assert response.headers["access-control-allow-origin"] == origin


def test_cors_allows_local_backend_ports(client):
    """Desktop/dev requests may come from local ports other than Vite's 5173."""
    response = client.options(
        "/health",
        headers={
            "Origin": "http://127.0.0.1:8765",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://127.0.0.1:8765"


def test_cors_rejects_untrusted_origin(client):
    response = client.options(
        "/health",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


def test_invalid_endpoint(client):
    """Test that invalid endpoints return 404."""
    response = client.get("/invalid-endpoint")
    assert response.status_code == 404
