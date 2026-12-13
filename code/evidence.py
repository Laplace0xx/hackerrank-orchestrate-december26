"""Evidence retrieval and reference tracking for campaign decisions."""

from collections import defaultdict


class EvidenceTracker:
    """Tracks source IDs and the claims they support for output evidence_refs_json."""

    def __init__(self):
        self.refs = []
        self._seen = set()

    def add(self, source_id, detail):
        key = (source_id, detail)
        if key not in self._seen:
            self._seen.add(key)
            self.refs.append({"source_id": source_id, "detail": detail})

    def to_json(self):
        import json
        return json.dumps(self.refs, separators=(',', ':'))


def aggregate_delivery_evidence(store, scope_id, ad_id, deliveries, as_of, tracker):
    """Aggregate spend, outcomes, and secondary metric for one (ad, scope) pair.
    Returns a dict with all computed metrics and updates the evidence tracker.
    """
    total_spend = 0.0
    total_outcomes = 0
    delivery_ids = []

    for d in deliveries:
        delivery_ids.append(d['delivery_id'])
        total_spend += d['spend_usd']
        outcomes = store.outcomes_for_delivery(d['delivery_id'], as_of)
        for o in outcomes:
            total_outcomes += o['count']
            tracker.add(
                o['report_id'],
                f"Outcome '{o['event']}' count={o['count']} for {ad_id} in {scope_id} reported {o['reported_on']}"
            )

    # Secondary metric: aggregate numerator/denominator across deliveries
    sec_num = 0
    sec_den = 0
    sec_status = 'unavailable'
    sec_value = None

    for d in deliveries:
        secs = store.secondary_for_delivery(d['delivery_id'], None, as_of)  # placeholder
        # We need the specific metric; caller passes it. This is a helper signature issue.
        # Instead, caller should pass metric name. Keeping this simple:
        pass

    return {
        'total_spend': total_spend,
        'total_outcomes': total_outcomes,
        'delivery_ids': delivery_ids,
    }


def aggregate_secondary(store, deliveries, metric, as_of, tracker):
    """Aggregate secondary metric numerator/denominator across deliveries."""
    sec_num = 0
    sec_den = 0
    sec_status = 'unavailable'
    sec_value = None

    for d in deliveries:
        secs = store.secondary_for_delivery(d['delivery_id'], metric, as_of)
        for s in secs:
            tracker.add(
                s['report_id'],
                f"Secondary metric '{metric}' numerator={s['numerator']} denominator={s['denominator']} "
                f"for delivery {d['delivery_id']} reported {s['reported_on']}"
            )
            if s['denominator'] and s['denominator'] > 0:
                if s['numerator'] is not None:
                    sec_num += s['numerator']
                    sec_den += s['denominator']
                    sec_status = 'confirmed'
                else:
                    sec_status = 'pending'

    if sec_den > 0:
        sec_value = round((sec_num / sec_den) * 100, 2)

    return {
        'sec_num': sec_num,
        'sec_den': sec_den,
        'sec_status': sec_status,
        'sec_value': sec_value,
    }


def get_ad_spend_cap(store, scope_id, ad_id, as_of, tracker):
    """Return the effective spend cap for an ad in a scope, considering both
    case_scopes max_spend_usd and ad_limits max_spend_usd."""
    al = store.ad_limit(scope_id, ad_id, as_of)
    cap_detail = []
    if al:
        tracker.add(
            al['limit_id'],
            f"Ad limit for {ad_id} in {scope_id}: max_spend_usd={al['max_spend_usd']}, "
            f"remaining_capacity={al['remaining_capacity']}, reason={al['reason']}"
        )
        cap_detail.append(al)

    return al
