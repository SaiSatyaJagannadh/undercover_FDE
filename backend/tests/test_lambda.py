from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import NullPool

from backend import db, main


def function_url_event(path: str) -> dict:
    """A request as a Lambda Function URL sends it (payload version 2.0)."""
    return {
        "version": "2.0",
        "routeKey": "$default",
        "rawPath": path,
        "rawQueryString": "",
        "headers": {"host": "app.lambda-url.us-east-1.on.aws"},
        "requestContext": {
            "accountId": "anonymous",
            "apiId": "app",
            "domainName": "app.lambda-url.us-east-1.on.aws",
            "http": {
                "method": "GET",
                "path": path,
                "protocol": "HTTP/1.1",
                "sourceIp": "203.0.113.1",
                "userAgent": "test",
            },
            "requestId": "request",
            "routeKey": "$default",
            "stage": "$default",
            "time": "25/Dec/2026:00:00:00 +0000",
            "timeEpoch": 0,
        },
        "isBase64Encoded": False,
    }


@pytest.fixture
def dashboard(tmp_path, monkeypatch):
    """A stand-in for the dashboard's build."""
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<title>UnderCover</title>")
    (tmp_path / "assets" / "app.js").write_text("console.log('app')")
    monkeypatch.setattr(main, "DASHBOARD", tmp_path)
    return tmp_path


def lambda_get(path: str) -> dict:
    # Mangum reads nothing from the context.
    return main.handler(function_url_event(path), cast("Any", SimpleNamespace()))


def test_the_lambda_handler_answers_a_function_url_without_its_startup_hook():
    reply = lambda_get("/api/health")
    assert reply["statusCode"] == 200
    assert reply["body"] == '{"status":"ok"}'


def test_the_lambda_handler_serves_the_dashboard(dashboard):
    for path in ["/", "/improvement"]:
        reply = lambda_get(path)
        assert reply["statusCode"] == 200
        assert "<title>UnderCover</title>" in reply["body"]


def test_the_backend_serves_the_dashboards_files_and_pages(dashboard):
    with TestClient(main.app) as client:
        assert client.get("/assets/app.js").text == "console.log('app')"
        assert "UnderCover" in client.get("/claims/CLM-1001").text
        assert "UnderCover" in client.get("/../secrets").text
        for method in ["GET", "POST"]:
            missing = client.request(method, "/api/nothing-here")
            assert missing.status_code == 404
            assert missing.json() == {"detail": "Not Found"}


def test_with_no_build_the_backend_runs_as_before(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DASHBOARD", tmp_path / "dist")
    with TestClient(main.app) as client:
        assert client.get("/").status_code == 404
        assert client.get("/api/health").json() == {"status": "ok"}


def test_on_lambda_a_connection_for_each_request_with_no_prepared_statements(
    monkeypatch,
):
    made = []
    monkeypatch.setattr(db, "create_engine", lambda url, **kw: made.append(kw))
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "undercover-app")
    db.make_engine.cache_clear()
    db.make_engine("postgresql+psycopg://user:pw@pooler.example:6543/postgres")
    monkeypatch.delenv("AWS_LAMBDA_FUNCTION_NAME")
    db.make_engine.cache_clear()
    db.make_engine("postgresql+psycopg://user:pw@pooler.example:5432/postgres")
    db.make_engine.cache_clear()
    on_lambda, on_a_server = made
    assert on_lambda["poolclass"] is NullPool
    assert on_lambda["connect_args"]["prepare_threshold"] is None
    assert "poolclass" not in on_a_server
    assert on_a_server["pool_size"] == db.POOL_SIZE
