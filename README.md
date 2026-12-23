# 👁️ DEMON’S EYE

### *Private venture intelligence for founders who want the truth before the traction.*

<p align="center">
  <b>Evidence before enthusiasm.</b> &nbsp;•&nbsp; <b>Private by default.</b> &nbsp;•&nbsp; <b>Conviction must be earned.</b>
</p>

<p align="center">
  <a href="#-the-mission">Mission</a> ·
  <a href="#-inside-the-vault">Features</a> ·
  <a href="#-launch-locally">Launch</a> ·
  <a href="#-team-workflow">Team workflow</a> ·
  <a href="#-security--privacy">Security</a> ·
  <a href="#-honest-mvp-status">MVP status</a>
</p>

---

## ⚡ The mission

**DEMON’S EYE** is a founder workspace that pressure-tests early-stage ideas before they become expensive assumptions.

Drop an idea into a private vault. Receive a structured screen across customer reality, market, innovation, feasibility, economics, adversarial risk, and scale. Keep the work private—or deliberately publish a limited public projection when you choose.

> **Not investment advice.** DEMON’S EYE is a decision-support MVP, not an investment-grade diligence platform.

## ✦ Inside the vault

| | Capability | What it does |
|:--:|---|---|
| 🔒 | **Private founder vault** | Account-scoped ideas, reports, history, exports, and deletion controls. |
| 🧠 | **DEMON screen** | A transparent 100-point deterministic screening rubric with category-level reasoning. |
| ⚔️ | **Seven analyst lenses** | Customer, market, innovation, technical, financial, adversarial, and scale perspectives. |
| 🪦 | **The Graveyard** | Preserves low-scoring ideas privately so weak concepts become learning—not lost work. |
| ◇ | **The Special Vault** | Publish only selected summary fields through explicit opt-in; source ideas and reports remain private. |
| 📜 | **Immutable evaluation history** | Re-evaluations create a new record instead of silently overwriting the past. |
| 📦 | **Founder export** | Download owner-scoped private data and, where available, a provisional investor JSON package. |

### The core loop

```text
SUBMIT IDEA  →  PRESSURE TEST  →  LEARN / REVISE  →  RE-EVALUATE  →  SHARE SELECTIVELY
     🔒               ⚔️              ✦                  ↻                  ◇
```

## 🖥️ Experience

The interface is built as a dark, focused **Founder’s Terminal**:

- High-contrast, responsive workspace with an eye-mark identity.
- Guided submission flow with no pitch-deck theater required.
- Interactive vault, report history, Graveyard, and opt-in community view.
- Inline report actions for re-evaluation, archival, publication, export, and deletion.
- Persisted analyst-job status for optional research workflows.

## 🚀 Launch locally

### 1. Clone and enter the project

```powershell
git clone https://github.com/avi-0707/demons-eye.git
cd demons-eye
```

### 2. Create and activate a virtual environment

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-demons-eye.txt
```

### 3. Configure local-only settings

```powershell
Copy-Item .env.example .env
$env:DEMONS_EYE_SECRET_KEY = [guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')
$env:DEMONS_EYE_COOKIE_SECURE = '0'
```

> Keep secrets in your local environment or secret manager. Never commit `.env`, database files, backups, or provider keys.

### 4. Start the vault

```powershell
python .\demon_app.py
```

Open **http://127.0.0.1:5051** and create a founder account.

### Optional: run the local analyst worker

Use a second PowerShell window only when you want queued analyst work processed:

```powershell
.\.venv\Scripts\Activate.ps1
python .\analysis_worker.py
```

The worker has no network listener. Run one worker with SQLite.

## 🤝 Team workflow

This repository is ready for a four-person team.

```powershell
# Get the latest shared work
git checkout main
git pull origin main

# Create one focused branch per task
git checkout -b feature/short-description

# When your change is ready
git add .
git commit -m "Add: short description"
git push -u origin feature/short-description
```

Then open a GitHub pull request into `main`. Keep changes focused, request a review, and pull `main` before beginning the next task.

### Suggested ownership lanes

| Lane | Focus |
|---|---|
| 🎨 Product + UI | Founder flow, visual polish, accessibility, responsive behavior |
| 🧠 Intelligence | Rubric, analyst prompts, evidence model, evaluation quality |
| 🔐 Platform + security | Authentication, authorization, data boundaries, CI security gates |
| ⚙️ Reliability | Worker jobs, tests, migrations, deployment readiness |

## 🔐 Security & privacy

DEMON’S EYE is designed **private by default**:

- Passwords are hashed with Werkzeug’s scrypt implementation.
- Sessions use signed, `HttpOnly`, `SameSite=Lax` cookies; HTTPS-only cookies are configurable for deployment.
- State-changing requests require a session-bound CSRF token.
- Private reads and writes are bound server-side to the authenticated owner; cross-account private lookups return `404`.
- Public discovery uses a separate, explicit projection—original idea text and private reports are not published automatically.
- The repository ignores local secrets, `.env` files, SQLite databases, backups, logs, virtual environments, certificates, and generated security reports.
- GitHub Actions defines SAST, dependency-audit, secret-scan, and additional security-gate workflows.

### 🔑 Provider configuration is explicit opt-in

No model or search request is made unless you deliberately configure it. Keep all values server-side:

```text
DEMONS_EYE_AI_ENABLED=1
OPENAI_API_KEY=...
DEMONS_EYE_BRAVE_SEARCH_API_KEY=...
```

Before enabling any provider, review its data-retention terms and do not send confidential founder material without approval.

## 🧪 Quality checks

```powershell
# Compile the application modules
python -m py_compile demon_app.py demon_engine.py demon_agents.py analysis_worker.py venture_intelligence.py

# Run the application and intelligence tests
python -m pytest -q tests\test_application.py tests\test_venture_intelligence.py test_demons_eye.py

# Run static analysis
python -m bandit -r demon_app.py demon_engine.py demon_agents.py analysis_worker.py venture_intelligence.py -ll

# Audit declared dependencies
python -m pip_audit -r requirements-demons-eye.txt
```

## 🧱 Architecture

```text
Browser UI  ──► Flask application ──► SQLite (local MVP)
                    │
                    ├── Deterministic DEMON score
                    ├── Private immutable evaluations
                    ├── Optional local worker + analyst runs
                    └── Optional provider adapters (disabled by default)
```

**Key files**

| File / directory | Purpose |
|---|---|
| `demon_app.py` | Flask application, auth, owner-scoped APIs, and vault workflow |
| `demon_engine.py` | Deterministic screening rubric and score generation |
| `venture_intelligence.py` | Optional provider-backed analyst orchestration and validation |
| `analysis_worker.py` | Local durable-job worker |
| `templates/demons_eye.html` | Interactive Founder’s Terminal interface |
| `tests/` | Application, intelligence, and PostgreSQL policy test coverage |
| `.github/workflows/security.yml` | CI security and regression gates |

## ⚠️ Honest MVP status

This is a **locally runnable Flask + SQLite MVP**, not a production public SaaS.

| Available now | Not yet production-ready |
|---|---|
| Private accounts and owner-scoped idea records | PostgreSQL-backed production runtime and verified RLS cutover |
| Deterministic screening, history, graveyard, opt-in publication | Investment-grade market validation, TAM/SAM/SOM, or forecasts |
| Optional provider/search scaffolding with bounded inputs | Live provider/research results proven in this repository |
| Local durable-job worker and test coverage | Distributed workers, shared rate limiting, cost enforcement, or full observability |
| JSON export | PDF/PPTX reports, verified email recovery, MFA, and enterprise moderation |

The initial DEMON score is a **keyword-based heuristic**. Analyst output, snippets, assumptions, and provisional packages must not be treated as facts, financial advice, legal advice, or a prediction of startup success.

Do **not** expose the Flask development server to the public internet or store high-value confidential information on a shared machine. Production startup is intentionally blocked until the PostgreSQL tenant-aware runtime and live RLS testing are complete.

## 🗺️ Next moves

- [ ] Reconcile completed evidence assessments into a new immutable final evaluation.
- [ ] Add verified source authority and contradiction review.
- [ ] Move multi-user runtime to PostgreSQL with independently tested RLS.
- [ ] Add shared queue/rate limits, provider-cost controls, monitoring, and audit operations.
- [ ] Introduce secure production deployment, email verification/recovery, and MFA.
- [ ] Build polished PDF/PPTX outputs only after factual diligence inputs are verified.

---

<p align="center">
  <b>DEMON’S EYE</b><br>
  <i>Every idea deserves scrutiny. Only exceptional ideas deserve conviction.</i>
</p>