"""Metric calculations and statistical estimates for campaign decisions."""

from typing import Optional


def cost_per_outcome(total_spend_usd: float, qualifying_outcomes: int):
    """Compute cost per qualifying outcome. Returns (value, status)."""
    if qualifying_outcomes > 0 and total_spend_usd > 0:
        return round(total_spend_usd / qualifying_outcomes, 2), 'confirmed'
    return None, 'unavailable'


def max_confirmed_outcomes(qualifying_outcomes: int):
    """Return the count of qualifying outcomes as the primary metric value."""
    if qualifying_outcomes > 0:
        return qualifying_outcomes, 'confirmed'
    return None, 'unavailable'


def net_value(total_spend_usd: float, qualifying_outcomes: int,
              outcome_value_usd: float, incentive_cost_usd: float):
    """Signed contribution: outcomes * value - spend - outcomes * incentive_cost."""
    if qualifying_outcomes > 0:
        return round(
            qualifying_outcomes * outcome_value_usd - total_spend_usd
            - qualifying_outcomes * incentive_cost_usd, 2
        ), 'confirmed'
    return None, 'unavailable'


def secondary_rate(numerator: int, denominator: int):
    """Compute a percentage rate from numerator/denominator.
    Returns (value_percent, status)."""
    if denominator and denominator > 0:
        return round((numerator / denominator) * 100, 2), 'confirmed'
    return None, 'unavailable'


def check_secondary_limit(value: Optional[float], operator: str, limit: float):
    """Check whether a secondary metric value meets its limit.
    Returns meets_limit: True/False/None."""
    if value is None or limit is None:
        return None
    if operator == '<=':
        return value <= limit
    if operator == '>=':
        return value >= limit
    return None


def round2(x):
    """Round to 2 decimals, returning int when whole."""
    if x is None:
        return None
    x = round(float(x), 2)
    if x == int(x):
        return int(x)
    return x
