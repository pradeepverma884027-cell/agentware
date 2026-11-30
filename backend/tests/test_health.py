import pytest
from fastapi.testclient import TestClient
from app.main import app


client = TestClient(app)


def test_health_check():
    """Test that /health returns ok."""
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ingest_endpoint_exists():
    """Test that ingest endpoint exists (returns 401 without auth)."""
    response = client.post("/api/v1/ingest/email", json={"raw_email": "test"})
    # Should return 401 because no auth header
    assert response.status_code == 401