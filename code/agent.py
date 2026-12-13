"""LLM-based reasoning agent for campaign decisions.

Uses Groq for natural-language interpretation, creative analysis, comparison
reasoning, and rationale generation. Deterministic Python handles all
calculations, constraints, and budget reconciliation.
"""

import json
import os

from groq import Groq


class Agent:
    """Hybrid AI-agent: LLM for reasoning, deterministic Python for math."""

    def __init__(self):
        api_key = os.getenv('GROQ_API_KEY')
        if not api_key:
            raise ValueError("GROQ_API_KEY not set")
        self.client = Groq(api_key=api_key)
        self.model = "openai/gpt-oss-120b"
        self._call_count = 0
        self._input_tokens = 0
        self._output_tokens = 0

    def _chat(self, system, user, temperature=0.3):
        """Make a Groq chat completion call and track usage."""
        self._call_count += 1
        completion = self.client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            temperature=temperature,
        )
        choice = completion.choices[0]
        content = choice.message.content or ""
        usage = completion.usage
        if usage:
            self._input_tokens += usage.prompt_tokens or 0
            self._output_tokens += usage.completion_tokens or 0
        return content.strip()

    def usage(self):
        return {
            "provider": "groq",
            "model": self.model,
            "calls": self._call_count,
            "input_tokens": self._input_tokens,
            "output_tokens": self._output_tokens,
            "total_tokens": self._input_tokens + self._output_tokens,
        }

    def interpret_request(self, question, campaign_brief, as_of):
        """Interpret a marketing request: objective, metric, constraints, audience."""
        system = """You are a marketing campaign strategist. Interpret a client's marketing request.

Return a JSON object with these fields:
- objective: what the client wants to optimize (e.g., "cost_per_outcome", "max_confirmed_outcomes", "net_value")
- primary_metric: the metric to optimize
- secondary_metric: the metric with a limit
- secondary_limit_pct: the limit percentage
- audience: the target audience described
- key_constraints: list of constraint strings
- decision_date: the as_of cutoff date
- what_would_change_plan: what additional evidence would change the recommendation

Respond ONLY with valid JSON, no markdown fences."""

        brief_summary = ""
        if campaign_brief:
            brief_summary = f"Campaign brief: {campaign_brief.get('title', '')} - {campaign_brief.get('summary', '')}"

        user = f"""Request: {question}

{brief_summary}

Evidence cutoff (as_of): {as_of}

Interpret this request and return JSON."""

        content = self._chat(system, user)
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            return {"raw_interpretation": content}

    def creative_recommendation(self, ad_info, creative_recs, scope_info, evidence_summary):
        """Generate a creative recommendation: what to keep, change, and why."""
        system = """You are a creative strategist. Given an ad's copy, CTA, media, and performance evidence,
recommend what to keep, what to change, and why. Cite specific copy lines, image details, or video
timestamps when relevant. Return valid JSON only.

Fields:
- ad_variant_id
- element: the creative element (e.g., "video opening", "headline", "CTA", "copy")
- proposed_change: what to change
- reference: timestamp, image detail, or line of copy
- reason: why this change matters
- source_id: evidence source"""

        user = f"""Ad: {json.dumps(ad_info)}
Current recommendations: {json.dumps(creative_recs)}
Scope: {json.dumps(scope_info)}
Evidence: {evidence_summary}

Generate a creative recommendation as JSON."""

        content = self._chat(system, user)
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            return {"raw": content}

    def comparison_reasoning(self, comparison_id, arms, finding, primary_metric, secondary_metric, secondary_limit):
        """Explain what a completed A/B test means for the allocation decision."""
        system = """You are an experimentation analyst. Given a completed A/B test's arms and findings,
explain what it supports for budget allocation. Identify what changed, what stayed fixed,
which arm performed better on primary and secondary metrics, and whether the result
should change today's allocation. Return valid JSON only.

Fields:
- comparison_id
- arms
- varied: what changed between arms
- held_fixed: what stayed the same
- finding: plain-language explanation of what the test showed
- recommendation: how this affects today's allocation (e.g., "fund arm_02", "do not switch", "inconclusive")
- confidence: high/medium/low"""

        user = f"""Comparison: {comparison_id}
Arms: {json.dumps(arms)}
Finding: {finding}
Primary metric: {primary_metric}
Secondary metric: {secondary_metric} (limit: {secondary_limit})

Generate comparison reasoning as JSON."""

        content = self._chat(system, user)
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            return {"raw": content}

    def generate_rationale(self, case_id, budget, objective, secondary_metric,
                           secondary_limit, allocations, unallocated,
                           decision_metrics, creative_recs, comparisons, evidence_refs):
        """Generate an evidence-supported rationale for the allocation plan."""
        system = """You are a campaign strategist writing a brief rationale for a client.
Explain how the plan fits the client's goal, budget, and secondary metric limit.
Cite specific evidence (ad IDs, scope IDs, metric values, source IDs). Keep it concise.
Return plain text, not JSON."""

        user = f"""Case: {case_id}
Budget: ${budget}
Objective: {objective}
Secondary: {secondary_metric} <= {secondary_limit}%
Allocations: {json.dumps(allocations)}
Unallocated: ${unallocated}
Decision metrics: {json.dumps(decision_metrics)}
Creative recommendations: {json.dumps(creative_recs)}
Comparisons: {json.dumps(comparisons)}
Evidence refs: {json.dumps(evidence_refs)}

Write a brief rationale (2-4 sentences)."""

        return self._chat(system, user, temperature=0.2)

    def identify_uncertainty(self, case_id, as_of, pending_reports, missing_evidence):
        """Identify what evidence is missing and what would change the decision."""
        system = """You are a campaign analyst. Identify what evidence is missing or pending,
and what specific result would change today's allocation decision. Return valid JSON.

Fields:
- missing_evidence: list of what's not available
- pending_items: list of items expected to arrive after cutoff
- decision_changers: list of specific results that would flip the recommendation
- recommended_test: what test to run next (optional)"""

        user = f"""Case: {case_id}
Cutoff: {as_of}
Pending reports: {json.dumps(pending_reports)}
Missing evidence: {json.dumps(missing_evidence)}

Identify uncertainty as JSON."""

        content = self._chat(system, user)
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            return {"raw": content}
