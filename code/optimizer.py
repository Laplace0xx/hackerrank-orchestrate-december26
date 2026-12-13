"""Constrained budget allocation engine."""

from typing import Optional


def allocate_budget(fundable, budget_usd: float):
    """Greedy budget allocation sorted by primary metric (best first).

    Args:
        fundable: list of candidate dicts, each with:
            - 'ad_id', 'scope_id', 'primary_value', 'primary_status',
              'max_alloc' (float), 'objective'
        budget_usd: total client budget

    Returns:
        (allocations: list of dicts, unallocated: float)
    """
    if not fundable or budget_usd <= 0:
        return [], round2(budget_usd)

    # Sort by primary metric: lower is better for cost_per_outcome,
    # higher is better for max_confirmed_outcomes and net_value
    def sort_key(c):
        pv = c['primary_value']
        if pv is None:
            return (1, 0)  # push unavailable to end
        if c.get('objective') == 'cost_per_outcome':
            return (0, pv)  # ascending: cheapest first
        return (0, -pv)  # descending: most outcomes first

    fundable_sorted = sorted(fundable, key=sort_key)

    remaining = float(budget_usd)
    allocations = []

    for c in fundable_sorted:
        if remaining <= 0:
            break
        alloc = min(c['max_alloc'], remaining)
        if alloc > 0:
            allocations.append({
                'ad_variant_id': c['ad_id'],
                'scope': {'scope_id': c['scope_id']},
                'allocation_usd': round2(alloc),
            })
            remaining -= alloc

    return allocations, round2(remaining)


def round2(x):
    if x is None:
        return None
    x = round(float(x), 2)
    if x == int(x):
        return int(x)
    return x
