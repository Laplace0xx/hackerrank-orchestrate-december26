"""Output validation: JSON validity, budget reconciliation, constraint checks."""

import csv
import json


def validate_output_rows(rows, requests_by_case):
    """Validate all output rows against the contract and request data.
    Returns (passed: bool, errors: list of (case_id, error_msg)).
    """
    errors = []
    fieldnames = [
        'case_id', 'allocations_json', 'unallocated_budget_usd',
        'decision_metrics_json', 'creative_recommendations_json',
        'comparisons_json', 'evidence_refs_json', 'rationale'
    ]

    expected_case_ids = set(requests_by_case.keys())
    output_case_ids = set()

    for i, row in enumerate(rows):
        cid = row['case_id']
        output_case_ids.add(cid)

        # JSON validity
        for col in ['allocations_json', 'decision_metrics_json',
                     'creative_recommendations_json', 'comparisons_json',
                     'evidence_refs_json']:
            try:
                json.loads(row[col])
            except json.JSONDecodeError as e:
                errors.append((cid, f'Invalid JSON in {col}: {e}'))

        # Budget reconciliation
        try:
            allocations = json.loads(row['allocations_json'])
            total_alloc = sum(a.get('allocation_usd', 0) for a in allocations)
            unallocated = float(row['unallocated_budget_usd'])
            budget = float(requests_by_case[cid]['budget_usd'])
            if abs(total_alloc + unallocated - budget) > 0.01:
                errors.append((cid, f'Budget mismatch: ${total_alloc} + ${unallocated} != ${budget}'))
            if unallocated < 0:
                errors.append((cid, f'Negative unallocated: ${unallocated}'))
            if total_alloc > budget + 0.01:
                errors.append((cid, f'Allocations ${total_alloc} exceed budget ${budget}'))
        except (json.JSONDecodeError, KeyError, ValueError) as e:
            errors.append((cid, f'Allocation parse error: {e}'))

    # Case coverage
    missing = expected_case_ids - output_case_ids
    extra = output_case_ids - expected_case_ids
    for cid in missing:
        errors.append((cid, 'Missing from output'))
    for cid in extra:
        errors.append((cid, 'Extra in output, not in scored requests'))

    passed = len(errors) == 0
    return passed, errors


def validate_csv_structure(filepath, expected_header):
    """Check CSV header and row count."""
    with open(filepath, newline='') as f:
        reader = csv.reader(f)
        header = next(reader, None)
        if header != expected_header:
            return False, f'Header mismatch: {header} != {expected_header}'
        count = sum(1 for _ in reader)
    return True, f'{count} data rows'
