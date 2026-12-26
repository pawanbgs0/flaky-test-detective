import os
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from flaky_test_detective.api import create_app


@pytest.fixture(params=["sqlite", "postgres"])
def client(request, tmp_path):
    if request.param == "postgres":
        url = os.environ.get("TEST_DATABASE_URL")
        if not url:
            pytest.skip("set TEST_DATABASE_URL to a disposable PostgreSQL database")
    else:
        url = f"sqlite:///{tmp_path / 'test.db'}"
    with TestClient(create_app(url)) as http:
        yield http


@pytest.fixture
def project():
    return f"test-{uuid4().hex[:12]}"
