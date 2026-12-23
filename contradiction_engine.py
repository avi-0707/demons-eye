"""Conservative, auditable contradiction detection for analyst claims."""
from __future__ import annotations

import re

NEGATIONS = {"not", "no", "never", "without", "failed", "declined", "decreasing", "falling", "low", "stagnant", "difficult", "decline", "reduced"}
POSITIVE = {"increasing", "growing", "rapidly", "surging", "high", "strong", "rising", "expand", "popular", "demand"}
AXIS_TERMS = {"market", "demand", "customer", "acquisition", "competitor", "competition", "adoption", "pricing", "revenue", "growth", "sales"}


def _tokens(text):
    return set(re.findall(r"[a-z]{3,}", str(text).lower()))


def detect_contradictions(agents, sources):
    source_by_id = {source.get("id"): source for source in sources if source.get("id")}
    claims = []
    for agent in agents:
        output = agent.get("output") or {}
        for field in ("findings", "risks", "evidence"):
            for text in output.get(field, []) if isinstance(output.get(field, []), list) else []:
                tokens = _tokens(text)
                topic = tokens & AXIS_TERMS
                if topic:
                    refs = list(output.get("source_refs", []))
                    refs += [ref for assessment in output.get("rubric_assessments", []) for ref in assessment.get("positive_evidence_refs", []) + assessment.get("negative_evidence_refs", [])]
                    refs = list(dict.fromkeys(ref for ref in refs if ref in source_by_id))
                    claims.append({"claim": str(text)[:1200], "analyst_id": agent.get("agent_id"), "analyst": agent.get("agent"), "tokens": tokens, "topic": topic, "evidence_refs": refs})
    contradictions = []
    for index, first in enumerate(claims):
        for second in claims[index + 1:]:
            same_axis = bool(first["topic"] & second["topic"])
            if first["analyst_id"] == second["analyst_id"] or not same_axis:
                continue
            positive_a = bool(first["tokens"] & POSITIVE)
            negative_a = bool(first["tokens"] & NEGATIONS)
            positive_b = bool(second["tokens"] & POSITIVE)
            negative_b = bool(second["tokens"] & NEGATIONS)
            polarity_a = -1 if negative_a else 1 if positive_a else 0
            polarity_b = -1 if negative_b else 1 if positive_b else 0
            if polarity_a == polarity_b or polarity_a == 0 or polarity_b == 0:
                continue
            refs_a, refs_b = first["evidence_refs"], second["evidence_refs"]
            verified_a = [ref for ref in refs_a if source_by_id[ref].get("verified")]
            verified_b = [ref for ref in refs_b if source_by_id[ref].get("verified")]
            if verified_a and verified_b:
                resolution = "unresolved"
            elif verified_a or verified_b:
                resolution = "partially_resolved"
            elif refs_a or refs_b:
                resolution = "insufficient_evidence"
            else:
                resolution = "insufficient_evidence"
            contradictions.append({"claim_a": first["claim"], "claim_b": second["claim"], "analyst_a": first["analyst"], "analyst_b": second["analyst"], "evidence_a": refs_a, "evidence_b": refs_b, "verified_evidence_a": verified_a, "verified_evidence_b": verified_b, "source_credibility": {"a": [source_by_id[ref].get("quality", "unassessed") for ref in refs_a], "b": [source_by_id[ref].get("quality", "unassessed") for ref in refs_b]}, "resolution": resolution, "remaining_uncertainty": "Opposing narrative polarity is a review signal only; the engine does not establish whether either claim is true."})
    return contradictions[:50]