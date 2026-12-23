"""Deterministic, explicitly provisional enhancement and investor materials."""
from __future__ import annotations

from demon_engine import evaluate, score_from_assessments


def calculate_market_size(*, eligible_customers=None, serviceable_customers=None, obtainable_customers=None, annual_price=None, adoption_rate=None, currency=None):
    inputs = {"eligible_customers": eligible_customers, "serviceable_customers": serviceable_customers, "obtainable_customers": obtainable_customers, "annual_price": annual_price, "adoption_rate": adoption_rate, "currency": currency}
    if annual_price is None or any(value is None for key, value in inputs.items() if key != "currency"):
        return {"status": "not_calculated", "method": "bottom-up customer × adoption × annual price", "inputs": inputs, "tam": None, "sam": None, "som": None, "reason": "Every customer, adoption and price input must be supplied and sourced."}
    numbers = [eligible_customers, serviceable_customers, obtainable_customers, annual_price, adoption_rate]
    if any(not isinstance(value, (int, float)) or value < 0 for value in numbers) or adoption_rate > 1:
        raise ValueError("Market sizing inputs must be non-negative and adoption_rate must be 0..1.")
    tam = eligible_customers * annual_price
    sam = serviceable_customers * annual_price
    som = obtainable_customers * adoption_rate * annual_price
    return {"status": "calculated_from_user_inputs_not_verified", "method": "TAM = eligible customers × annual price; SAM = serviceable customers × annual price; SOM = obtainable customers × adoption rate × annual price", "inputs": inputs, "tam": tam, "sam": sam, "som": som, "currency": currency, "assumptions": ["All inputs are user-provided; none are independently verified."]}


def calculate_unit_economics(*, monthly_price=None, monthly_delivery_cost=None, acquisition_cost=None, monthly_churn=None):
    if None in (monthly_price, monthly_delivery_cost, acquisition_cost, monthly_churn):
        return {"status": "not_calculated", "monthly_gross_margin": None, "contribution_margin": None, "simple_ltv": None, "ltv_cac_ratio": None, "break_even_customers": None, "missing_inputs": ["monthly_price", "monthly_delivery_cost", "acquisition_cost", "monthly_churn"]}
    if monthly_price <= 0 or monthly_delivery_cost < 0 or acquisition_cost < 0 or not 0 < monthly_churn <= 1:
        raise ValueError("Prices/costs must be non-negative, price positive, churn in (0,1].")
    contribution = monthly_price - monthly_delivery_cost
    margin = contribution / monthly_price
    ltv = max(0, contribution) / monthly_churn
    return {"status": "calculated_from_user_inputs_not_verified", "monthly_gross_margin": margin, "contribution_margin": contribution, "simple_ltv": ltv, "ltv_cac_ratio": ltv / acquisition_cost if acquisition_cost else None, "break_even_customers": None, "assumptions": ["Simple contribution/churn LTV omits discounting, expansion, fixed costs and cohort variation."]}


def enhance_concept(original_idea: str, original_score: int, agent_findings: list[dict], sources: list[dict] | None = None):
    if original_score <= 90:
        raise ValueError("Enhancement requires original DEMON score strictly greater than 90.")
    if not original_idea or len(original_idea) > 10000:
        raise ValueError("Original idea must be present and within limits.")
    risks, assumptions, actions = [], [], []
    for finding in agent_findings:
        risks.extend(str(risk) for risk in finding.get("weaknesses", []))
        assumptions.extend(str(value) for value in finding.get("assumptions", []))
        actions.extend(str(value) for value in finding.get("recommendations", []))
    risks = list(dict.fromkeys(risks))[:20]
    assumptions = list(dict.fromkeys(assumptions))[:20]
    actions = list(dict.fromkeys(actions))[:25]
    concept = {
        "preserved_original": original_idea,
        "problem_definition": "Validate a frequent, costly problem for one named user and budget-owning buyer; original submission is the founder's unverified premise.",
        "value_proposition": "Deliver a measurable outcome against the customer's current workaround; no performance claim until a pilot establishes a baseline.",
        "customer_segments": ["One narrowly defined initial user segment (to be validated)", "A separately identified budget owner (to be validated)"],
        "product_concept": f"Build the smallest testable product that advances the founder's stated intention: {original_idea[:1200]}",
        "business_model": "Test paid pilot or simple recurring pricing against delivery costs; do not assume willingness to pay.",
        "pricing_strategy": "Test buyer-specific price bands in interviews and paid pilot offers; numeric price remains unknown.",
        "go_to_market": "Founder-led outreach to a small, defined buyer cohort; measure qualified meetings, pilot conversion, time-to-value and acquisition cost.",
        "defensibility": "Potential advantage must be earned through demonstrated outcomes, trusted workflow integration, consented data or repeatable distribution; none is proven.",
        "expansion_opportunities": ["Adjacent segment only after repeatable retention", "Geographic expansion only after local regulatory and unit-economic validation"],
        "technical_architecture": {"mvp": "Single deployable application, minimal data collection, explicit authorization, audit trail and measurable core workflow.", "later": "Separate services only when measured scale or reliability requires them."},
    }
    assessment = score_from_assessments({}, sources or [])
    return {"status": "provisional_unvalidated", "original_score": original_score, "enhanced_score": assessment["score"], "enhanced_evidence_confidence": assessment["evidence_confidence"], "concept": concept, "rationale": {"analyst_risks_considered": risks, "assumptions": assumptions or ["Customer demand, pricing, market size and feasibility are unverified."], "actions": actions}, "new_risks": ["Narrowing may exclude important users.", "Pilot outcome may not generalize.", "Pricing and delivery cost may not support sustainable margins."], "evidence_gaps": ["Customer interviews", "Paid pilot results", "Verified competitors and alternatives", "Delivery cost and retention", "Applicable regulation"], "score_method": "Enhanced score is separately computed by deterministic evidence rubric. Model output and original score do not transfer. With no structured verified evidence, the result remains low-confidence."}


def investor_package(original_idea: str, enhancement: dict, report: dict, sources: list[dict] | None = None):
    sources = sources or []
    concept = enhancement["concept"]
    market = calculate_market_size()
    economics = calculate_unit_economics()
    deck = [
        "Problem: customer evidence required; none supplied",
        "Customer: initial segment and budget owner are hypotheses",
        "Solution: scoped concept preserving founder intent; outcome unproven",
        "Why now: no verified trend evidence",
        "Market: TAM/SAM/SOM not calculated; sourced inputs required",
        "Alternatives: competitor and substitute mapping required",
        "Business model: price and payer validation pending",
        "Go-to-market: founder-led pilot experiment; CAC unknown",
        "Product: narrow MVP and measurable outcome",
        "Economics: no actual revenue, customers or unit economics supplied",
        "Team and funding: founder/team/capital requirements not supplied",
        "Risks and milestones: falsification tests before expansion; no IPO prediction",
    ]
    slides = [{"number": index + 1, "title": slide.split(":", 1)[0], "content": slide.split(":", 1)[1].strip()} for index, slide in enumerate(deck)]
    return {
        "status": "provisional_not_investment_ready", "generated_at": None,
        "identity": {"suggested_names": [], "positioning": concept["value_proposition"], "tagline": "Validate the outcome before scaling.", "one_line": concept["product_concept"]},
        "executive_summary": "A testable startup hypothesis based on the founder's submission. No customer, revenue, partnership, funding, market size or traction is represented as fact.",
        "original_idea": original_idea, "problem_statement": concept["problem_definition"], "solution": concept["product_concept"],
        "market_opportunity": market, "personas": concept["customer_segments"], "competitor_analysis": {"status": "not_verified", "sources": sources, "note": "Search snippets are leads only; competitor claims need page-level review."},
        "tam_sam_som_methodology": market, "revenue_model": concept["business_model"], "pricing": concept["pricing_strategy"], "unit_economics": economics,
        "financial_scenarios": {"status": "assumptions_only_no_projections", "conservative": {"assumption": "No paid conversion until proven", "revenue": None}, "base": {"assumption": "Use measured pilot values only", "revenue": None}, "optimistic": {"assumption": "Requires validated repeatable growth and margin", "revenue": None}},
        "technical_architecture": concept["technical_architecture"], "mvp_roadmap": ["Interview buyers", "Offer paid pilot", "Build smallest measurable MVP", "Review delivery cost and retention"],
        "go_to_market": concept["go_to_market"], "customer_acquisition": "Measure outreach-to-pilot conversion; CAC unknown.", "competitive_moat": concept["defensibility"],
        "risk_assessment": enhancement["new_risks"], "funding_requirements": {"amount": None, "status": "not estimated; budget milestones and delivery costs required", "use_of_funds": ["Customer discovery", "MVP build", "Pilot delivery", "Security/compliance review"]},
        "five_year_strategy": ["Year 1: validate paid repeat use and delivery economics", "Year 2: standardize onboarding and retention", "Year 3: expand adjacent segments only after repeatability", "Year 4: validate new geographies and compliance", "Year 5: pursue sustainable growth if evidence supports it"],
        "ipo_scale": "Theoretical only; early idea is not evidence of IPO-scale performance.",
        "pitch": {"30_second": "We are testing a founder-defined solution to a customer problem. Our next milestone is a measurable paid pilot; market, traction and economics remain unverified.", "60_second": f"The founder proposes: {original_idea[:300]}. We will test the buyer, current workaround, severity, willingness to pay and delivery economics before claiming market opportunity.", "3_minute": "This provisional pitch preserves the founder's original intention, identifies key assumptions, and proposes customer discovery, a paid pilot, a narrow MVP, and explicit economic validation. No performance, market-size or traction claim is made."},
        "pitch_deck": slides,
        "investment_memo": {"thesis": "Unvalidated opportunity hypothesis", "score_original": report.get("score"), "evidence_confidence": report.get("evidence_confidence"), "decision": "Do not invest on this report alone; primary diligence required."},
        "use_of_funds": {"amount": None, "breakdown": [{"category": "Customer validation", "amount": None}, {"category": "MVP", "amount": None}, {"category": "Pilot operations", "amount": None}, {"category": "Security and compliance", "amount": None}]},
        "investor_objections": ["Where is willingness-to-pay evidence?", "How does this compare to incumbent alternatives?", "What are CAC, retention and gross margin?", "What prevents replication?", "What evidence supports the addressable market?"],
        "founder_qa": [{"question": q, "answer": "Not established; validate before making an investor claim."} for q in ["How many customers are paying?", "What is revenue and growth?", "What is CAC/LTV?", "What evidence supports market size?"]],
        "limitations": ["No live AI result is implied", "No verified customer demand", "No actual financial performance", "Not investment advice or investment-ready material"],
    }