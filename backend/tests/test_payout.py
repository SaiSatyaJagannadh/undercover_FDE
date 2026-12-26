import pytest
from fastapi.testclient import TestClient

from backend.main import app
from signins import AGENT, as_handler


@pytest.fixture
def client():
    with TestClient(app, headers={**as_handler(), **AGENT}) as client:
        yield client


def line(description, amount, kind="item", quantity=1):
    return {
        "description": description,
        "amount": amount,
        "kind": kind,
        "quantity": quantity,
        "nights": 0,
        "hours": 0,
    }


def payout(client, policy_id, benefit, lines, paid_by_others=0):
    """The payout on the claim made under the policy: CLM-1007 is under POL-2007."""
    claim_id = policy_id.replace("POL-2", "CLM-1")
    return client.post(
        f"/api/claims/{claim_id}/payout",
        json={"benefit": benefit, "lines": lines, "paid_by_others": paid_by_others},
    )


def test_limits_others_and_the_deductible(client):
    result = payout(
        client,
        "POL-2007",
        "baggage",
        [line("Suitcase", 239.99), line("Three T-shirts", 74.97, quantity=3)],
        100,
    ).json()
    assert result["calculation"] == [
        {"step": "Suitcase, limited to $150.00", "amount": 150.0},
        {"step": "Three T-shirts", "amount": 74.97},
        {"step": "Less what others have paid or refunded", "amount": -100.0},
        {"step": "Less the deductible", "amount": -100.0},
    ]
    assert result["payout"] == 24.97
    assert result["needs_sign_off"] is False


def test_electronics_plus_raises_the_limit(client):
    laptop = [line("Laptop", 1899, "electronics")]
    plus = payout(client, "POL-2009", "baggage", laptop).json()
    plain = payout(client, "POL-2001", "baggage", laptop).json()
    assert plus["calculation"][0]["step"] == "Laptop, limited to $1,200.00"
    assert plain["calculation"][0]["step"] == "Laptop, limited to $300.00"


def test_cash_and_the_benefit_maximum(client):
    lines = [line(f"Bag {n}", 150) for n in range(6)] + [line("Cash", 400, "cash")]
    result = payout(client, "POL-2007", "baggage", lines).json()
    assert {"step": "Cash, up to $100 in all", "amount": 100.0} in result["calculation"]
    assert result["payout"] == 750.0


def test_a_large_payout_needs_sign_off(client):
    result = payout(
        client, "POL-2001", "emergency_medical", [line("Hospital", 3800, "expense")]
    ).json()
    assert result["payout"] == 3750.0
    assert result["needs_sign_off"] is True


def test_nothing_left_to_pay(client):
    result = payout(client, "POL-2007", "baggage", [line("Hat", 40)], 0).json()
    assert result["payout"] == 0
    assert result["calculation"][-1]["step"] == "Less the deductible"


def test_refusals(client):
    assert payout(client, "POL-9999", "baggage", []).status_code == 404
    assert payout(client, "POL-2001", "jewelry", []).status_code == 422
