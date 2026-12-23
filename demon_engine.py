"""Deterministic, auditable first-pass startup screening; not investment advice."""
import re

CATEGORIES = [
    ("Problem severity", 12, ("pain", "urgent", "critical", "waste", "disease", "unsafe", "costly", "hours", "broken", "problem")),
    ("Real-world impact", 12, ("health", "climate", "education", "access", "carbon", "energy", "food", "water", "safety")),
    ("Market opportunity", 12, ("business", "company", "enterprise", "market", "customer", "million", "billion", "worker", "household")),
    ("Innovation & differentiation", 10, ("patent", "novel", "unique", "proprietary", "new", "automation", "ai", "sensor", "workflow")),
    ("Technical & operational feasibility", 10, ("prototype", "existing", "api", "software", "device", "team", "built", "integrate", "technology")),
    ("Business model & financial viability", 15, ("subscription", "revenue", "pay", "paid", "pricing", "saves", "margin", "contract", "monthly")),
    ("Competitive defensibility", 10, ("data", "network", "patent", "switching", "proprietary", "workflow", "exclusive", "integration", "unique", "defensible", "platform")),
    ("Go-to-market potential", 8, ("pilot", "partner", "channel", "customer", "buyer", "sales", "distribution", "existing", "clinic")),
    ("Scalability & IPO-scale potential", 6, ("global", "scale", "platform", "recurring", "network", "marketplace", "software", "million")),
    ("Regulatory & execution risk", 5, ("compliant", "certified", "regulation", "regulatory", "privacy", "security", "validated", "verified", "validation", "execution")),
]
TOTAL_WEIGHT = sum(weight for _, weight, _ in CATEGORIES)

RUBRIC = {
    "Problem severity": {"criteria": ["Frequency and severity supported by customer evidence", "Measurable cost or harm", "Current workaround and switching trigger"], "positive": ["Independent interviews", "Observed behavior", "Paid pilot or quantified impact"], "negative": ["Founder assertion only", "Rare or low-cost pain", "No clear user/buyer"], "analyst": "Customer Reality Analyst"},
    "Real-world impact": {"criteria": ["People/environment affected", "Magnitude and duration", "Measured outcome and attribution"], "positive": ["Baseline and outcome metrics", "Independent/public-interest evidence"], "negative": ["Aspirational outcomes only", "No counterfactual or measurement"], "analyst": "Customer Reality Analyst"},
    "Market opportunity": {"criteria": ["Defined geography and segment", "Reproducible TAM/SAM/SOM calculation", "Current cited inputs"], "positive": ["Primary/statistical sources", "Bottom-up reachable buyer count × price"], "negative": ["Unsourced market number", "TAM treated as attainable revenue"], "analyst": "Market Intelligence Analyst"},
    "Innovation & differentiation": {"criteria": ["Alternatives mapped", "Meaningful customer choice advantage", "Replication/switching barriers"], "positive": ["Validated outcome advantage", "Proprietary consented data or distribution"], "negative": ["Rebranding", "No comparison or defensibility evidence"], "analyst": "Innovation Examiner"},
    "Technical & operational feasibility": {"criteria": ["MVP requirements", "Data/integration/security feasibility", "Build and operate complexity"], "positive": ["Working prototype", "Tested integrations and costed operation"], "negative": ["Critical dependency unavailable", "Unbounded safety/security complexity"], "analyst": "Technical Feasibility Engineer"},
    "Business model & financial viability": {"criteria": ["Price and buyer budget", "Gross/contribution margin", "CAC, retention, break-even"], "positive": ["Paid pilot", "Measured cost/retention/unit economics"], "negative": ["No payer or pricing", "CAC exceeds lifetime contribution"], "analyst": "Financial Predator"},
    "Competitive defensibility": {"criteria": ["Competitive/substitute map", "Sustainable advantage", "Replicability and switching costs"], "positive": ["Demonstrated distribution, network or workflow advantage"], "negative": ["Easy imitation", "No repeat usage or customer lock-in"], "analyst": "Innovation Examiner"},
    "Go-to-market potential": {"criteria": ["Buyer and channel identified", "Sales cycle and adoption validated", "Acquisition cost measured"], "positive": ["Repeatable channel", "Conversion and retention cohort data"], "negative": ["No reachable buyer", "High-friction adoption without sponsor"], "analyst": "Customer Reality Analyst"},
    "Scalability & IPO-scale potential": {"criteria": ["Large proven addressable market", "Repeatable revenue and operating leverage", "Governance and expansion path"], "positive": ["Repeatable growth and margin evidence"], "negative": ["IPO aspiration alone", "Service labor scales linearly"], "analyst": "IPO-Scale Strategist"},
    "Regulatory & execution risk": {"criteria": ["Applicable regulatory regimes", "Mitigation and compliance cost", "Execution dependencies"], "positive": ["Reviewed pathway and controls"], "negative": ["Unresolved legal/safety blocker", "Critical unmitigated execution dependency"], "analyst": "Devil's Advocate"},
}


def score_from_assessments(assessments: dict, evidence: list[dict] | None = None) -> dict:
    """Evidence-aware deterministic rubric; model prose is not a trusted score.

    Each category assessment supplies evidence-backed positive/negative counts
    and missing criteria. Absence of such structured evidence scores zero; raw
    narrative or LLM-generated score fields are ignored.
    """
    evidence = evidence or []
    verified_ids = {str(item.get("id")) for item in evidence if item.get("verified") and item.get("id")}
    breakdown, total = [], 0
    for name, weight, _ in CATEGORIES:
        rubric = RUBRIC[name]
        assessment = assessments.get(name, {}) if isinstance(assessments, dict) else {}
        refs = assessment.get("evidence_refs", []) if isinstance(assessment, dict) else []
        valid_refs = [str(ref) for ref in refs if str(ref) in verified_ids]
        positives = max(0, min(5, int(assessment.get("positive_indicators", 0)))) if isinstance(assessment, dict) else 0
        negatives = max(0, min(5, int(assessment.get("negative_indicators", 0)))) if isinstance(assessment, dict) else 0
        missing = max(0, min(5, int(assessment.get("missing_criteria", len(rubric["criteria"])))) if isinstance(assessment, dict) else len(rubric["criteria"]))
        # Evidence refs must resolve to retrieved pages; a provider's statement
        # that evidence exists does not count as verification.
        evidence_factor = min(1.0, len(valid_refs) / 2.0)
        raw_ratio = max(0.0, min(1.0, (positives - negatives * 0.8) / 5.0))
        missing_penalty = min(0.8, missing * 0.12)
        score = round(weight * raw_ratio * evidence_factor * (1.0 - missing_penalty))
        confidence = "high" if len(valid_refs) >= 3 and missing == 0 else "medium" if len(valid_refs) >= 1 else "low"
        breakdown.append({"name": name, "weight": weight, "score": score, "analyst": rubric["analyst"], "criteria": rubric["criteria"], "positive_indicators": positives, "negative_indicators": negatives, "missing_criteria": missing, "evidence_refs": valid_refs, "confidence": confidence, "reasoning": f"Deterministic rubric: {positives} positive, {negatives} negative, {missing} missing; {len(valid_refs)} verified supporting references."})
        total += score
    confidence_score = round(100 * sum(1 for row in breakdown if row["confidence"] == "high") / len(breakdown)) if breakdown else 0
    return {"score": max(0, min(100, total)), "maximum": TOTAL_WEIGHT, "categories": breakdown, "evidence_confidence": {"score": confidence_score, "label": "high" if confidence_score >= 75 else "medium" if confidence_score >= 40 else "low"}, "mode": "evidence_rubric", "note": "Only independently verified retrieved source references count as evidence; customer demand requires primary customer evidence not provided by web search."}


def evaluate(idea: str) -> dict:
    """Score idea signals with a transparent heuristic, hard caps, and evidence caveats."""
    text = " ".join(idea.split())
    if len(text) < 12:
        raise ValueError("Please describe the idea in at least 12 characters.")
    if len(text) > 10_000:
        raise ValueError("Idea descriptions are limited to 10,000 characters.")
    lowered = text.lower()
    tokens = set(re.findall(r"[a-z]+", lowered))
    problem_present = bool(tokens & {"pain", "problem", "waste", "slow", "costly", "unsafe", "disease", "broken", "hours"})
    customer_present = bool(tokens & {"customer", "patient", "business", "company", "worker", "household", "clinic", "school", "user", "farm", "factory", "hospital"})
    buyer_present = bool(tokens & {"pay", "paid", "subscription", "revenue", "pricing", "buyer", "budget", "contract", "purchase"})
    specific = min(1.0, len(tokens) / 42)
    rows = []
    total = 0
    for name, weight, signals in CATEGORIES:
        hits = sorted({signal for signal in signals if re.search(r"\b" + re.escape(signal) + r"\b", lowered)} | (tokens & set(signals)))
        # A cautious heuristic: textual detail contributes weakly and cannot imply traction.
        coverage = min(1.0, len(hits) / 4)
        score = round(weight * (0.25 + 0.75 * coverage * (0.45 + 0.55 * specific)))
        rows.append({"name": name, "weight": weight, "score": score, "evidence": hits[:5], "reasoning": f"{len(hits)} of {len(signals)} predefined textual signals; this is a screening heuristic, not verified market evidence.", "weaknesses": "No independently verified customer interviews, market sizing, competitor research, or financial data supplied.", "confidence": "Low — unverified text signals", "missing": ["Customer interviews", "Primary market research", "Competitor validation"]})
        total += score
    # A supported three-digit score must be earned in every weighted category,
    # not manufactured by repetition of favorable keywords elsewhere.
    if any(row["score"] < row["weight"] for row in rows):
        total = min(total, 90)
    caps = []
    if not customer_present:
        caps.append((49, "No identifiable customer segment"))
    if not problem_present:
        caps.append((59, "No identifiable customer problem"))
    if not buyer_present:
        caps.append((69, "No stated willingness-to-pay or revenue signal"))
    score = min([total] + [cap for cap, _ in caps])
    # A score above 90 requires substance, not merely a dense description.
    # The protected category minima are an auditable guardrail; they are not
    # additional evidence and therefore never increase the raw signal score.
    # Evidence is deliberately independent of the apparent score.
    evidence = "Low — no independent sources, interviews, pilot data, or model validation connected"
    decision = "exceptional_review" if score > 90 else "refine" if score >= 70 else "rethink"
    three_weaknesses = ["Validate severity and frequency with target-customer interviews.", "Verify willingness to pay, incumbent alternatives, and achievable acquisition cost.", "Establish technical feasibility, defensibility, and regulatory path with evidence."]
    enhanced = None
    return {"idea": text, "score": score, "legacy_screening_score": score, "evidence_based_score": None, "scoring_methodology_version": "legacy-keyword-screen-v1", "evaluation_mode": "heuristic_screening", "preliminary_only": True, "raw_signal_score": total, "category_maximum": TOTAL_WEIGHT, "categories": rows, "decision": decision, "path": "A" if score > 90 else "B" if score >= 70 else "C", "caps_applied": [reason for cap, reason in caps if score == cap], "problem_identified": problem_present, "customer_identified": customer_present, "buyer_signal": buyer_present, "evidence_confidence": evidence, "research_status": "No live web research configured. Market figures, competitor claims, and citations are not fabricated.", "three_biggest_weaknesses": three_weaknesses, "enhanced_concept": enhanced, "impact": {"potential": "Unvalidated hypothesis", "demonstrable": "None supplied", "dimensions": ["People affected", "Problem severity", "Quality of life", "Economic value", "Access and affordability", "Environmental effects"]}, "assumptions": ["Keyword-based category scores are a reproducible intake-screening heuristic only.", "No demand, TAM/SAM/SOM, revenue, traction, impact, or IPO outcome is asserted without evidence.", "Enhancement is only triggered from a final evidence-based score."], "financial_model": "Not estimated: no verified price, costs, conversion, retention, or acquisition data provided.", "created_label": "Preliminary heuristic screening · not evidence-based DEMON score · not investment advice"}
