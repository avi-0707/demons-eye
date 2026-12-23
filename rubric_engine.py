"""Deterministic integration of structured analyst judgements and evidence refs."""
from __future__ import annotations

from datetime import datetime, timezone

from demon_engine import CATEGORIES, RUBRIC
from venture_intelligence import AGENT_SPECS

CATEGORY_ANALYST = {
    "Problem severity": "customer", "Real-world impact": "customer",
    "Market opportunity": "market", "Innovation & differentiation": "innovation",
    "Technical & operational feasibility": "technical",
    "Business model & financial viability": "financial",
    "Competitive defensibility": "innovation", "Go-to-market potential": "customer",
    "Scalability & IPO-scale potential": "ipo_scale",
    "Regulatory & execution risk": "devils_advocate",
}
AGENT_CATEGORY_ACCESS = {
    "customer": {"Problem severity", "Real-world impact", "Go-to-market potential"},
    "market": {"Market opportunity", "Scalability & IPO-scale potential"},
    "innovation": {"Innovation & differentiation", "Competitive defensibility"},
    "technical": {"Technical & operational feasibility", "Regulatory & execution risk"},
    "financial": {"Business model & financial viability", "Market opportunity"},
    "devils_advocate": {"Regulatory & execution risk", "Problem severity", "Business model & financial viability", "Competitive defensibility"},
    "ipo_scale": {"Scalability & IPO-scale potential", "Market opportunity", "Competitive defensibility"},
}


def assessment_schema(agent_id: str) -> list[dict]:
    allowed = AGENT_CATEGORY_ACCESS.get(agent_id, set())
    return [{"category": name, "dimensions": RUBRIC[name]["criteria"], "score_range": [0, 4], "interpretation": "0=no substantiation or adverse; 1=weak; 2=plausible but incomplete; 3=multiple relevant support; 4=strong relevant support and challenge considered", "evidence_refs_required_for_nonzero": True} for name, _, _ in CATEGORIES if name in allowed]


def validate_assessment(agent_id: str, values, source_ids: set[str]):
    if not isinstance(values, list) or len(values) > 5:
        raise ValueError("rubric_assessments must be a bounded list")
    allowed = AGENT_CATEGORY_ACCESS.get(agent_id, set())
    clean = []
    seen = set()
    for item in values:
        if not isinstance(item, dict) or set(item) != {"category", "dimension_scores", "positive_evidence_refs", "negative_evidence_refs", "missing_dimensions"}:
            raise ValueError("Malformed rubric assessment")
        category = item["category"]
        if category not in allowed or category in seen:
            raise ValueError("Analyst supplied a category outside its remit or duplicated it")
        seen.add(category)
        dimensions = RUBRIC[category]["criteria"]
        scores = item["dimension_scores"]
        if not isinstance(scores, list) or len(scores) != len(dimensions) or any(type(score) is not int or not 0 <= score <= 4 for score in scores):
            raise ValueError("Each rubric dimension needs an integer score from 0 to 4")
        positive = item["positive_evidence_refs"]
        negative = item["negative_evidence_refs"]
        missing = item["missing_dimensions"]
        if any(not isinstance(ref, str) or ref not in source_ids for ref in positive + negative):
            raise ValueError("Assessment cites an unknown source")
        if not isinstance(missing, list) or any(dimension not in dimensions for dimension in missing):
            raise ValueError("Assessment has an unknown missing dimension")
        clean.append({"category": category, "dimension_scores": scores, "positive_evidence_refs": list(dict.fromkeys(positive)), "negative_evidence_refs": list(dict.fromkeys(negative)), "missing_dimensions": list(dict.fromkeys(missing))})
    return clean


def evidence_confidence(agents, sources, contradictions):
    completed = [agent for agent in agents if agent.get("status") == "completed" and isinstance(agent.get("output"), dict)]
    verified = [source for source in sources if source.get("verified")]
    snippet_only = [source for source in sources if not source.get("verified")]
    cited = {ref for agent in completed for assessment in agent["output"].get("rubric_assessments", []) for ref in assessment.get("positive_evidence_refs", []) + assessment.get("negative_evidence_refs", [])}
    used = sum(1 for source in verified if source.get("id") in cited)
    coverage = len(completed) / 7
    score = round(100 * (0.25 * coverage + 0.45 * min(1, used / 5) + 0.15 * min(1, len(verified) / 5) + 0.15 * max(0, 1 - len(contradictions) / 5)))
    label = "high" if score >= 75 and coverage == 1 else "medium" if score >= 45 else "low"
    return {"score": score, "label": label, "analyst_coverage": f"{len(completed)}/7", "verified_pages": len(verified), "snippet_only_sources": len(snippet_only), "cited_verified_pages": used, "unverified_user_claims": "Founder submission is unverified unless independently corroborated.", "contradictions": len(contradictions), "formula": "25% completed analyst coverage + 45% cited verified-page coverage (cap 5) + 15% verified source coverage (cap 5) + 15% contradiction-adjusted indicator; this is a support indicator, not probability of success."}


def aggregate_evidence_score(agents, sources, contradictions):
    source_map = {source.get("id"): source for source in sources if source.get("id")}
    agents_by_id = {agent.get("agent_id"): agent for agent in agents}
    rows, total, insufficient = [], 0, []
    for name, weight, _signals in CATEGORIES:
        required_agent = CATEGORY_ANALYST[name]
        agent = agents_by_id.get(required_agent, {})
        output = agent.get("output") or {}
        assessment = next((value for value in output.get("rubric_assessments", []) if value["category"] == name), None)
        pos = assessment["positive_evidence_refs"] if assessment else []
        neg = assessment["negative_evidence_refs"] if assessment else []
        valid_pos = [ref for ref in pos if source_map.get(ref, {}).get("verified")]
        valid_neg = [ref for ref in neg if source_map.get(ref, {}).get("verified")]
        all_refs = list(dict.fromkeys(valid_pos + valid_neg))
        if assessment is None:
            points, missing, state = 0, RUBRIC[name]["criteria"], "insufficiently_validated"
        else:
            dimensions = assessment["dimension_scores"]
            missing = assessment["missing_dimensions"]
            # A dimension contributes only when a source page is both fetched and
            # explicitly associated by this analyst. Unverified snippets cannot
            # support points. Negative cited evidence is disclosed, not erased.
            if not all_refs:
                points, state = 0, "insufficient_evidence"
                missing = list(dict.fromkeys(missing + RUBRIC[name]["criteria"]))
            else:
                mean = sum(dimensions) / len(RUBRIC[name]["criteria"])
                negative_penalty = min(1.0, len(valid_neg) / max(1, len(RUBRIC[name]["criteria"])))
                normalized = max(0.0, min(1.0, mean / 4.0 - 0.25 * negative_penalty))
                points = round(weight * normalized, 2)
                state = "assessed_with_verified_sources"
        total += points
        rows.append({"name": name, "score": points, "weight": weight, "analyst": next(x["name"] for x in AGENT_SPECS if x["id"] == required_agent), "methodology": "Mean validated 0–4 dimension ratings / 4 × category weight; subtract up to 25% of normalized category for cited contradictory evidence; round to integer. Zero without verified cited evidence.", "dimensions": RUBRIC[name]["criteria"], "dimension_scores": assessment["dimension_scores"] if assessment else None, "supporting_evidence_refs": valid_pos, "negative_evidence_refs": valid_neg, "missing_dimensions": missing, "status": state, "confidence": "medium" if all_refs else "low"})
        if state != "assessed_with_verified_sources":
            insufficient.append(name)
    confidence = evidence_confidence(agents, sources, contradictions)
    total = round(min(100.0, max(0.0, total)), 2)
    return {"score": total, "maximum": 100, "categories": rows, "evidence_confidence": confidence, "insufficient_categories": insufficient, "methodology_version": "evidence-rubric-3.2.0", "completed_at": datetime.now(timezone.utc).isoformat(), "status": "completed_with_gaps" if insufficient else "completed", "disclaimer": "Evidence-supported screening only; not a forecast or investment recommendation. Web-page retrieval is not proof of truth or market demand."}