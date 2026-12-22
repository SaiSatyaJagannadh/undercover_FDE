"""The rule that keeps a new version of the claim agent or rolls it back, as in the lab.

Code, not the improver, decides: from the version's held-out scores beside the
current version's, and the business's objectives, noise and tolerance.
"""

from typing import Any

MEASURES = ["decision_accuracy", "accuracy", "cost_of_mistakes", "grade"]
MEASURES += ["cost_per_claim", "seconds_per_claim"]
RULE = (
    "A new version is kept when it meets the objectives, at least one measure"
    " improves by more than its noise and none gets worse by more than its"
    " tolerance. A version without a grade is rolled back."
)


def average(runs: list[dict[str, Any]]) -> dict[str, Any] | None:
    """A version's scores: the average of its runs' measures, None with no runs.

    A run with no graded claims has no grade; with no grade in any run, there is none.
    """
    if not runs:
        return None
    scores: dict[str, Any] = {"runs": len(runs)}
    for name in MEASURES:
        values = [run[name] for run in runs if run[name] is not None]
        scores[name] = sum(values) / len(values) if values else None
    return scores


def compare(
    new: dict[str, Any],
    old: dict[str, Any],
    noise: dict[str, Any],
    tolerance: dict[str, Any],
) -> tuple[list[str], list[str]]:
    """Which measures got better by more than the noise, and which got worse by
    more than the tolerance: accuracy and the grade as differences, cost and
    time as fractions of the old value."""
    better, worse = [], []
    for name in ["accuracy", "grade"]:
        if old[name] is None:
            continue
        if new[name] > old[name] + noise[name]:
            better.append(name)
        if new[name] < old[name] - tolerance[name]:
            worse.append(name)
    for name in ["cost_per_claim", "seconds_per_claim"]:
        if new[name] < old[name] * (1 - noise[name]):
            better.append(name)
        if new[name] > old[name] * (1 + tolerance[name]):
            worse.append(name)
    return better, worse


def keep_or_roll_back(
    new: dict[str, Any], old: dict[str, Any], settings: dict[str, Any]
) -> tuple[bool, str]:
    """Keep a new version or roll it back, by the rule, with the reason why."""
    if new["grade"] is None:
        return False, "it has no grade, since the judge graded none of its claims"
    missed = [
        name for name, floor in settings["objectives"].items() if new[name] < floor
    ]
    if missed:
        return False, f"it missed the objectives on {', '.join(missed)}"
    better, worse = compare(new, old, settings["noise"], settings["tolerance"])
    if worse:
        return False, f"{', '.join(worse)} got worse by more than the tolerance"
    if not better:
        return False, "no measure improved by more than its noise"
    return True, f"{', '.join(better)} improved by more than the noise"


def estimate(
    claims: int,
    model: str,
    highest: dict[str, float],
    current_model: str,
    models: list[dict[str, Any]],
) -> float:
    """What an evaluation is likely to cost: its claims times the highest cost per
    claim seen so far for its model. For a model with no runs yet, the current
    model's, scaled by the larger of the ratios of their prices."""
    if model in highest:
        return claims * highest[model]
    prices = {m["model"]: m for m in models}
    base = highest.get(current_model, 0.0)
    if model not in prices or current_model not in prices:
        return claims * base
    new, old = prices[model], prices[current_model]
    ratios = [
        new[price] / old[price] if old[price] else 1.0
        for price in ("input_price", "output_price")
    ]
    return claims * base * max(ratios)
