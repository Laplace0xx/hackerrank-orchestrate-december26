#!/usr/bin/env python3
"""
Campaign budget allocation agent for HackerRank Orchestrate December 2026.

Hybrid AI-agent: deterministic Python for calculations/constraints, Groq LLM
for natural-language reasoning (creative recommendations, comparisons, rationale).

Pipeline per case:
  1. Load request + campaign brief
  2. Retrieve evidence from SQLite (as_of cutoff)
  3. Compute metrics per (ad, scope) pair (deterministic)
  4. Filter by secondary metric limit (deterministic)
  5. Allocate budget greedily (deterministic)
  6. LLM: creative recommendations, comparison reasoning, rationale
  7. Write output.csv
"""

import csv
import json
import os
import sys

from dotenv import load_dotenv

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATASET_DIR = os.path.join(REPO_ROOT, 'dataset')
OUTPUT_FILE = os.path.join(REPO_ROOT, 'output.csv')

load_dotenv(os.path.join(REPO_ROOT, '.env'))

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from data_loader import Store
from evidence import EvidenceTracker, aggregate_secondary
from metrics import (
    cost_per_outcome, max_confirmed_outcomes, net_value,
    secondary_rate, check_secondary_limit, round2
)
from optimizer import allocate_budget
from creative import video_creative_recommendations, comparisons_from_ab_tests
from validator import validate_output_rows
from agent import Agent


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATASET_DIR = os.path.join(REPO_ROOT, 'dataset')
OUTPUT_FILE = os.path.join(REPO_ROOT, 'output.csv')


def load_campaign_brief(campaign_id):
    """Load the campaign brief markdown file."""
    brief_path = os.path.join(DATASET_DIR, 'campaign_briefs', f'{campaign_id}.md')
    if os.path.exists(brief_path):
        with open(brief_path) as f:
            return f.read()
    return None


def evaluate_case(req, store, agent=None):
    """Evaluate one case. If agent is provided, use LLM for rationale/creative/comparison.
    Otherwise use deterministic fallback (fast)."""
    case_id = req['case_id']
    as_of = req['as_of']
    budget = float(req['budget_usd'])
    objective = req['objective']
    secondary_metric = req['secondary_metric']
    secondary_operator = req['secondary_operator']
    secondary_limit = float(req['secondary_limit_pct']) if req['secondary_limit_pct'] else None
    outcome_value = float(req['outcome_value_usd']) if req['outcome_value_usd'] else 0.0
    incentive_cost = float(req['incentive_cost_usd']) if req['incentive_cost_usd'] else 0.0

    tracker = EvidenceTracker()
    tracker.add(case_id, f"Budget ${round2(budget)}, objective {objective}, "
             f"secondary {secondary_metric} {secondary_operator} {secondary_limit}, cutoff {as_of}")

    scopes = store.scopes_for_case(case_id)

    candidates = []
    fundable = []

    for scope in scopes:
        scope_id = scope['scope_id']
        scope_max_spend = scope['max_spend_usd']

        tracker.add(scope_id, f"Eligible placement in {scope['country']} {scope['region'] or ''}, "
                 f"audience: {scope['audience']}, platform: {scope['platform']}, "
                 f"max spend ${round2(scope_max_spend)}")

        ad_deliveries = store.deliveries_by_ad_for_scope(scope_id, as_of)

        for ad_id, deliveries in ad_deliveries.items():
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
                        f"Outcome '{o['event']}' count={o['count']} for {ad_id} in {scope_id} "
                        f"reported {o['reported_on']}"
                    )

            # Primary metric per objective
            if objective == 'cost_per_outcome':
                primary_value, primary_status = cost_per_outcome(total_spend, total_outcomes)
            elif objective == 'max_confirmed_outcomes':
                primary_value, primary_status = max_confirmed_outcomes(total_outcomes)
            elif objective == 'net_value':
                primary_value, primary_status = net_value(
                    total_spend, total_outcomes, outcome_value, incentive_cost
                )
            else:
                primary_value, primary_status = None, 'unavailable'

            # Secondary metric
            sec = aggregate_secondary(store, deliveries, secondary_metric, as_of, tracker)
            meets_limit = check_secondary_limit(
                sec['sec_value'], secondary_operator, secondary_limit
            )

            # Ad spend cap
            al = store.ad_limit(scope_id, ad_id, as_of)
            max_alloc = scope_max_spend
            if al and al['max_spend_usd'] is not None:
                max_alloc = min(max_alloc, al['max_spend_usd'])
                tracker.add(
                    al['limit_id'],
                    f"Ad limit for {ad_id} in {scope_id}: max_spend_usd={al['max_spend_usd']}, "
                    f"remaining_capacity={al['remaining_capacity']}, reason={al['reason']}"
                )

            candidate = {
                'ad_id': ad_id,
                'scope_id': scope_id,
                'primary_name': objective,
                'primary_value': primary_value,
                'primary_status': primary_status,
                'primary_unit': 'USD' if objective == 'cost_per_outcome' else 'count',
                'secondary_name': secondary_metric,
                'secondary_value': sec['sec_value'],
                'secondary_status': sec['sec_status'],
                'secondary_operator': secondary_operator,
                'secondary_limit': secondary_limit,
                'secondary_unit': 'percent',
                'meets_limit': meets_limit,
                'total_spend': total_spend,
                'total_outcomes': total_outcomes,
                'max_alloc': max_alloc,
                'delivery_ids': delivery_ids,
                'objective': objective,
            }

            candidates.append(candidate)

            if meets_limit is True and primary_value is not None:
                fundable.append(candidate)

    # Allocate budget (deterministic)
    allocations, unallocated = allocate_budget(fundable, budget)

    # Decision metrics for all evaluated candidates
    decision_metrics = []
    for c in candidates:
        dm = {
            'ad_variant_id': c['ad_id'],
            'scope': {'scope_id': c['scope_id']},
            'spend_usd': round2(c['total_spend']),
            'qualifying_outcomes': c['total_outcomes'],
            'primary': {
                'name': c['primary_name'],
                'value': c['primary_value'],
                'unit': c['primary_unit'],
                'status': c['primary_status'],
            },
            'secondary': {
                'name': c['secondary_name'],
                'value': c['secondary_value'],
                'unit': c['secondary_unit'],
                'status': c['secondary_status'],
                'operator': c['secondary_operator'],
                'limit': c['secondary_limit'],
                'meets_limit': c['meets_limit'],
            }
        }
        decision_metrics.append(dm)

    # Creative recommendations (LLM-enhanced)
    det_creative_recs = video_creative_recommendations(store, scopes, as_of, tracker)
    ad_infos = {}
    for scope in scopes:
        scope_id = scope['scope_id']
        deliveries = store.deliveries_for_scope(scope_id, as_of)
        seen = set()
        for d in deliveries:
            if d['ad_id'] in seen:
                continue
            seen.add(d['ad_id'])
            ad = store.ad_info(d['ad_id'])
            if ad:
                ad_infos[d['ad_id']] = dict(ad)

    creative_recs = []
    for rec in det_creative_recs:
        ad_id = rec['ad_variant_id']
        ad_info = ad_infos.get(ad_id, {})
        scope_info = next((s for s in scopes if s['scope_id'] == scope_id), {})
        try:
            llm_rec = agent.creative_recommendation(
                ad_info=ad_info,
                creative_recs=[rec],
                scope_info={k: scope_info[k] for k in ['country', 'region', 'audience', 'platform'] if k in scope_info},
                evidence_summary=tracker.to_json(),
            )
            if isinstance(llm_rec, dict) and 'element' in llm_rec:
                creative_recs.append({
                    'ad_variant_id': ad_id,
                    'element': llm_rec.get('element', rec['element']),
                    'proposed_change': llm_rec.get('proposed_change', rec['proposed_change']),
                    'reference': llm_rec.get('reference', rec['reference']),
                    'reason': llm_rec.get('reason', rec['reason']),
                    'source_id': llm_rec.get('source_id', rec['source_id']),
                })
            else:
                creative_recs.append(rec)
        except Exception:
            creative_recs.append(rec)

    # Comparisons from completed A/B tests (LLM-enhanced reasoning)
    det_comparisons = comparisons_from_ab_tests(store, scopes, as_of, tracker)
    comparisons = []
    for comp in det_comparisons:
        try:
            llm_comp = agent.comparison_reasoning(
                comparison_id=comp['comparison_id'],
                arms=comp['arms'],
                finding=comp['finding'],
                primary_metric=objective,
                secondary_metric=secondary_metric,
                secondary_limit=secondary_limit,
            )
            if isinstance(llm_comp, dict) and 'finding' in llm_comp:
                comparisons.append({
                    'status': comp['status'],
                    'comparison_id': comp['comparison_id'],
                    'arms': comp['arms'],
                    'varied': comp['varied'],
                    'held_fixed': comp['held_fixed'],
                    'finding': llm_comp.get('finding', comp['finding']),
                    'recommendation': llm_comp.get('recommendation', ''),
                    'confidence': llm_comp.get('confidence', 'medium'),
                })
            else:
                comparisons.append(comp)
        except Exception:
            comparisons.append(comp)

    # Rationale (LLM-generated)
    try:
        rationale = agent.generate_rationale(
            case_id=case_id,
            budget=budget,
            objective=objective,
            secondary_metric=secondary_metric,
            secondary_limit=secondary_limit,
            allocations=allocations,
            unallocated=unallocated,
            decision_metrics=decision_metrics,
            creative_recs=creative_recs,
            comparisons=comparisons,
            evidence_refs=tracker.refs,
        )
    except Exception:
        parts = [f"Budget ${round2(budget)} for {objective} with {secondary_metric} "
                 f"{secondary_operator} {secondary_limit}% limit."]
        if allocations:
            alloc_desc = ', '.join(
                f"${a['allocation_usd']} to {a['ad_variant_id']} in {a['scope']['scope_id']}"
                for a in allocations
            )
            parts.append(f"Allocated: {alloc_desc}.")
        else:
            parts.append(
                "No allocations: no ad/scope passed the secondary limit with confirmed evidence."
            )
        parts.append(f"Unallocated: ${unallocated}.")
        rationale = ' '.join(parts)

    return {
        'case_id': case_id,
        'allocations_json': json.dumps(allocations, separators=(',', ':')),
        'unallocated_budget_usd': unallocated,
        'decision_metrics_json': json.dumps(decision_metrics, separators=(',', ':')),
        'creative_recommendations_json': json.dumps(creative_recs, separators=(',', ':')),
        'comparisons_json': json.dumps(comparisons, separators=(',', ':')),
        'evidence_refs_json': tracker.to_json(),
        'rationale': rationale,
    }


def main():
    store = Store(DATASET_DIR)

    try:
        agent = Agent()
        print("LLM agent initialized (Groq)")
    except ValueError as e:
        print(f"Warning: {e}. Running without LLM reasoning.")
        agent = None

    with open(os.path.join(DATASET_DIR, 'marketing_requests.csv'), newline='') as f:
        requests = list(csv.DictReader(f))

    print(f"Processing {len(requests)} scored cases...")
    output_rows = []
    for i, req in enumerate(requests):
        row = evaluate_case(req, store, agent)
        output_rows.append(row)
        if (i + 1) % 50 == 0:
            usage = agent.usage() if agent else {"calls": 0}
            print(f"  Processed {i + 1}/{len(requests)} cases (LLM calls: {usage['calls']})")

    # Validate
    requests_by_case = {r['case_id']: r for r in requests}
    passed, errors = validate_output_rows(output_rows, requests_by_case)
    if errors:
        print(f"\nVALIDATION ERRORS ({len(errors)}):")
        for cid, msg in errors[:20]:
            print(f"  {cid}: {msg}")
        if len(errors) > 20:
            print(f"  ... and {len(errors) - 20} more")
    else:
        print("\nAll validation checks passed.")

    # Report LLM usage
    if agent:
        usage = agent.usage()
        print(f"\nLLM usage: {usage['calls']} calls, "
              f"{usage['input_tokens']} input tokens, "
              f"{usage['output_tokens']} output tokens, "
              f"{usage['total_tokens']} total tokens")

    fieldnames = ['case_id', 'allocations_json', 'unallocated_budget_usd',
                  'decision_metrics_json', 'creative_recommendations_json',
                  'comparisons_json', 'evidence_refs_json', 'rationale']

    with open(OUTPUT_FILE, 'w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for row in output_rows:
            writer.writerow(row)

    store.close()
    print(f"Wrote {len(output_rows)} rows to {OUTPUT_FILE}")


if __name__ == '__main__':
    main()
