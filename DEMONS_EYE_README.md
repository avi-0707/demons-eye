# DEMON’S EYE — private venture-intelligence MVP

## Status and critical limitations

This is a locally runnable, multi-account **Flask + SQLite MVP**, not a production-ready public SaaS. It provides server-side authentication, private owner-scoped idea/evaluation records, an explicitly published public projection, graveyard/history, a private-data export, account deletion, and regression tests. PostgreSQL Row-Level Security, production operations, verified email/recovery, multi-instance shared session storage, external source-grounded research, genuine specialist LLM agents, document uploads, malware scanning, task queue, and corporate-grade moderation are **not implemented**. Do not expose this development server to the internet or hold high-value/confidential business information on a shared machine.

SQLite has no PostgreSQL RLS: tenant access is enforced by parameterized server-side queries binding every private read/write to the authenticated session user ID. Automated cross-account tests exercise the principal private endpoints. This is not a substitute for DB-enforced RLS or an independent security audit.

The DEMON score uses the previously documented deterministic keyword heuristic. Seven independent LLM analysts, market research/citations, verified TAM/SAM/SOM, substantiated forecasts, and actual enhanced-company/pitch-package generation are not yet integrated. Scores and generated concepts must not be interpreted as evidence, investment advice, or an endorsement. Automatic enhancement remains strictly gated on original score `>90`.

## Run locally

PowerShell, from `C:\Users\deabh\demons_eye`:

```powershell
$env:DEMONS_EYE_SECRET_KEY = [guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')
$env:DEMONS_EYE_COOKIE_SECURE = '0' # Local HTTP only; set 1 behind HTTPS in deployment.
& .\.venv\Scripts\python.exe .\demon_app.py
```

Visit http://127.0.0.1:5051. Create a separate account for each founder. For test/deployment environments set `DEMONS_EYE_DB` to a protected SQLite filepath. Set a stable, unpredictable `DEMONS_EYE_SECRET_KEY` **outside source control**; changing it invalidates sessions. On HTTPS deployments set `DEMONS_EYE_COOKIE_SECURE=1`. Do not deploy Flask's built-in development server. The development server binds only to localhost.

This running local development process was restarted with a temporary secret. Founder accounts persist but sessions will expire when the process restarts. For predictable local sessions, create and retain a secret privately in PowerShell before starting: `$env:DEMONS_EYE_SECRET_KEY = [guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')`. Never check it into source control.

## Privacy and account model

- Account passwords use Werkzeug's scrypt password hash. Email is normalized and errors do not reveal whether an account exists. Login/register are rate-limited in **per-process memory**; evaluation is rate-limited per account in process memory. Multi-process/deployment-wide limits require a shared Redis or gateway.
- Authenticated cookies are signed, `HttpOnly`, `SameSite=Lax`, and secure when configured. Session identity comes from the signed server-side session, not request-supplied owner IDs. Login rotates session contents and logout clears them. There is no email verification or password recovery.
- Authenticated mutations require a session-bound synchronizer CSRF token. Login/signup allow only same-origin requests when `Origin` is present; HTTPS, deployment proxy settings and browser-origin behavior must be validated for the deployed domain.
- Ideas and immutable evaluation versions are private to the account that owns them. Cross-account private lookup failures intentionally return `404`.
- Publication requires explicit confirmation **and** acknowledgment; only separately supplied/selected summary, problem, solution, industry, audience, alias, and optionally score are copied into `special_vault`. Original submissions and evaluations are never serialized through public discovery. Unpublishing deletes the discoverable public projection. Public content may already have been copied by other users.
- Ideas scoring below 51 are automatically preserved in the private Graveyard. Reconsideration stores a new immutable local rescore and does not claim updated outside research.
- Account deletion cascades user, idea, evaluations, publication, and bookmarks. A minimal audit entry is deliberately retained; backups and external provider/vector cleanup do not apply because these integrations are not configured.
- Existing ownerless demonstration evaluations are preserved in a `legacy_evaluations_<timestamp>` SQLite table and never returned from authenticated APIs.

## API outline

- `POST /api/register`, `POST /api/login`, `POST /api/logout`, `GET /api/session`.
- `GET /api/vault`, `GET /api/history`, `POST /api/ideas`, `GET /api/ideas/<id>`, `POST /api/ideas/<id>/evaluate`.
- `GET /api/graveyard`, `POST /api/ideas/<id>/graveyard`, `POST /api/ideas/<id>/reconsider`.
- `POST /api/ideas/<id>/publish`, `POST /api/ideas/<id>/unpublish`, `GET /api/community`, `POST|DELETE /api/community/<id>/bookmark`.
- `GET /api/export`, `DELETE /api/ideas/<id>`, `DELETE /api/account`, `GET /api/admin/health` (server-assigned administrator flag only).
- Authenticated mutation requests send `X-CSRF-Token` obtained from `GET /api/session` or a successful authentication response. The included frontend does this automatically.

## Regression and security tests

```powershell
& .\.venv\Scripts\python.exe -m unittest -v test_demons_eye
& .\.venv\Scripts\python.exe -m py_compile .\demon_app.py .\demon_engine.py .\test_demons_eye.py
```

The regression suite exercises: tenant-private reads/updates/deletes/evaluation/export; anonymous access; explicit public projection isolation, bookmarking and withdrawal; admin permission; cookie flags and password hash; logout/session rotation; CSRF and cross-origin checks; password policy/account-enumeration response; rate limiting; oversized request rejection; SQL-parameterized IDOR probes; security response headers; Graveyard/evaluation version retention and account deletion; and Path A/hard-cap scoring. It is not a full penetration test.

## Phase 2 execution record (2026-12-06)

## Phase 3 implementation status (2026-12-06)

## Phase 3.1 reliability implementation (2026-12-06)

Phase 3.1 adds an optional persistent SQLite worker, safe research-page verification, explicit evidence scoring utilities, an enhancement/package generator, and provider/cost configuration scaffolding. It is still a local development feature, **not an investment-grade system**. SQLite remains the only active database; no PostgreSQL/Docker was installed or used. The existing original idea/evaluation JSON and score remain immutable; job updates live in separate linked tables.

### Durable jobs and operation

- Every new evaluation queues one owner-linked `analysis_jobs` row and seven `agent_runs` rows with status `queued`; no AI/search execution is claimed until a worker runs.
- Claiming uses SQLite `BEGIN IMMEDIATE`, unique idempotency per evaluation, max-attempt bounds, a lease and stale-lease recovery. Every agent result is persisted as it completes, so a process crash can leave explicit completed/queued states rather than a false complete report. Retrying retains previous completed agents and retries failed/missing ones; provider request duplication after a crash between external call and SQLite commit is still possible (no idempotency token at providers).
- Start the web app locally as documented. For interactive/one-process worker mode, explicitly set `$env:DEMONS_EYE_WORKER_ENABLED='1'` before app startup; use the **separate worker** in a second local PowerShell window for controlled tests: `& .\.venv\Scripts\python.exe .\analysis_worker.py`. The worker binds no network listener. Keep it stopped unless analysis is needed. SQLite serializes writers; run one worker only.
- In report view click **Run analyst research** (requires same-process worker opt-in); cancel requests persist and stop after the in-flight provider operation. The job status API returns persisted events/progress. CLI worker polls queued jobs automatically. A lease is 180 seconds by default; only applications with external calls reliably below the lease should use this default. Long calls may expire and duplicate after restart; configure provider timeout below lease.
- `DEMONS_EYE_JOB_MAX_ATTEMPTS` (1–5, default 3), `DEMONS_EYE_DAILY_JOB_LIMIT` (1–200, default 20), `DEMONS_EYE_MAX_AGENTS` (1–7), `DEMONS_EYE_MAX_TOKENS_PER_AGENT` (200–2000), `DEMONS_EYE_MAX_RESEARCH_QUERIES` (up to 4), and `DEMONS_EYE_AI_TIMEOUT_SECONDS` (5–90) bound work. Current per-user daily limit counts queued evaluations. Per-job/user monetary spending ceiling is not fully enforced because usage pricing/token metering is not supplied by the existing SDK adapter; no estimated cost is displayed as real.

### Provider and research setup

- Mock mode is the automated test mode; `tests/test_venture_intelligence.py` uses fake model/search responses and makes no live requests.
- To enable real model calls only after reviewing provider data retention and cost, set `DEMONS_EYE_AI_ENABLED=1`, `OPENAI_API_KEY`, and optionally `OPENAI_BASE_URL`, `DEMONS_EYE_MODEL`. API keys remain server-side, never in the frontend. The default configuration is disabled even if a key happens to exist. The app submits a separate call to each analyst. Remove the key/disable opt-in to stop calls. **No live credentials existed during Phase 3.1 verification; no real provider call was made.**
- Brave research: set `DEMONS_EYE_BRAVE_SEARCH_API_KEY` to use at most four Brave Search API queries, up to eight results. Search snippets are unverified. To attempt page verification set `DEMONS_EYE_VERIFY_RESEARCH_PAGES=1`. The retrieval implementation uses HTTPS/TLS, DNS global-IP checks, no credentials/cookies, DNS resolution pinned to the socket address, redirects revalidated, content-type and size limits, timeout and script/style/form exclusion. Still do not treat successful HTTP retrieval as source authority or proof of a claim. Page verification is opt-in and was only tested with mocks; actual network retrieval, DNS rebinding resilience under adversarial infrastructure, source reliability and contradiction detection have **not** been externally audited. Any request failure stays an unverified snippet. No live Brave key/request was available.
- Explicit analysis modes: initial `heuristic_screening` is only the existing DEMON keyword score; separately queued work is `not_started/queued`, then job state reflects provider result. Do not equate heuristic screening with live AI. `live_ai_plus_verified_research` should only be reported after a real provider call and successfully fetched source pages; this environment has no such execution.

### Evidence, score, enhancement and package

- Existing DEMON category weights are unchanged and sum to 100. `demon_engine.RUBRIC` documents criteria/positive/negative indicators and analyst attribution. `score_from_assessments` is a deterministic evidence rubric that ignores model scores and only counts references marked verified. It is currently a separately callable scorer; it does **not replace the historical category values** in `evaluate()` or transparently convert pending background agent JSON into an original-snapshot score. The current score remains a keyword heuristic and not an evidence-based investment score. Never label it as “investment-grade.”
- Separate `research_verification.evidence_confidence()` computes an indicator independent of potential. The indicators remain simplistic and source reliability is not independently adjudicated.
- Original score `>90` triggers a provisional enhancement and private JSON package; `90` does not. The original evaluation is immutable. Enhanced score is separately computed by deterministic rubric, and absent verified references it is zero/low confidence; this intentionally avoids automatic self-scoring.
- `venture_generation.calculate_market_size()` and `calculate_unit_economics()` calculate from explicit inputs and return not-calculated when inputs are missing. No market size, actual financial forecast, funding need, customer count, revenue or traction is invented. Scenario/pitch content is a provisional hypothesis package with a 12-slide outline, memo, objection list and founder Q&A; it is **not investment-ready**.
- `/api/ideas/<id>/investor-package` is owner-scoped JSON export. PDF/PPTX are **not implemented** (no reportlab/python-pptx installed; no dependencies were installed). Use JSON export only.

### Phase 3.1 verification state

- Targeted test suite includes durable job claim/completion/owner isolation, stale-lease bounded recovery, interrupted partial persistence, cancel/idempotency controls, SQLite backup/restore with job state, prompt/schema/URL controls, mocked Brave and OpenAI-compatible provider behavior, score rubric weights, 90 boundary, source fetch security cases, arithmetic, package generation, and existing application tests. `python -m pytest -q tests/test_application.py tests/test_venture_intelligence.py test_demons_eye.py`: **69 passed, 1 warning** (ephemeral Flask secret warning in test shell).
- Live OpenAI: **not run** (no key and explicit opt-in absent). Live Brave: **not run**. Real page retrieval: **not run**. PostgreSQL/Docker: **not run**. PDF/PPTX: **not run/not implemented**.
- SQLite additions include workflow event, enhanced concept, startup package tables and lease/timing/usage columns; schema is additive. The protected pre-Phase-2 backup remains untouched. SQLite backup restoration with the new job tables was not tested in this phase; use `scripts/sqlite_backup.py` on a separate rehearsal copy and verify before operational use.

### Remaining critical blockers

1. Initial submission's score is still the old heuristic, not the evidence rubric. Full reconciliation of completed analyst assessments into a **new immutable evaluation version** (without changing the original score) remains to implement.
2. The worker currently invokes the synchronous provider adapter for all seven agents; no per-agent low-cost/strong-model routing, reliable token counts, provider pricing table, enforced dollar spending ceiling, true parallelism, or shared multi-process concurrency test exists.
3. Contradictory claims are not automatically extracted/clustered, and retrieved pages are not independently rated as authoritative. Snippets/page excerpts are untrusted.
4. The 90+ package is deterministic and provisional. It does not generate factual market figures, fully personalized design or PDF/PPTX; no genuine live agent/research run has occurred.
5. Thorough race tests across multiple real processes, process-kill recovery test against the actual app DB, and restoration from a backup containing in-flight/finished Phase 3.1 jobs remain unrun. Worker execution is local, one worker recommended.

Phase 3 has started as an additive SQLite implementation; this is **not** an investment-grade diligence system yet. SQLite remains the sole active backend. No PostgreSQL/Docker infrastructure or live database cutover was performed. The protected pre-Phase-2 backup was not modified. The live SQLite database was opened by normal app initialization, which added only the Phase 3 job/agent/source/usage tables and index; no account, idea, evaluation, or package data was added/deleted. Existing private/public projection rules remain in force.

### AI and research configuration

- Provider SDK: the optional `openai` Python SDK is installed. It was previously only used by standalone `aifreetoken.py`; that script is not part of the application request path.
- **No `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `DEMONS_EYE_MODEL`, or `DEMONS_EYE_BRAVE_SEARCH_API_KEY` was configured at Phase 3 inspection.** No real model or external search request was made.
- Optional model provider: set `DEMONS_EYE_AI_ENABLED=1`, `OPENAI_API_KEY`, optional `OPENAI_BASE_URL`, and `DEMONS_EYE_MODEL` to explicitly enable seven individual OpenAI-compatible structured calls. Keys stay server-side; do not enable with confidential inputs until provider retention/data terms are reviewed. Maximum tokens, timeout and worker count are bounded by `DEMONS_EYE_MAX_TOKENS_PER_AGENT`, `DEMONS_EYE_AI_TIMEOUT_SECONDS`, and `DEMONS_EYE_MAX_AGENTS`.
- Optional research adapter: `DEMONS_EYE_BRAVE_SEARCH_API_KEY` enables at most four bounded Brave Search API requests (up to eight snippets total) with request timeouts. Search snippets are unverified leads, not market facts. The adapter does not fetch arbitrary result pages, so SSRF/page injection risks are reduced; there is no dedicated source-opening/extraction, authoritative-source weighting, contradictions analysis, validated TAM/SAM/SOM, or verified publication-date service yet.
- With provider credentials absent, the seven specialist records are queued and remain `not_started` until a worker actually runs. They are never represented as completed heuristic analysts on submission. The separate worker, recovery/retry and persisted progress details are documented in Phase 3.1 below.
- Every category score remains from `demon_engine.evaluate`; model-emitted category/overall numbers are not used in score calculation. Heuristic evidence confidence remains low. Financial scenario rows intentionally contain unknown numeric values; assumptions are explicitly labeled, not forecasts.

### Implemented/tested classification

| Capability | Classification |
|---|---|
| Optional OpenAI-compatible structured output, seven distinct specialist prompts, explicit opt-in, schema/source-ID validation, bounded calls, error/partial-failure labeling | Implemented; provider SDK code tested with mocks only; **no live provider test** |
| Brave search adapter, HTTPS citation filtering, research timestamp, bounded queries/results, no arbitrary webpage fetch | Implemented; adapter tested with mocked HTTP only; **no live key/request** |
| Deterministic score separated from model output; confidence and category breakdown | Implemented and tested; underlying DEMON score remains the prior keyword heuristic, not validated investment scoring |
| SQLite analysis jobs, per-agent runs, source rows, usage/latency rows with owner-bound FKs; private job and usage endpoints | Implemented and tested on isolated SQLite; synchronous completion only; retry/recovery and cost calculation not implemented |
| Frontend report source links, analyst outputs, completion/provider labels, scenario assumptions, original strict >90 package behavior | Implemented and regression tested; no PDF/PPTX export, comparison UI, true progress stream, or separate enhanced rescore |
| Background queue, end-to-end live research/model workflows, full analyst-specific modules and reconciliation, actual investor financial models/package, community/prompt attack suite, resource quotas | Partially implemented or not implemented; see blockers below |

### Phase 3 blockers

- No model/search credentials; live model/search integration and actual provider latency/cost checks are unrun. Explicit feature opt-in is required to send idea text to a third party.
- No background worker/task queue and no per-user persistent spending cap (current evaluation count remains process-local). Current seven-call synchronous workflow can be slow/expensive when explicitly enabled. Set a small max-agent/token limit for experiments.
- No research page opener; source snippets are not authoritative research. Do not rely on TAM/SAM/SOM, customer demand, pricing, regulation, competitors, or financial claims without independent citations and validation.
- Existing DEMON score is deterministic but keyword-based. Its fixed weights/guardrails are preserved; it is **not** a defensible VC score. LLM numeric ratings are intentionally excluded from the final score.
- Existing 90+ package remains hypothesis/outline content, not the complete investor package demanded by Phase 3. No enhanced separate rescore is asserted. Do not publish automatically; explicit Special Vault publication remains unchanged.
- Prompt injection/system-prompt attack tests currently cover mocked malicious source snippets, not a live model, arbitrary webpages, documents, or tools. No user-upload ingestion or vector retrieval was added.
- No PDF/PPTX generation, investor room expansion UI, externally validated financial scenarios, provider-cost estimation, or true background recovery.

### Verification

Targeted command: `python -m pytest -q tests/test_application.py test_demons_eye.py tests/test_venture_intelligence.py` — **54 passed, 1 warning** (application session secret not set in the test shell). Tests use isolated SQLite/mocked HTTP/model providers. No test should be interpreted as a live OpenAI/Brave or market-research pass.

The live database schema was initialized additively by importing the app: before this phase hash was `e3348a447063a9bfd5fec4db6474d62e65c4a92f7b3389f84a1bd7ed84c2d863`; after adding schema the file hash is expected to change. The latest integrity result was `ok`, zero FK violations, one account, zero ideas and zero evaluations. Protected backup hash remains `c685853ddd11ffa456c0fa5f1db3319fc425a91daaa9358d4275d8a8622bdfa9`.

### Data recovery

- Verified source backup: `backups/demons_eye_pre_phase2_20261205T192520Z.sqlite3` (78,824 bytes; SHA-256 `c685853ddd11ffa456c0fa5f1db3319fc425a91daaa9358d4275d8a8622bdfa9`). The SQLite online backup reports `integrity_check=ok` and 0 FK violations. It contained 1 user, 0 owned ideas/evaluations/publications/bookmarks, and the pre-existing legacy table.
- Separately executed backup/restore drill: `backups/demons_eye_verified_restore_test.sqlite3` (integrity OK; 0 FK violations; counts compare against a temporary restored copy). It contains a snapshot of the local test database at the time of the drill. Backups are ignored by source control.
- No destructive SQLite-to-PostgreSQL import or schema cutover was performed. Migration/rollback ETL is not implemented. See `migrations/README.md`.

### Test/scanner results

| Check | Result | Scope / limit |
|---|---|---|
| Baseline before phase 2 | 12/12 unittest tests passed | Existing Flask/SQLite MVP. |
| Current pytest application/security suite | **20 passed, 1 skipped** | PostgreSQL RLS live test skipped: no PostgreSQL connection configured. |
| Current `unittest -q test_demons_eye` | **19 passed** | Separate run of the same suite. |
| `py_compile` | Passed | Application, analyst, backup, pytest, and migration Python files. |
| Alembic `upgrade head --sql` | Passed | PostgreSQL **offline SQL generation only**; did not execute SQL on PostgreSQL. |
| Bandit (`-ll`) | **0 findings** | Six named Python application/support files; report `security-bandit-report.json` (local report ignored by Git). |
| pip-audit | **55 packages; 0 known vulnerabilities** | `requirements-demons-eye.txt`; point-in-time advisory DB. Report `security-pip-audit-report.json` (local report ignored by Git). |
| SQLite backup / restore drill | Passed | Local SQLite only; not a PostgreSQL backup/restore drill. |
| PostgreSQL migration execution and RLS verification | **NOT RUN / BLOCKED** | No local PostgreSQL service, Docker, `psql`, database URL, or credentials. The pytest case skips explicitly. |
| Phase 2.5 SQLite source reconciliation manifest | Executed, read-only | `backups/phase25_sqlite_reconciliation_source_manifest.json`; 1 account, 0 ideas/reports/publications/bookmarks, 0 detected orphans; no PostgreSQL connection/import or destination comparison. |
| Phase 2.5 current regression rerun | **20 passed, 1 skipped** | `tests/postgres/test_rls_policies.py` skipped for unavailable PostgreSQL/credentials; all 20 non-PG pytest checks passed. `unittest -q test_demons_eye`: 19 passed. |
| Alembic DDL re-render after HMAC RLS draft | Passed offline only | `backups/alembic_postgres_offline_review.sql`; not executed by PostgreSQL. |
| Security workflow syntax after Phase 2.5 edits | YAML parse passed | No hosted GitHub workflow execution; its Postgres test bootstrap still needs DBA/security review. |
| Semgrep, Gitleaks, Trivy, detect-secrets, OWASP ZAP, Schemathesis HTTP DAST | **NOT RUN locally** | Binaries/services are not installed; CI definitions were added but have not run in this repository. Not represented as passing. |
| Authenticated PostgreSQL/tenant-role DAST, performance/concurrency, upload malware, prompt injection | **NOT RUN / not implemented** | No running Postgres-backed API, file uploads, external search, or LLM agent/tools. |

Scanner JSON report outputs are generated at `security-bandit-report.json` and `security-pip-audit-report.json` when the corresponding commands complete. These local generated files are intentionally ignored by Git to avoid committing workstation-specific audit outputs; CI is configured to upload their generated reports as workflow artifacts. Current Bandit report: 0 findings at medium/high; current pip-audit report: 55 scanned, 0 known vulnerabilities.

## Phase 2 changes and architectural boundary

- `demon_agents.py` now has seven distinct structured analyst modules. These are deterministic heuristic lenses only, **not** LLM agents or live research. It explicitly emits no uncited competitor, TAM/SAM/SOM or financial claims. A `>90` original score generates a separate provisional MVP/venture-package artifact and pitch-deck outline and stores it in the authenticated owner's vault. Its enhanced score remains `null`; the original score is unchanged.
- SQLite persists the complete report on initial insert; append-only evaluation identity/score/history triggers, owner-bound composite foreign keys, and package ownership constraints are exercised in tests. Follow-up idea status transitions do not modify prior report snapshots.
- The pre-existing `aifreetoken.py` helper no longer contains suspicious credential-like strings or a tunnel URL; it reads `OPENAI_API_KEY` and optional `OPENAI_BASE_URL` and fails closed if no key exists. No AI provider is configured or contacted.
- `migrations/versions/20261205_01_postgres_rls.py`, `postgres_security.py`, Alembic configuration, and a real-PostgreSQL pytest target are **unexecuted migration/runtime scaffolding**. The live Flask app still uses SQLite and does not use this SQLAlchemy/RLS connection layer. Do **not** run this migration against an existing/production database, do not claim RLS has been verified, and do not cut over. CI role/policy setup also needs an actual isolated CI run and DBA review.
- The Phase 2.5 RLS draft uses a signed transaction-local tenant GUC; this is **unverified and not accepted as a security boundary** against arbitrary SQL under a compromised app runtime. See the threat-boundary analysis and CI-fixture warning in `migrations/README.md`. The checked-in CI PostgreSQL bootstrap needs further DBA/security review and an actual isolated run; it must not be reported as a successful RLS gate.
- PostgreSQL installer discovery: `winget search postgresql` lists `PostgreSQL.PostgreSQL.17` and `.18`, but there is no local PostgreSQL server/tooling. Installing or initializing a Windows service requires explicit machine-level authorization and a deliberately disposable cluster; installation was not performed.
- Application startup deliberately rejects `DEMONS_EYE_ENV=production` and `staging` until a PostgreSQL-backed runtime and live tenant isolation tests exist. Local development remains compatible with SQLite.
- A CI workflow exists at `.github/workflows/security.yml`. No GitHub workflow run is available yet. The workflow must pass and be reviewed, especially its disposable Postgres fixture role, workflow dependency/security setup and unexecuted scans, before it can qualify as a release gate.

## Honest security assessment

| Area | Executed here | Results / limits |
|---|---|---|
| Application unit/security regression suite | Yes, locally against Flask test client and isolated SQLite DB | See execution result; no external system contacted. |
| Cross-user/IDOR authorization endpoints | Yes | Tests cover owner A and owner B across idea access, rescore, archive, publish, delete, history and export. SQLite has no RLS. |
| CSRF, session, password hashing, access checks | Yes, targeted regression tests | No verified email, recovery, MFA, revocation list, Redis sessions, or production reverse proxy. |
| SQL injection and reflected/stored-XSS probes | Limited targeted tests | Parameterized SQL, explicit JSON output, HTML escaping, CSP; not a comprehensive fuzzed penetration test. The browser CSP allows inline app script/style for this single-file MVP; a production CSP nonce/hash and bundled static assets are recommended. |
| SSRF, unsafe uploads, ZIP bombs, malware, prompt injection, vector cross-tenant access | Not run / not applicable | No external fetch, uploaded documents, tools, or vector index are implemented. Add an isolated ingestion pipeline before enabling uploads. |
| SAST/SCA/secrets/container/DAST | Partial — Bandit and pip-audit executed; Semgrep, secret scanners and DAST not run | Bandit reported zero medium/high findings. pip-audit reported zero known vulnerabilities across 55 packages in `requirements-demons-eye.txt`. Semgrep, Gitleaks, detect-secrets, Trivy and OWASP ZAP were unavailable/unexecuted. No scanner findings beyond executed tools are implied. |
| TLS, database at-rest encryption, backup recovery, monitoring, incident response | Not verified | Local SQLite / development server only; not production-ready. |

### Release-blocking prerequisites

Before a multi-user public deployment: migrate to PostgreSQL and verified owner-scoped RLS; add Alembic migrations and a restricted DB role; replace process-local rate limits with Redis/API gateway quotas and AI spending caps; deploy behind a correctly configured HTTPS reverse proxy with secure cookies and a stable managed secret; add verified email, secure reset/MFA, session revocation, secure account recovery, audit/retention policies and encrypted backups; configure centralized redacted logs, monitoring and incident response; integrate CI with SAST, SCA, secret and container scanning; independently test every authenticated API and proxy/CSRF behavior; add community abuse reporting/moderation and public cache invalidation; conduct an independent threat review and penetration test. Do not store API credentials in code or frontend JavaScript.

OWASP-inspired threat coverage includes authentication/session control, horizontal/vertical access boundaries, CSRF, XSS, SQL injection/IDOR, payload sizing, rate limiting, data export/public projection, and deletion. This checklist is not a statement of OWASP compliance or overall security.