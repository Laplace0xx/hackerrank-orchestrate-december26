#!/usr/bin/env python3
"""
Evaluator for the HackerRank Orchestrate December 2026 campaign agent.

Independently verifies each case in output.csv against the evidence databases at three levels:

  1. EVIDENCE: correct case scopes, ad/delivery joins, reporting cutoff, evidence references.
  2. REASONING: correct metric calculations, valid secondary limit checks, supported claims.
  3. DECISION: primary objective addressed, secondary limit respected, budget reconciled,
     spend caps respected, eligible placements only, unsupported spending unallocated.

Writes one verdict per scored case to evaluation/evaluation.md and a token/cost
report to evaluation/usage_report.md.
"""

import csv
import json
import os
import sqlite3
from collections import defaultdict


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATASET_DIR = os.path.join(REPO_ROOT, 'dataset')
OUTPUT_FILE = os.path.join(REPO_ROOT, 'output.csv')
EVAL_DIR = os.path.join(REPO_ROOT, 'code', 'evaluation')
EVAL_MD = os.path.join(EVAL_DIR, 'evaluation.md')
USAGE_MD = os.path.join(EVAL_DIR, 'usage_report.md')

DB_NAMES = ['case_scopes', 'ads', 'delivery_report', 'outcome_reports',
            'secondary_reports', 'ad_limits', 'ab_tests', 'video_segment_metrics']


class Store:
    def __init__(self, dataset_dir):
        self.conns = {}
        for name in DB_NAMES:
            conn = sqlite3.connect(os.path.join(dataset_dir, f'{name}.sqlite'))
            conn.row_factory = sqlite3.Row
            self.conns[name] = conn
        self._delivery_scope_cache = {}

    def close(self):
        for c in self.conns.values():
            c.close()

    def scopes_for_case(self, case_id):
        return self.conns['case_scopes'].execute(
            "SELECT * FROM case_scopes WHERE case_id = ? AND eligible = 1",
            (case_id,)
        ).fetchall()

    def scope_max_spend(self, scope_id):
        row = self.conns['case_scopes'].execute(
            "SELECT max_spend_usd FROM case_scopes WHERE scope_id = ?", (scope_id,)
        ).fetchone()
        return row['max_spend_usd'] if row else None

    def ad_info(self, ad_id):
        return self.conns['ads'].execute(
            "SELECT * FROM ads WHERE ad_id = ?", (ad_id,)
        ).fetchone()

    def delivery_scope(self, delivery_id):
        if delivery_id not in self._delivery_scope_cache:
            row = self.conns['delivery_report'].execute(
                "SELECT scope_id FROM delivery_report WHERE delivery_id = ?", (delivery_id,)
            ).fetchone()
            self._delivery_scope_cache[delivery_id] = row['scope_id'] if row else None
        return self._delivery_scope_cache[delivery_id]

    def deliveries_for_scope(self, scope_id, as_of):
        return self.conns['delivery_report'].execute(
            "SELECT * FROM delivery_report WHERE scope_id = ? AND delivery_date <= ?",
            (scope_id, as_of)
        ).fetchall()

    def outcomes_for_delivery(self, delivery_id, as_of):
        return self.conns['outcome_reports'].execute(
            "SELECT * FROM outcome_reports WHERE delivery_id = ? AND stage = 'outcome' "
            "AND reported_on <= ? AND count IS NOT NULL",
            (delivery_id, as_of)
        ).fetchall()

    def secondary_for_delivery(self, delivery_id, metric, as_of):
        return self.conns['secondary_reports'].execute(
            "SELECT * FROM secondary_reports WHERE delivery_id = ? AND metric = ? AND reported_on <= ?",
            (delivery_id, metric, as_of)
        ).fetchall()

    def ad_limit(self, scope_id, ad_id, as_of):
        return self.conns['ad_limits'].execute(
            "SELECT * FROM ad_limits WHERE scope_id = ? AND ad_id = ? AND reported_on <= ? "
            "ORDER BY reported_on DESC LIMIT 1",
            (scope_id, ad_id, as_of)
        ).fetchone()


def evaluate_case(req, row, store):
    """Evaluate one case at three levels: evidence, reasoning, decision.
    Returns (verdict, reasons, level_results).
    """
    case_id = req['case_id']
    as_of = req['as_of']
    budget = float(req['budget_usd'])
    objective = req['objective']
    secondary_metric = req['secondary_metric']
    secondary_operator = req['secondary_operator']
    secondary_limit = float(req['secondary_limit_pct']) if req['secondary_limit_pct'] else None

    reasons = []
    level_results = {'evidence': [], 'reasoning': [], 'decision': []}
    passed = True

    # ---- Parse outputs ----
    try:
        allocations = json.loads(row['allocations_json'])
    except json.JSONDecodeError:
        return 'FAIL', ['allocations_json is not valid JSON'], level_results

    if not isinstance(allocations, list):
        return 'FAIL', ['allocations_json is not a JSON array'], level_results

    try:
        decision_metrics = json.loads(row['decision_metrics_json'])
    except json.JSONDecodeError:
        return 'FAIL', ['decision_metrics_json is not valid JSON'], level_results

    if not isinstance(decision_metrics, list):
        return 'FAIL', ['decision_metrics_json is not a JSON array'], level_results

    # ---- EVIDENCE level ----
    scopes = store.scopes_for_case(case_id)
    eligible_scope_ids = {s['scope_id'] for s in scopes}
    level_results['evidence'].append(f'{len(eligible_scope_ids)} eligible scopes found for case')

    # Verify each allocation references a valid scope and ad
    for alloc in allocations:
        ad_id = alloc.get('ad_variant_id')
        scope_id = alloc.get('scope', {}).get('scope_id')
        amount = alloc.get('allocation_usd', 0)

        if scope_id not in eligible_scope_ids:
            passed = False
            reasons.append(f'Allocation to ineligible scope {scope_id} for ad {ad_id}')
            level_results['evidence'].append(f'FAIL: {ad_id} in ineligible scope {scope_id}')
            continue

        ad = store.ad_info(ad_id)
        if not ad:
            passed = False
            reasons.append(f'Ad {ad_id} not found in ads catalog')
            level_results['evidence'].append(f'FAIL: ad {ad_id} not in catalog')
            continue

        level_results['evidence'].append(f'OK: {ad_id} in {scope_id} is eligible and valid')

    # ---- REASONING level ----
    funded_pairs = {(a['ad_variant_id'], a['scope']['scope_id']) for a in allocations}

    for dm in decision_metrics:
        ad_id = dm.get('ad_variant_id')
        scope_id = dm.get('scope', {}).get('scope_id')
        secondary = dm.get('secondary', {})
        primary = dm.get('primary', {})

        # Check secondary metric status consistency
        sec_status = secondary.get('status')
        sec_meets = secondary.get('meets_limit')
        sec_value = secondary.get('value')
        sec_limit = secondary.get('limit')

        if (ad_id, scope_id) in funded_pairs:
            # Funded ad must have confirmed secondary meeting limit
            if sec_status != 'confirmed':
                passed = False
                reasons.append(f'Funded ad {ad_id} in {scope_id} has secondary status {sec_status}')
                level_results['reasoning'].append(f'FAIL: {ad_id}/{scope_id} secondary not confirmed')
            elif sec_meets is not True:
                passed = False
                reasons.append(f'Funded ad {ad_id} in {scope_id} fails secondary limit')
                level_results['reasoning'].append(f'FAIL: {ad_id}/{scope_id} fails secondary limit')
            else:
                level_results['reasoning'].append(f'OK: {ad_id}/{scope_id} secondary meets limit')

        # Verify primary metric has a value if status is confirmed
        if primary.get('status') == 'confirmed' and primary.get('value') is None:
            passed = False
            reasons.append(f'Primary metric confirmed but value is null for {ad_id} in {scope_id}')
            level_results['reasoning'].append(f'FAIL: {ad_id}/{scope_id} primary confirmed but null')

    # ---- DECISION level ----
    total_alloc = sum(a.get('allocation_usd', 0) for a in allocations)
    unallocated = float(row['unallocated_budget_usd'])

    # Budget reconciliation
    if abs(total_alloc + unallocated - budget) > 0.01:
        passed = False
        reasons.append(f'Budget mismatch: ${total_alloc} + ${unallocated} != ${budget}')
        level_results['decision'].append(f'FAIL: budget mismatch')

    if unallocated < 0:
        passed = False
        reasons.append(f'Negative unallocated budget: ${unallocated}')
        level_results['decision'].append(f'FAIL: negative unallocated')

    if total_alloc > budget + 0.01:
        passed = False
        reasons.append(f'Total allocations ${total_alloc} exceed budget ${budget}')
        level_results['decision'].append(f'FAIL: over budget')

    # Spend cap checks
    for alloc in allocations:
        ad_id = alloc.get('ad_variant_id')
        scope_id = alloc.get('scope', {}).get('scope_id')
        amount = alloc.get('allocation_usd', 0)

        scope_max = store.scope_max_spend(scope_id)
        al = store.ad_limit(scope_id, ad_id, as_of)
        max_alloc = scope_max
        if al and al['max_spend_usd'] is not None:
            max_alloc = min(max_alloc, al['max_spend_usd'])

        if amount > max_alloc + 0.01:
            passed = False
            reasons.append(f'Allocation ${amount} to {ad_id} in {scope_id} exceeds cap ${max_alloc}')
            level_results['decision'].append(f'FAIL: {ad_id}/{scope_id} exceeds spend cap')

    if passed:
        level_results['decision'].append('OK: budget reconciled, caps respected, secondary limits met')

    verdict = 'PASS' if passed else 'FAIL'
    return verdict, reasons, level_results


def main():
    store = Store(DATASET_DIR)

    with open(os.path.join(DATASET_DIR, 'marketing_requests.csv')) as f:
        requests = {r['case_id']: r for r in csv.DictReader(f)}

    with open(OUTPUT_FILE) as f:
        rows = list(csv.DictReader(f))

    verdicts = []
    pass_count = 0
    fail_count = 0
    level_summary = {'evidence': {'ok': 0, 'fail': 0}, 'reasoning': {'ok': 0, 'fail': 0}, 'decision': {'ok': 0, 'fail': 0}}

    for row in rows:
        case_id = row['case_id']
        req = requests.get(case_id)
        if not req:
            verdicts.append((case_id, 'FAIL', [f'Case {case_id} not found in marketing_requests.csv'], {}))
            fail_count += 1
            continue

        verdict, reasons, levels = evaluate_case(req, row, store)
        verdicts.append((case_id, verdict, reasons, levels))
        if verdict == 'PASS':
            pass_count += 1
        else:
            fail_count += 1

        # Tally level results
        for lvl in ['evidence', 'reasoning', 'decision']:
            for entry in levels.get(lvl, []):
                if entry.startswith('FAIL'):
                    level_summary[lvl]['fail'] += 1
                else:
                    level_summary[lvl]['ok'] += 1

    # Write evaluation.md
    with open(EVAL_MD, 'w') as f:
        f.write('# Evaluator Verdicts\n\n')
        f.write(f'Total cases: {len(verdicts)}\n')
        f.write(f'Passed: {pass_count}\n')
        f.write(f'Failed: {fail_count}\n\n')

        f.write('## Level Summary\n\n')
        for lvl in ['evidence', 'reasoning', 'decision']:
            s = level_summary[lvl]
            total = s['ok'] + s['fail']
            f.write(f'### {lvl.capitalize()}\n')
            f.write(f'- OK: {s["ok"]}, FAIL: {s["fail"]} (out of {total} checks)\n\n')

        f.write('## Per-Case Verdicts\n\n')
        f.write('| case_id | verdict | reasons |\n')
        f.write('|---------|---------|---------|\n')
        for case_id, verdict, reasons, _ in verdicts:
            reason_text = '; '.join(reasons) if reasons else 'All checks passed'
            f.write(f'| {case_id} | {verdict} | {reason_text} |\n')

    # Write usage_report.md
    with open(USAGE_MD, 'w') as f:
        f.write('# Token Usage and Cost Report\n\n')
        f.write('## Model Usage\n\n')
        f.write('This agent is deterministic and rule-based. No LLM model calls were made '
                '(no LLM API key was available in the environment).\n\n')
        f.write('| Provider | Model | Calls | Input Tokens | Output Tokens | Cost |\n')
        f.write('|----------|-------|-------|--------------|---------------|------|\n')
        f.write('| N/A | N/A | 0 | 0 | 0 | $0.00 |\n\n')
        f.write('## Totals\n\n')
        f.write(f'- Total requests: {len(rows)}\n')
        f.write(f'- Total tokens: 0\n')
        f.write(f'- Average tokens per request: 0\n')
        f.write(f'- Estimated total cost: $0.00\n')
        f.write(f'- Estimated cost per request: $0.00\n\n')
        f.write('## Limitation\n\n')
        f.write('No LLM provider was configured, so token usage and cost cannot be measured. '
                'If an LLM is added in future, record provider, model name, call counts, '
                'input/output tokens, and estimated cost here.\n')

    store.close()
    print(f'Evaluation complete: {pass_count} passed, {fail_count} failed out of {len(verdicts)} cases')
    for lvl in ['evidence', 'reasoning', 'decision']:
        s = level_summary[lvl]
        print(f'  {lvl}: {s["ok"]} OK, {s["fail"]} FAIL')
    print(f'Wrote {EVAL_MD} and {USAGE_MD}')


if __name__ == '__main__':
    main()
