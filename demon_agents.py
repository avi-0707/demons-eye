"""Independent, deterministic analyst lenses until a source-grounded model is configured.

This module intentionally claims neither web research nor autonomous LLM agents.
Each perspective returns its own structured assessment and evidence limitations.
"""
import re

ANALYSTS = [
    ("A", "Customer Reality Analyst", ("customer", "patient", "buyer", "user", "worker", "problem", "pain", "pay", "paid", "subscription", "pilot"), "Demand, frequency, severity, willingness to pay, and substitutes."),
    ("B", "Market Intelligence Analyst", ("market", "billion", "million", "industry", "business", "global", "company", "enterprise", "competitor"), "Segment definitions and market sizing require sourced primary and secondary research."),
    ("C", "Innovation Examiner", ("novel", "unique", "patent", "proprietary", "data", "network", "workflow", "integration", "switching"), "Differentiation claims need competitor comparison and legal/IP review."),
    ("D", "Technical Feasibility Engineer", ("software", "api", "technology", "device", "prototype", "built", "team", "integrate", "security"), "MVP feasibility, architecture, infrastructure, and implementation cost."),
    ("E", "Financial Predator", ("revenue", "pricing", "subscription", "pay", "paid", "margin", "cost", "customer", "contract", "retention"), "Pricing, gross margin, CAC, LTV, runway, and break-even require real data."),
    ("F", "Devil's Advocate", ("competitor", "risk", "regulation", "regulatory", "privacy", "security", "adoption", "pilot", "switching"), "Disconfirming adoption, retaliation, compliance, and execution hypotheses."),
    ("G", "IPO-Scale Strategist", ("global", "scale", "platform", "million", "billion", "recurring", "governance", "enterprise"), "Public-market outcomes cannot be inferred from an idea or narrative."),
]


def analyze_startup(idea: str, original_score: dict) -> dict:
    text = idea.lower()
    findings = []
    for code, name, signals, question in ANALYSTS:
        present = [term for term in signals if re.search(r"\b" + re.escape(term) + r"\b", text)]
        findings.append({
            "agent_id": code,
            "agent": name,
            "status": "independent heuristic screening; external validation required",
            "finding": question,
            "idea_signals": present[:8],
            "score_reference": original_score["score"],
            "strengths": [f"Description mentions {', '.join(present[:4])}." ] if present else [],
            "weaknesses": ["No independently sourced evidence or founder/customer interviews are connected."],
            "recommendations": ["Obtain traceable, date-stamped primary evidence before investment decisions."],
            "evidence": [],
            "confidence": "Low — keyword signals are not independent research",
            "claims_are_estimates": True,
        })
    return {
        "agents": findings,
        "research_status": "External web research is not configured. No citations, competitors, market sizes, or external facts have been invented.",
        "evidence_confidence": "Low — no external sources, interviews, pilot evidence, or model validation connected",
        "market_sizing": {"tam": None, "sam": None, "som": None, "status": "Not estimated: verified geography, customer counts, pricing and sources are unavailable."},
        "financial_assumptions": {"status": "No forecasts generated without sourced pricing, conversion, retention, cost and CAC inputs."},
        "impact": {"theoretical": "Unvalidated hypothesis", "demonstrable": "No outcome evidence supplied."},
    }


def generate_package(idea: str, report: dict, intelligence: dict) -> dict:
    """Store a private hypothesis/validation package; never fabricate financials or traction."""
    if report["score"] <= 90:
        raise ValueError("Package generation requires the original DEMON score to be strictly greater than 90.")
    original = idea.strip()
    concept = {
        "name": "Founder-defined startup — customer-validated launch hypothesis",
        "positioning": "Solve one measured, recurring customer problem before expanding into a platform.",
        "concept": original,
        "improvements": ["Focus the initial wedge on one paying customer segment.", "Validate a paid pilot and measurable customer outcome.", "Stage the product roadmap against proven demand.", "Develop proprietary, consented outcome evidence as a potential moat."],
        "original_score": report["score"],
        "enhanced_score": None,
        "score_confidence": "Provisional; text-only heuristic with no externally verified evidence.",
    }
    deck = [
        "1. Customer problem — evidence required; none supplied",
        "2. Customer and initial wedge — hypothesis, validate buyer and budget",
        "3. Solution — founder submission and scoped MVP hypothesis",
        "4. Why now — research not configured; no claim",
        "5. Market — TAM/SAM/SOM unestimated; source required",
        "6. Competition — alternatives require primary market research",
        "7. Business model — price and unit economics unverified",
        "8. Go-to-market — paid pilot, channel experiments, measured CAC",
        "9. Product and roadmap — prove outcome before expansion",
        "10. Traction — no traction provided; explicitly not claimed",
        "11. Team and funding — founder/team and financing needs unspecified",
        "12. Risks, milestones, and long-term growth — staged validation; no IPO prediction",
    ]
    return {
        "generated_at_analysis": True,
        "generation_note": "Automatically stored after original score >90. This is a validation hypothesis, not verified market research, investment advice, or a fundraising-ready factual plan.",
        "executive_summary": "Test whether a defined paying customer has a sufficiently painful recurring problem to support a measurable paid pilot. No customers, revenue, partnerships, market figures, or traction are represented as facts.",
        "enhanced_startup_concept": concept,
        "30_second_pitch": "We are testing a proposed solution to the founder-described problem with a focused customer segment. The next milestone is a measured, paid pilot; market size, traction, and unit economics remain unverified.",
        "60_second_pitch": "The original submission describes: " + original[:900] + ". We will first validate who owns the problem, how often it occurs, current alternatives, purchase authority, and willingness to pay. We are not claiming traction, customers, partnerships, or market size.",
        "investor_thesis": "Investment thesis remains provisional pending customer discovery, paid-pilot evidence, competitive research, technical validation, and credible unit economics.",
        "pitch_deck_outline": deck,
        "financial_projections": {"status": "Not provided: inputs and evidence are unavailable.", "currency": None, "period_years": 5, "assumptions": [], "revenue": None, "costs": None, "cashflow": None, "unit_economics": None},
        "tam_sam_som": intelligence["market_sizing"],
        "mvp_roadmap": [{"phase": "0–2 weeks", "milestone": "Interview 15–25 target buyers; test problem frequency and alternatives."}, {"phase": "2–6 weeks", "milestone": "Test willingness to pay; obtain signed pilot intent or paid design partner."}, {"phase": "6–12 weeks", "milestone": "Build the smallest measurable MVP; instrument outcomes and delivery costs."}],
        "customer_acquisition": "Compare founder-led outreach and a single measurable buyer channel; do not forecast CAC before experiments.",
        "competitive_moat": "Potential (unproven): accumulated, consented outcome data, embedded workflows, distribution and switching costs; require competitor and customer validation.",
        "five_year_expansion": ["Year 1: prove paid repeat use and delivery economics.", "Year 2: standardize onboarding and retention.", "Year 3: expand adjacent segments only after repeatable acquisition.", "Year 4: validate geographic and compliance expansion.", "Year 5: pursue sustainable profitable growth; listing outcomes cannot be predicted."],
        "ipo_scale_thesis": "A theoretical long-term possibility only; no IPO prediction. Requires a very large proven market, repeatable growth, durable margins, governance, compliance, and sustained customer retention.",
        "investor_risks": ["No external market research or citations.", "No verified demand, traction, pricing, CAC/LTV, margins or revenue.", "Competitors, substitutes, regulation and execution risk need investigation.", "Text-only score is a provisional intake signal, not independent diligence."],
        "research_status": intelligence["research_status"],
    }