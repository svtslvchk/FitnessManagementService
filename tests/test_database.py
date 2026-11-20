import os

from fastapi.testclient import TestClient
import pytest

from app.main import app


@pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="Dedicated test PostgreSQL is not configured")
def test_database_connection():
    with TestClient(app) as client:
        response = client.get("/health/db")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "database_user": "fitness_app",
    }
