"""UnderCover's payout rules for an approved claim.

From section 10 of the policy wording, the plans seeded from context/plans.yaml, the
approval limit in the settings and sections 6, 7 and 10 of the claims manual.
"""

from math import ceil, inf
from typing import Any, Literal

from pydantic import BaseModel, Field

CASH_LIMIT = 100.0
HOTEL_NIGHT_LIMIT = 350.0
MEALS_PER_TRAVELER_PER_DAY = 35.0

Benefit = Literal[
    "trip_cancellation",
    "trip_interruption",
    "trip_delay",
    "baggage_delay",
    "baggage",
    "passport",
    "emergency_medical",
]

BENEFIT_MAXIMUM = {
    "trip_cancellation": "trip_cancellation_max",
    "trip_interruption": "trip_cancellation_max",
    "trip_delay": "trip_delay_max",
    "baggage_delay": "baggage_delay_max",
    "baggage": "baggage_max",
    "passport": "passport_max",
    "emergency_medical": "emergency_medical_max",
}


class Line(BaseModel):
    """One covered item or expense on a claim."""

    description: str = Field(description="What the item or expense is")
    amount: float = Field(
        description="The total claimed for the line in US dollars, before any limits"
    )
    quantity: int = Field(
        ge=1, description="How many separate items the line holds; a pair is one"
    )
    kind: Literal[
        "item", "electronics", "cash", "expense", "hotel", "meals_without_receipts"
    ] = Field(
        description=(
            "item: a belonging, or a pair or set that counts as one item. "
            "electronics: only a phone, tablet, laptop, camera or its lens, e-reader"
            " or smartwatch; any other device is an item. "
            "cash: cash that was lost or stolen. "
            "expense: any other cost with a receipt, such as a medical bill, a meal,"
            " a taxi, a fee or a prepaid trip cost. "
            "hotel: a hotel during a trip delay. "
            "meals_without_receipts: meals during a trip delay with no receipts."
        )
    )
    nights: int = Field(ge=0, description="For a hotel, the nights; otherwise 0")
    hours: float = Field(
        ge=0, description="For meals without receipts, the delay in hours; otherwise 0"
    )


class PayoutRequest(BaseModel):
    benefit: Benefit
    lines: list[Line] = Field(
        description="The covered lines of the claim, with excluded ones left out"
    )
    paid_by_others: float = Field(
        ge=0, description="What a carrier, hotel or other party paid; otherwise 0"
    )


def step(description: str, amount: float) -> dict[str, Any]:
    """One line of the calculation, rounded to the cent."""
    return {"step": description, "amount": round(amount, 2)}


def plan_of(rules: dict[str, Any], policy: dict[str, Any]) -> dict[str, Any]:
    return next(plan for plan in rules["plans"] if plan["plan"] == policy["plan"])


def electronics_plus_limit(rules: dict[str, Any]) -> float:
    add_on = next(a for a in rules["add_ons"] if a["add_on"] == "electronics_plus")
    return add_on["electronics_per_item_limit"]


def limit_for(line: Line, policy: dict[str, Any], rules: dict[str, Any]) -> float:
    """The most UnderCover pays for one line, or infinity when it has no limit."""
    plan = plan_of(rules, policy)
    travelers = len(policy["travelers"])
    match line.kind:
        case "item":
            return plan["per_item_limit"] * line.quantity
        case "electronics":
            electronics_plus = "electronics_plus" in policy["add_ons"]
            per_item = (
                electronics_plus_limit(rules)
                if electronics_plus
                else plan["per_item_limit"]
            )
            return per_item * line.quantity
        case "hotel":
            return HOTEL_NIGHT_LIMIT * ceil(travelers / 2) * line.nights
        case "meals_without_receipts":
            return MEALS_PER_TRAVELER_PER_DAY * travelers * ceil(line.hours / 24)
        case _:
            return inf


def eligible_amount(
    line: Line, policy: dict[str, Any], rules: dict[str, Any]
) -> dict[str, Any]:
    """The amount claimed for a line, or its limit if that is lower."""
    limit = limit_for(line, policy, rules)
    if line.amount > limit:
        return step(f"{line.description}, limited to ${limit:,.2f}", limit)
    return step(line.description, line.amount)


def benefit_maximum(
    policy: dict[str, Any], benefit: Benefit, rules: dict[str, Any]
) -> float:
    """The plan's maximum for a benefit, capped at the trip cost for cancellation."""
    maximum = plan_of(rules, policy)[BENEFIT_MAXIMUM[benefit]]
    if benefit in ("trip_cancellation", "trip_interruption"):
        return min(maximum, policy["trip"]["trip_cost"])
    return maximum


def work_out_payout(
    policy: dict[str, Any],
    request: PayoutRequest,
    approval_limit: float,
    rules: dict[str, Any],
) -> dict[str, Any]:
    """The calculation step by step, the payout, and whether it needs sign-off."""
    lines = request.lines
    calculation = [
        eligible_amount(line, policy, rules) for line in lines if line.kind != "cash"
    ]
    cash = sum(line.amount for line in lines if line.kind == "cash")
    if cash:
        calculation.append(
            step(f"Cash, up to ${CASH_LIMIT:,.0f} in all", min(cash, CASH_LIMIT))
        )
    total = sum(entry["amount"] for entry in calculation)

    if request.paid_by_others:
        calculation.append(
            step("Less what others have paid or refunded", -request.paid_by_others)
        )
        total -= request.paid_by_others

    if request.benefit in rules["deductible_applies_to"] and total > 0:
        deductible = min(plan_of(rules, policy)["deductible"], total)
        if deductible:
            calculation.append(step("Less the deductible", -deductible))
            total -= deductible

    maximum = benefit_maximum(policy, request.benefit, rules)
    if total > maximum:
        calculation.append(
            step(
                f"Less the amount over the maximum of ${maximum:,.0f}", maximum - total
            )
        )
        total = maximum

    if total < 0:
        calculation.append(step("Nothing is left to pay", -total))
        total = 0.0

    payout = round(total, 2)
    return {
        "calculation": calculation,
        "payout": payout,
        "needs_sign_off": payout > approval_limit,
    }
