import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.middleware import DesktopLocalBoundaryMiddleware


@pytest.fixture
def app():
    application = FastAPI()
    application.add_middleware(DesktopLocalBoundaryMiddleware)

    @application.post("/change")
    def change():
        return {"ok": True}

    return application


def test_desktop_allows_same_origin_loopback(app):
    with TestClient(app, base_url="http://127.0.0.1:7011", client=("127.0.0.1", 50000)) as client:
        response = client.post("/change", headers={"Origin": "http://127.0.0.1:7011"})
    assert response.status_code == 200


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://example.com"},
        {"Sec-Fetch-Site": "cross-site"},
        {"Host": "example.com:7011"},
        {"Host": "127.0.0.1:9999"},
        {"X-Forwarded-For": "127.0.0.1"},
    ],
)
def test_desktop_rejects_cross_origin_rebinding_and_forwarding(app, headers):
    with TestClient(app, base_url="http://127.0.0.1:7011", client=("127.0.0.1", 50000)) as client:
        response = client.post("/change", headers=headers)
    assert response.status_code == 403


def test_desktop_rejects_non_loopback_client(app):
    with TestClient(app, base_url="http://127.0.0.1:7011", client=("192.0.2.1", 50000)) as client:
        response = client.post("/change")
    assert response.status_code == 403
