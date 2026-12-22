from fastapi.testclient import TestClient
from sqlalchemy import text

from backend import db
from backend.main import app

client = TestClient(app)


def test_health():
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_handlers_seeded_before_sign_in_get_their_email():
    db.init()
    with db.connect() as conn:
        conn.execute(text("UPDATE handlers SET email = NULL"))
    db.init()
    with db.connect() as conn:
        emails = conn.execute(text("SELECT email FROM handlers")).scalars().all()
    assert "dana.whitfield@undercover.example" in emails
