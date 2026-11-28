import pytest
from fastapi.testclient import TestClient

from boltagon_hoard.main import create_app

BASE_URL = "http://127.0.0.1:5253"


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch):
    monkeypatch.setenv("HOARD_EVENTS", "0")
    monkeypatch.delenv("BOLTAGON_TOKEN_FILE", raising=False)
    monkeypatch.delenv("CYRANO_TOKEN_FILE", raising=False)
    monkeypatch.setenv("BOLTAGON_STT_ENABLED", "0")
    monkeypatch.setenv("BOLTAGON_STT_PREWARM", "0")
    monkeypatch.setenv("HOARD_HUB_URL", "http://127.0.0.1:1")


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(data_dir=tmp_path), base_url=BASE_URL) as test_client:
        yield test_client
