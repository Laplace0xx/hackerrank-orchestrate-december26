"""Creative inspection and recommendation generation."""

from collections import defaultdict


def video_creative_recommendations(store, scopes, as_of, tracker):
    """Inspect video segment metrics for retention drop-off and CTA engagement.
    Returns a list of creative recommendation dicts.
    """
    recs = []
    seen_ads = set()

    for scope in scopes:
        scope_id = scope['scope_id']
        deliveries = store.deliveries_for_scope(scope_id, as_of)
        for d in deliveries:
            ad_id = d['ad_id']
            if ad_id in seen_ads:
                continue
            seen_ads.add(ad_id)

            segments = store.video_segments_for_delivery(d['delivery_id'], as_of)
            for seg in segments:
                if seg['playbacks_at_start'] > 0:
                    retention = seg['playbacks_at_end'] / seg['playbacks_at_start']
                    tracker.add(
                        seg['segment_report_id'],
                        f"Video segment {seg['segment_start_ms']}-{seg['segment_end_ms']}ms for {ad_id}: "
                        f"retention {retention:.0%}, CTA clicks {seg['cta_clicks']}"
                    )
                    if retention < 0.7 and seg['cta_clicks'] and seg['cta_clicks'] > 0:
                        recs.append({
                            'ad_variant_id': ad_id,
                            'element': 'video opening',
                            'proposed_change': (
                                f"Move CTA earlier; retention {retention:.0%} in segment "
                                f"{seg['segment_start_ms']}-{seg['segment_end_ms']}ms"
                            ),
                            'reference': f"{seg['segment_start_ms']}–{seg['segment_end_ms']}ms",
                            'reason': (
                                'Viewers drop off before CTA; moving CTA earlier could improve conversions'
                            ),
                            'source_id': seg['segment_report_id'],
                        })
                        break

    return recs


def comparisons_from_ab_tests(store, scopes, as_of, tracker):
    """Build comparison entries from completed A/B tests for this case's scopes."""
    comparisons = []
    for scope in scopes:
        scope_id = scope['scope_id']
        ab_rows = store.ab_tests_for_scope(scope_id, as_of)
        comps = defaultdict(list)
        for r in ab_rows:
            comps[r['comparison_id']].append(dict(r))

        for cid, arms in comps.items():
            varied = set()
            held_fixed = set()
            for a in arms:
                varied.add(a['changed_element'])
                held_fixed.update(hf.strip() for hf in a['held_fixed'].split(','))

            tracker.add(
                cid,
                f"Completed A/B comparison {cid} in {scope_id}: {len(arms)} arms, "
                f"varied={sorted(varied)}, held_fixed={sorted(held_fixed)}"
            )

            comparisons.append({
                'status': 'analyzed',
                'comparison_id': cid,
                'arms': [a['arm_id'] for a in arms],
                'varied': sorted(varied),
                'held_fixed': sorted(held_fixed),
                'finding': (
                    f'Completed comparison {cid}: {len(arms)} arms tested in {scope_id}. '
                    f'Changed element: {", ".join(sorted(varied))}. Held fixed: {", ".join(sorted(held_fixed))}.'
                ),
            })

    return comparisons
