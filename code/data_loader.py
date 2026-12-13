"""Read-only access to all evidence databases under dataset/."""

import os
import sqlite3
from collections import defaultdict


DB_NAMES = ['case_scopes', 'ads', 'delivery_report', 'outcome_reports',
            'secondary_reports', 'ad_limits', 'ab_tests', 'video_segment_metrics']


class Store:
    def __init__(self, dataset_dir):
        self.dataset_dir = dataset_dir
        self.conns = {}
        for name in DB_NAMES:
            conn = sqlite3.connect(os.path.join(dataset_dir, f'{name}.sqlite'))
            conn.row_factory = sqlite3.Row
            self.conns[name] = conn
        self._delivery_scope_cache = {}

    def close(self):
        for c in self.conns.values():
            c.close()

    # ---- case_scopes ----
    def scopes_for_case(self, case_id):
        return self.conns['case_scopes'].execute(
            "SELECT * FROM case_scopes WHERE case_id = ? AND eligible = 1 AND max_spend_usd > 0",
            (case_id,)
        ).fetchall()

    def scope_max_spend(self, scope_id):
        row = self.conns['case_scopes'].execute(
            "SELECT max_spend_usd FROM case_scopes WHERE scope_id = ?", (scope_id,)
        ).fetchone()
        return row['max_spend_usd'] if row else None

    # ---- ads ----
    def ad_info(self, ad_id):
        return self.conns['ads'].execute(
            "SELECT * FROM ads WHERE ad_id = ?", (ad_id,)
        ).fetchone()

    # ---- delivery_report ----
    def deliveries_for_scope(self, scope_id, as_of):
        return self.conns['delivery_report'].execute(
            "SELECT * FROM delivery_report WHERE scope_id = ? AND delivery_date <= ? ORDER BY delivery_date",
            (scope_id, as_of)
        ).fetchall()

    def delivery_scope(self, delivery_id):
        if delivery_id not in self._delivery_scope_cache:
            row = self.conns['delivery_report'].execute(
                "SELECT scope_id FROM delivery_report WHERE delivery_id = ?", (delivery_id,)
            ).fetchone()
            self._delivery_scope_cache[delivery_id] = row['scope_id'] if row else None
        return self._delivery_scope_cache[delivery_id]

    # ---- outcome_reports ----
    def outcomes_for_delivery(self, delivery_id, as_of):
        return self.conns['outcome_reports'].execute(
            "SELECT * FROM outcome_reports WHERE delivery_id = ? AND stage = 'outcome' "
            "AND reported_on <= ? AND count IS NOT NULL",
            (delivery_id, as_of)
        ).fetchall()

    # ---- secondary_reports ----
    def secondary_for_delivery(self, delivery_id, metric, as_of):
        return self.conns['secondary_reports'].execute(
            "SELECT * FROM secondary_reports WHERE delivery_id = ? AND metric = ? AND reported_on <= ?",
            (delivery_id, metric, as_of)
        ).fetchall()

    # ---- ad_limits ----
    def ad_limit(self, scope_id, ad_id, as_of):
        return self.conns['ad_limits'].execute(
            "SELECT * FROM ad_limits WHERE scope_id = ? AND ad_id = ? AND reported_on <= ? "
            "ORDER BY reported_on DESC LIMIT 1",
            (scope_id, ad_id, as_of)
        ).fetchone()

    # ---- ab_tests ----
    def ab_tests_for_scope(self, scope_id, as_of):
        rows = self.conns['ab_tests'].execute(
            "SELECT comparison_id, arm_id, delivery_id, changed_element, held_fixed, reported_on "
            "FROM ab_tests WHERE reported_on <= ? ORDER BY comparison_id, arm_id",
            (as_of,)
        ).fetchall()
        result = []
        for r in rows:
            if self.delivery_scope(r['delivery_id']) == scope_id:
                result.append(dict(r))
        return result

    # ---- video_segment_metrics ----
    def video_segments_for_delivery(self, delivery_id, as_of):
        return self.conns['video_segment_metrics'].execute(
            "SELECT * FROM video_segment_metrics WHERE delivery_id = ? AND reported_on <= ? "
            "ORDER BY segment_start_ms",
            (delivery_id, as_of)
        ).fetchall()

    # ---- evidence joins ----
    def deliveries_by_ad_for_scope(self, scope_id, as_of):
        """Return dict: ad_id -> list of delivery dicts, for a given scope at cutoff."""
        deliveries = self.deliveries_for_scope(scope_id, as_of)
        by_ad = defaultdict(list)
        for d in deliveries:
            by_ad[d['ad_id']].append(dict(d))
        return by_ad
