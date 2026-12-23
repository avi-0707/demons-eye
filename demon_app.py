"""Security-conscious local DEMON'S EYE vault MVP. Use a secret key and HTTPS in production."""
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
import uuid
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
from threading import Lock

from flask import Flask, abort, g, jsonify, make_response, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from demon_engine import evaluate
from venture_intelligence import deterministic_score_breakdown

ROOT = Path(__file__).resolve().parent
DATABASE = Path(os.environ.get("DEMONS_EYE_DB", ROOT / "demons_eye.sqlite3"))
SECRET_KEY = os.environ.get("DEMONS_EYE_SECRET_KEY")
DEPLOYMENT_ENV = os.environ.get("DEMONS_EYE_ENV", "development").lower()
if DEPLOYMENT_ENV in {"production", "staging"} and (not SECRET_KEY or len(SECRET_KEY) < 32):
    raise RuntimeError("DEMONS_EYE_SECRET_KEY (32+ characters) is required in production/staging.")
if DEPLOYMENT_ENV in {"production", "staging"} and os.environ.get("DEMONS_EYE_COOKIE_SECURE", "0") != "1":
    raise RuntimeError("DEMONS_EYE_COOKIE_SECURE=1 is required in production/staging.")
if DEPLOYMENT_ENV == "production":
    raise RuntimeError("Production startup is disabled until the PostgreSQL tenant-aware runtime repository is implemented and RLS-tested; SQLite MVP is development-only.")
if DEPLOYMENT_ENV == "staging":
    raise RuntimeError("Staging startup is disabled until the PostgreSQL-backed runtime is implemented and live RLS-tested; SQLite MVP is development-only.")
app = Flask(__name__, template_folder=str(ROOT / "templates"))
app.config.update(
    SECRET_KEY=SECRET_KEY or secrets.token_hex(32),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("DEMONS_EYE_COOKIE_SECURE", "0") == "1",
    PERMANENT_SESSION_LIFETIME=60 * 60 * 12,
    MAX_CONTENT_LENGTH=64 * 1024,
    JSON_SORT_KEYS=False,
)
if not SECRET_KEY:
    import warnings
    warnings.warn("DEMONS_EYE_SECRET_KEY not set; login sessions will expire when the application restarts.", RuntimeWarning)

RATE_LOCK = Lock()
RATE_BUCKETS = {}
DUMMY_PASSWORD_HASH = generate_password_hash("constant-time-dummy-account-password")
COMMUNITY_SQL = {
    (False, False, False): "SELECT sv.id,sv.content,sv.creator_alias,sv.public_score,sv.include_score,sv.created_at,EXISTS(SELECT 1 FROM bookmarks b WHERE b.user_id=? AND b.special_id=sv.id) bookmarked FROM special_vault sv WHERE 1=1 ORDER BY sv.created_at DESC LIMIT 50",
    (False, False, True): "SELECT sv.id,sv.content,sv.creator_alias,sv.public_score,sv.include_score,sv.created_at,EXISTS(SELECT 1 FROM bookmarks b WHERE b.user_id=? AND b.special_id=sv.id) bookmarked FROM special_vault sv WHERE 1=1 ORDER BY sv.public_score DESC, sv.created_at DESC LIMIT 50",
    (True, False, False): "SELECT sv.id,sv.content,sv.creator_alias,sv.public_score,sv.include_score,sv.created_at,EXISTS(SELECT 1 FROM bookmarks b WHERE b.user_id=? AND b.special_id=sv.id) bookmarked FROM special_vault sv WHERE (json_extract(sv.content,'$.title') LIKE ? OR json_extract(sv.content,'$.description') LIKE ? OR json_extract(sv.content,'$.problem') LIKE ?) ORDER BY sv.created_at DESC LIMIT 50",
    (True, False, True): "SELECT sv.id,sv.content,sv.creator_alias,sv.public_score,sv.include_score,sv.created_at,EXISTS(SELECT 1 FROM bookmarks b WHERE b.user_id=? AND b.special_id=sv.id) bookmarked FROM special_vault sv WHERE (json_extract(sv.content,'$.title') LIKE ? OR json_extract(sv.content,'$.description') LIKE ? OR json_extract(sv.content,'$.problem') LIKE ?) ORDER BY sv.public_score DESC, sv.created_at DESC LIMIT 50",
    (False, True, False): "SELECT sv.id,sv.content,sv.creator_alias,sv.public_score,sv.include_score,sv.created_at,EXISTS(SELECT 1 FROM bookmarks b WHERE b.user_id=? AND b.special_id=sv.id) bookmarked FROM special_vault sv WHERE json_extract(sv.content,'$.industry')=? ORDER BY sv.created_at DESC LIMIT 50",
    (False, True, True): "SELECT sv.id,sv.content,sv.creator_alias,sv.public_score,sv.include_score,sv.created_at,EXISTS(SELECT 1 FROM bookmarks b WHERE b.user_id=? AND b.special_id=sv.id) bookmarked FROM special_vault sv WHERE json_extract(sv.content,'$.industry')=? ORDER BY sv.public_score DESC, sv.created_at DESC LIMIT 50",
    (True, True, False): "SELECT sv.id,sv.content,sv.creator_alias,sv.public_score,sv.include_score,sv.created_at,EXISTS(SELECT 1 FROM bookmarks b WHERE b.user_id=? AND b.special_id=sv.id) bookmarked FROM special_vault sv WHERE (json_extract(sv.content,'$.title') LIKE ? OR json_extract(sv.content,'$.description') LIKE ? OR json_extract(sv.content,'$.problem') LIKE ?) AND json_extract(sv.content,'$.industry')=? ORDER BY sv.created_at DESC LIMIT 50",
    (True, True, True): "SELECT sv.id,sv.content,sv.creator_alias,sv.public_score,sv.include_score,sv.created_at,EXISTS(SELECT 1 FROM bookmarks b WHERE b.user_id=? AND b.special_id=sv.id) bookmarked FROM special_vault sv WHERE (json_extract(sv.content,'$.title') LIKE ? OR json_extract(sv.content,'$.description') LIKE ? OR json_extract(sv.content,'$.problem') LIKE ?) AND json_extract(sv.content,'$.industry')=? ORDER BY sv.public_score DESC, sv.created_at DESC LIMIT 50",
}
ADMIN_COUNT_SQL = {
    "users": "SELECT COUNT(*) FROM users",
    "ideas": "SELECT COUNT(*) FROM ideas",
    "evaluations": "SELECT COUNT(*) FROM evaluations",
    "special_vault": "SELECT COUNT(*) FROM special_vault",
    "venture_packages": "SELECT COUNT(*) FROM venture_packages",
}


def now():
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def connect():
    db = sqlite3.connect(DATABASE, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def initialize():
    with connect() as db:
        legacy = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='evaluations'").fetchone()
        if legacy:
            columns = {row[1] for row in db.execute("PRAGMA table_info(evaluations)")}
            if "owner_id" not in columns:
                # Preserve the previous anonymous demo rows with a stable,
                # collision-safe legacy name; never expose ownerless rows.
                suffix = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (f"legacy_evaluations_{suffix}",)).fetchone():
                    raise RuntimeError("Legacy migration name collision; preserve the database and retry after inspection.")
                db.execute(f"ALTER TABLE evaluations RENAME TO legacy_evaluations_{suffix}")
        existing_packages = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='venture_packages'").fetchone()
        if existing_packages:
            package_columns = {row[1] for row in db.execute("PRAGMA table_info(venture_packages)")}
            if "owner_id" not in package_columns:
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='legacy_venture_packages'").fetchone():
                    raise RuntimeError("Legacy startup-package table already exists; preserve the database and migrate manually.")
                db.execute("ALTER TABLE venture_packages RENAME TO legacy_venture_packages")
        db.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL, alias TEXT NOT NULL, is_admin INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL, disabled INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS ideas (
            id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            title TEXT NOT NULL, idea TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS ideas_id_owner_unique ON ideas(id, owner_id);
        CREATE INDEX IF NOT EXISTS ideas_owner_updated ON ideas(owner_id, updated_at DESC);
        CREATE TABLE IF NOT EXISTS evaluations (
            id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            idea_id TEXT NOT NULL,
            created_at TEXT NOT NULL, score INTEGER NOT NULL, decision TEXT NOT NULL, report TEXT NOT NULL,
            FOREIGN KEY(idea_id, owner_id) REFERENCES ideas(id, owner_id) ON DELETE CASCADE
        );
        CREATE UNIQUE INDEX IF NOT EXISTS evaluations_id_owner_unique ON evaluations(id, owner_id);
        CREATE INDEX IF NOT EXISTS evaluations_owned_idea_unique ON evaluations(idea_id, owner_id);
        CREATE INDEX IF NOT EXISTS evaluations_owner_idea ON evaluations(owner_id, idea_id, created_at DESC);
        CREATE TABLE IF NOT EXISTS venture_packages (
            id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            idea_id TEXT NOT NULL,
            evaluation_id TEXT NOT NULL,
            created_at TEXT NOT NULL, package TEXT NOT NULL,
            UNIQUE(owner_id, idea_id, evaluation_id),
            FOREIGN KEY(idea_id, owner_id) REFERENCES ideas(id, owner_id) ON DELETE CASCADE,
            FOREIGN KEY(evaluation_id, owner_id) REFERENCES evaluations(id, owner_id) ON DELETE CASCADE
        );
        CREATE TRIGGER IF NOT EXISTS evaluations_owner_insert BEFORE INSERT ON evaluations
        WHEN NOT EXISTS (SELECT 1 FROM ideas i WHERE i.id=NEW.idea_id AND i.owner_id=NEW.owner_id)
        BEGIN SELECT RAISE(ABORT, 'evaluation idea owner mismatch'); END;
        CREATE TRIGGER IF NOT EXISTS evaluations_owner_update BEFORE UPDATE OF idea_id, owner_id ON evaluations
        WHEN NOT EXISTS (SELECT 1 FROM ideas i WHERE i.id=NEW.idea_id AND i.owner_id=NEW.owner_id)
        BEGIN SELECT RAISE(ABORT, 'evaluation idea owner mismatch'); END;
        CREATE TRIGGER IF NOT EXISTS evaluations_immutable BEFORE UPDATE OF id, owner_id, idea_id, created_at, score, decision ON evaluations
        BEGIN SELECT RAISE(ABORT, 'evaluation history is immutable'); END;
        CREATE TRIGGER IF NOT EXISTS venture_packages_owner_insert BEFORE INSERT ON venture_packages
        WHEN NOT EXISTS (SELECT 1 FROM ideas i JOIN evaluations e ON e.idea_id=i.id AND e.owner_id=i.owner_id WHERE i.id=NEW.idea_id AND i.owner_id=NEW.owner_id AND e.id=NEW.evaluation_id)
        BEGIN SELECT RAISE(ABORT, 'package evaluation owner mismatch'); END;
        CREATE TRIGGER IF NOT EXISTS evaluations_report_immutable BEFORE UPDATE OF report ON evaluations
        WHEN json_extract(OLD.report,'$.score') != json_extract(NEW.report,'$.score')
          OR json_extract(OLD.report,'$.idea_id') != json_extract(NEW.report,'$.idea_id')
          OR json_extract(OLD.report,'$.created_at') != json_extract(NEW.report,'$.created_at')
        BEGIN SELECT RAISE(ABORT, 'evaluation score and identity are immutable'); END;
        CREATE TABLE IF NOT EXISTS special_vault (
            id TEXT PRIMARY KEY, idea_id TEXT NOT NULL UNIQUE REFERENCES ideas(id) ON DELETE CASCADE,
            creator_alias TEXT, content TEXT NOT NULL, public_score INTEGER NOT NULL,
            include_score INTEGER NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS bookmarks (
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            special_id TEXT NOT NULL REFERENCES special_vault(id) ON DELETE CASCADE,
            created_at TEXT NOT NULL, PRIMARY KEY(user_id, special_id)
        );
        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT, actor_id TEXT, action TEXT NOT NULL,
            resource_id TEXT, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS analysis_jobs (
            id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            idea_id TEXT NOT NULL, evaluation_id TEXT NOT NULL, status TEXT NOT NULL,
            stage TEXT NOT NULL, progress INTEGER NOT NULL DEFAULT 0,
            intelligence TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            UNIQUE(owner_id, id),
            FOREIGN KEY(idea_id, owner_id) REFERENCES ideas(id, owner_id) ON DELETE CASCADE,
            FOREIGN KEY(evaluation_id, owner_id) REFERENCES evaluations(id, owner_id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS analysis_jobs_owner_created ON analysis_jobs(owner_id, created_at DESC);
        CREATE TABLE IF NOT EXISTS agent_runs (
            id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            job_id TEXT NOT NULL, agent_id TEXT NOT NULL, status TEXT NOT NULL,
            result TEXT, error TEXT, created_at TEXT NOT NULL,
            UNIQUE(owner_id, id), UNIQUE(job_id, agent_id),
            FOREIGN KEY(job_id, owner_id) REFERENCES analysis_jobs(id, owner_id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS research_sources (
            id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            job_id TEXT NOT NULL, source_id TEXT NOT NULL, title TEXT NOT NULL,
            publisher TEXT NOT NULL, publication_date TEXT NOT NULL, research_date TEXT NOT NULL,
            url TEXT NOT NULL, finding TEXT NOT NULL, quality TEXT NOT NULL,
            UNIQUE(job_id, source_id),
            FOREIGN KEY(job_id, owner_id) REFERENCES analysis_jobs(id, owner_id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS ai_usage_records (
            id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            job_id TEXT NOT NULL, agent_id TEXT NOT NULL, provider TEXT NOT NULL,
            model TEXT, status TEXT NOT NULL, latency_ms INTEGER NOT NULL DEFAULT 0,
            estimated_cost_usd REAL, created_at TEXT NOT NULL,
            FOREIGN KEY(job_id, owner_id) REFERENCES analysis_jobs(id, owner_id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS workflow_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            job_id TEXT NOT NULL, event_type TEXT NOT NULL, stage TEXT NOT NULL,
            detail TEXT NOT NULL, created_at TEXT NOT NULL,
            FOREIGN KEY(job_id, owner_id) REFERENCES analysis_jobs(id, owner_id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS enhanced_ideas (
            id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            idea_id TEXT NOT NULL, original_evaluation_id TEXT NOT NULL,
            concept TEXT NOT NULL, rationale TEXT NOT NULL, enhanced_evaluation TEXT NOT NULL,
            created_at TEXT NOT NULL, UNIQUE(idea_id,original_evaluation_id),
            FOREIGN KEY(idea_id,owner_id) REFERENCES ideas(id,owner_id) ON DELETE CASCADE,
            FOREIGN KEY(original_evaluation_id,owner_id) REFERENCES evaluations(id,owner_id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS startup_packages (
            id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            idea_id TEXT NOT NULL, evaluation_id TEXT NOT NULL,
            package TEXT NOT NULL, created_at TEXT NOT NULL,
            UNIQUE(owner_id,idea_id,evaluation_id),
            FOREIGN KEY(idea_id,owner_id) REFERENCES ideas(id,owner_id) ON DELETE CASCADE,
            FOREIGN KEY(evaluation_id,owner_id) REFERENCES evaluations(id,owner_id) ON DELETE CASCADE
        );
        """)
        # Additive schema evolution for databases created by earlier Phase 3 builds.
        job_columns = {row[1] for row in db.execute("PRAGMA table_info(analysis_jobs)")}
        for column, declaration in {
            "lease_owner": "TEXT", "lease_until": "TEXT", "attempt": "INTEGER NOT NULL DEFAULT 0",
            "max_attempts": "INTEGER NOT NULL DEFAULT 3", "cancel_requested": "INTEGER NOT NULL DEFAULT 0",
            "started_at": "TEXT", "completed_at": "TEXT", "duration_ms": "INTEGER",
            "idempotency_key": "TEXT", "error": "TEXT",
        }.items():
            if column not in job_columns:
                db.execute(f"ALTER TABLE analysis_jobs ADD COLUMN {column} {declaration}")
        db.executescript("""
        CREATE TABLE IF NOT EXISTS final_evaluations (
            id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            idea_id TEXT NOT NULL, job_id TEXT NOT NULL, created_at TEXT NOT NULL,
            score REAL NOT NULL CHECK(score BETWEEN 0 AND 100), report TEXT NOT NULL,
            UNIQUE(owner_id,job_id), UNIQUE(id,owner_id),
            FOREIGN KEY(idea_id,owner_id) REFERENCES ideas(id,owner_id) ON DELETE CASCADE,
            FOREIGN KEY(job_id,owner_id) REFERENCES analysis_jobs(id,owner_id) ON DELETE CASCADE
        );
        CREATE TRIGGER IF NOT EXISTS final_evaluations_immutable
        BEFORE UPDATE ON final_evaluations BEGIN SELECT RAISE(ABORT,'final evaluation is immutable'); END;
        """)
        db.execute("CREATE TABLE IF NOT EXISTS job_contradictions (id TEXT PRIMARY KEY,owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,job_id TEXT NOT NULL,claim_a TEXT NOT NULL,claim_b TEXT NOT NULL,analyst_a TEXT NOT NULL,analyst_b TEXT NOT NULL,evidence_a TEXT NOT NULL,evidence_b TEXT NOT NULL,source_credibility TEXT NOT NULL,resolution TEXT NOT NULL,remaining_uncertainty TEXT NOT NULL,created_at TEXT NOT NULL,UNIQUE(job_id,claim_a,claim_b),FOREIGN KEY(job_id,owner_id) REFERENCES analysis_jobs(id,owner_id) ON DELETE CASCADE)")
        job_columns = {row[1] for row in db.execute("PRAGMA table_info(analysis_jobs)")}
        # New jobs can be queued before analysis starts; the legacy columns stay
        # NOT NULL for compatibility and receive an empty JSON object.
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS analysis_jobs_idempotency ON analysis_jobs(owner_id,idempotency_key) WHERE idempotency_key IS NOT NULL")
        db.execute("CREATE INDEX IF NOT EXISTS analysis_jobs_queue ON analysis_jobs(status,created_at)")
        agent_columns = {row[1] for row in db.execute("PRAGMA table_info(agent_runs)")}
        for column, declaration in {"started_at": "TEXT", "completed_at": "TEXT", "duration_ms": "INTEGER", "attempt": "INTEGER NOT NULL DEFAULT 1"}.items():
            if column not in agent_columns:
                db.execute(f"ALTER TABLE agent_runs ADD COLUMN {column} {declaration}")
        source_columns = {row[1] for row in db.execute("PRAGMA table_info(research_sources)")}
        for column, declaration in {"verified": "INTEGER NOT NULL DEFAULT 0", "retrieved_at": "TEXT", "confidence": "TEXT NOT NULL DEFAULT 'low'", "contradiction_group": "TEXT", "excerpt": "TEXT"}.items():
            if column not in source_columns:
                db.execute(f"ALTER TABLE research_sources ADD COLUMN {column} {declaration}")
        usage_columns = {row[1] for row in db.execute("PRAGMA table_info(ai_usage_records)")}
        for column, declaration in {"input_tokens": "INTEGER", "output_tokens": "INTEGER", "research_calls": "INTEGER NOT NULL DEFAULT 0"}.items():
            if column not in usage_columns:
                db.execute(f"ALTER TABLE ai_usage_records ADD COLUMN {column} {declaration}")


initialize()


def json_input():
    value = request.get_json(silent=True)
    return value if isinstance(value, dict) else {}


def csrf_valid():
    expected = session.get("csrf_token", "")
    submitted = request.headers.get("X-CSRF-Token", "") or str(json_input().get("csrf_token", ""))
    if not expected or not submitted or not hmac.compare_digest(expected, submitted):
        return False
    origin = request.headers.get("Origin")
    return not origin or origin.rstrip("/") == request.host_url.rstrip("/")


def csrf_protect():
    # Account bootstrap endpoints are anonymous JSON APIs; enforce an exact
    # same-origin policy there. Authenticated mutations always require the
    # rotating, session-bound synchronizer CSRF token.
    if request.method in {"POST", "PUT", "PATCH", "DELETE"} and g.user is None and request.endpoint not in {"register", "login"}:
        g.auth_missing = True
    if request.endpoint in {"register", "login"}:
        origin = request.headers.get("Origin")
        if origin and origin.rstrip("/") != request.host_url.rstrip("/"):
            return jsonify(error="Cross-origin authentication request rejected"), 403
        return None
    if request.method in {"POST", "PUT", "PATCH", "DELETE"} and not csrf_valid():
        if g.get("auth_missing", False):
            return jsonify(error="Authentication required"), 401
        if request.path.startswith("/api/"):
            return jsonify(error="CSRF token invalid or missing"), 403
        abort(403)


@app.before_request
def load_user_and_enforce_safety():
    g.user = None
    user_id = session.get("user_id")
    if user_id:
        with connect() as db:
            g.user = db.execute("SELECT id, email, alias, is_admin FROM users WHERE id=? AND disabled=0", (user_id,)).fetchone()
        if g.user is None:
            session.clear()
    return csrf_protect()


@app.after_request
def security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    response.headers.setdefault("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
    response.headers.setdefault("Cache-Control", "no-store")
    if request.is_secure:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


def login_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if g.user is None:
            if request.path.startswith("/api/"):
                return jsonify(error="Authentication required"), 401
            return redirect(url_for("home"))
        return fn(*args, **kwargs)
    return wrapped


def rate_limit(name, limit=10, window=60):
    identity = g.user["id"] if g.get("user") is not None else (request.remote_addr or "unknown")
    key = (name, identity)
    current = time.monotonic()
    with RATE_LOCK:
        bucket = [stamp for stamp in RATE_BUCKETS.get(key, []) if current - stamp < window]
        if len(bucket) >= limit:
            RATE_BUCKETS[key] = bucket
            return jsonify(error="Rate limit exceeded; retry later"), 429
        bucket.append(current)
        RATE_BUCKETS[key] = bucket
    return None


def safe_idea(db, idea_id):
    """All private resource lookups bind ownership to the signed-in user."""
    row = db.execute("SELECT * FROM ideas WHERE id=? AND owner_id=?", (idea_id, g.user["id"])).fetchone()
    if row is None:
        abort(404)
    return row


def save_evaluation(db, idea_id, idea_text, title="Untitled concept", status="active", extra=None):
    from venture_intelligence import AGENT_SPECS

    report = evaluate(idea_text)
    eval_id = str(uuid.uuid4())
    created = now()
    report.update({"id": eval_id, "idea_id": idea_id, "created_at": created, "title": title, "status": status})
    report.update({"scoring_methodology_version": "legacy-keyword-screen-v1", "evaluation_mode": "heuristic_screening", "legacy_screening_score": report["score"], "evidence_based_score": None, "evidence_confidence_assessment": {"score": 0, "label": "low", "status": "not_assessed_before_background_job"}, "original_submission_reference": idea_id, "preliminary_only": True})
    # New optional provider-aware analysis; deterministic DEMON score remains
    # authoritative and the provider cannot overwrite it.
    intelligence = {"status": "queued", "provider_status": "not_started", "research": {"status": "not_started", "message": "Analyst research has not run yet; queue a durable analysis job.", "sources": [], "queries": []}, "agents": [{"agent_id": spec["id"], "agent": spec["name"], "status": "queued", "origin": "not_started", "output": None, "error": None} for spec in AGENT_SPECS], "usage": [], "completed_agents": 0, "total_agents": len(AGENT_SPECS), "evidence_confidence": "Low — research and analyst jobs have not run."}
    report["agent_findings"] = [
        {"agent_id": item["agent_id"], "agent": item["agent"], "status": item["status"],
         "origin": item["origin"], "finding": (item["output"] or {}).get("findings", [item["error"]])[0],
         "strengths": [], "weaknesses": (item["output"] or {}).get("risks", []),
         "recommendations": (item["output"] or {}).get("recommended_actions", []),
         "evidence": (item["output"] or {}).get("evidence", []),
         "source_refs": (item["output"] or {}).get("source_refs", []),
         "assumptions": (item["output"] or {}).get("assumptions", []),
         "missing_information": (item["output"] or {}).get("missing_information", []),
         "confidence": (item["output"] or {}).get("confidence", "low"),
         "agent_evaluation": (item["output"] or {}).get("evaluation"), "error": item["error"]}
        for item in intelligence["agents"]
    ]
    report["research_status"] = intelligence["research"]["message"]
    report["research_sources"] = intelligence["research"]["sources"]
    report["research_queries"] = intelligence["research"]["queries"]
    report["research_provider_status"] = "not_started"
    report["analysis_provider_status"] = "not_started"
    report["analysis_status"] = intelligence["status"]
    report["evaluation_mode"] = "heuristic_screening"
    report["completed_agents"] = intelligence["completed_agents"]
    report["total_agents"] = intelligence["total_agents"]
    report["evidence_confidence"] = intelligence["evidence_confidence"]
    report["score_breakdown"] = deterministic_score_breakdown(report, intelligence)
    report["financial_scenarios"] = {
        "status": "not_quantified; no financial performance or forecast is implied",
        "currency": None,
        "period": "12 months from a hypothetical launch; not a forecast",
        "scenarios": [
            {"name": "Conservative", "assumptions": ["No paid conversion until proven", "Include full delivery and support costs", "Assume churn and acquisition costs are adverse"], "revenue": None, "costs": None, "break_even": None},
            {"name": "Base case", "assumptions": ["Use measured pilot conversion, realized price, retention and cost only after experiments"], "revenue": None, "costs": None, "break_even": None},
            {"name": "Optimistic", "assumptions": ["Requires independently validated repeatable acquisition, retention and gross margin"], "revenue": None, "costs": None, "break_even": None},
        ],
        "inputs_needed": ["Price and buyer budget", "Cost to deliver and support", "Conversion and sales cycle", "Retention/churn", "Customer acquisition cost", "Working capital and capital needs"],
    }
    if extra:
        report.update(extra)
    # Compatibility projection for the existing private 90+ package builder.
    # Keep market sizing unknown until sources and geography are validated.
    intelligence["market_sizing"] = {"tam": None, "sam": None, "som": None, "status": "Not estimated: no verified customer counts, geography, pricing or citations."}
    intelligence["financial_assumptions"] = {"status": "No forecasts generated; operating inputs are unavailable."}
    intelligence["research_status"] = intelligence["research"]["message"]
    package = None
    # Insert the complete, immutable report exactly once. Associated artifacts
    # reference this version and are stored in the same owner-bound transaction.
    db.execute("INSERT INTO evaluations VALUES (?, ?, ?, ?, ?, ?, ?)", (eval_id, g.user["id"], idea_id, created, report["score"], report["decision"], json.dumps(report)))
    job_id = str(uuid.uuid4())
    intelligence["evaluation_id"] = eval_id
    intelligence["score_breakdown"] = report["score_breakdown"]
    db.execute("INSERT INTO analysis_jobs(id,owner_id,idea_id,evaluation_id,status,stage,progress,intelligence,created_at,updated_at,max_attempts,idempotency_key) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", (job_id, g.user["id"], idea_id, eval_id, "queued", "queued", 0, json.dumps(intelligence), created, now(), max(1, min(5, int(os.environ.get("DEMONS_EYE_JOB_MAX_ATTEMPTS", "3")))), f"evaluation:{eval_id}"))
    report["analysis_job_id"] = job_id
    # Keep immutable evaluation report and linked intelligence byte-for-byte in sync.
    db.execute("UPDATE evaluations SET report=? WHERE id=? AND owner_id=?", (json.dumps(report), eval_id, g.user["id"]))
    for item in intelligence["agents"]:
        db.execute("INSERT INTO agent_runs(id,owner_id,job_id,agent_id,status,result,error,created_at,attempt) VALUES(?,?,?,?,?,?,?,?,0)", (str(uuid.uuid4()), g.user["id"], job_id, item["agent_id"], "queued", None, None, created))
    for source in intelligence["research"]["sources"]:
        db.execute("INSERT INTO research_sources(id,owner_id,job_id,source_id,title,publisher,publication_date,research_date,url,finding,quality) VALUES(?,?,?,?,?,?,?,?,?,?,?)", (str(uuid.uuid4()), g.user["id"], job_id, source["id"], source["title"], source["publisher"], source["publication_date"], source["research_date"], source["url"], source["finding"], source["quality"]))
    # No AI/search usage is claimed: this request performed heuristic screening only.
    return report


@app.get("/")
def home():
    return render_template("demons_eye.html", user=g.user, csrf=session.setdefault("csrf_token", secrets.token_urlsafe(32)))


@app.get("/api/session")
def session_info():
    token = session.setdefault("csrf_token", secrets.token_urlsafe(32))
    return jsonify(authenticated=g.user is not None, user={"alias": g.user["alias"], "email": g.user["email"]} if g.user else None, csrf_token=token)


@app.post("/api/register")
def register():
    limited = rate_limit("register", 5, 3600)
    if limited:
        return limited
    data = json_input()
    email = str(data.get("email", "")).strip().lower()
    password = str(data.get("password", ""))
    alias = str(data.get("alias", "Founder")).strip()[:50] or "Founder"
    if not re.fullmatch(r"[^\s@]{1,64}@[^\s@.]{1,63}(?:\.[^\s@.]{2,63})+", email) or len(email) > 254:
        return jsonify(error="Enter a valid email address"), 400
    if len(password) < 12 or len(password) > 256 or not any(c.isalpha() for c in password) or not any(c.isdigit() for c in password):
        return jsonify(error="Password must be 12–256 characters and include a letter and a number"), 400
    uid = str(uuid.uuid4())
    try:
        with connect() as db:
            db.execute("INSERT INTO users(id,email,password_hash,alias,created_at) VALUES(?,?,?,?,?)", (uid, email, generate_password_hash(password), alias, now()))
    except sqlite3.IntegrityError:
        return jsonify(error="Unable to create account with those details"), 409
    session.clear()
    session.permanent = True
    session["user_id"] = uid
    session["csrf_token"] = secrets.token_urlsafe(32)
    return jsonify(ok=True, user={"alias": alias, "email": email}, csrf_token=session["csrf_token"]), 201


@app.post("/api/login")
def login():
    limited = rate_limit("login", 8, 300)
    if limited:
        return limited
    data = json_input()
    email = str(data.get("email", "")).strip().lower()[:254]
    password = str(data.get("password", ""))[:256]
    with connect() as db:
        user = db.execute("SELECT * FROM users WHERE email=? AND disabled=0", (email,)).fetchone()
    # Constant-cost dummy verification helps reduce email enumeration timing differences.
    try:
        valid = check_password_hash(user["password_hash"] if user else DUMMY_PASSWORD_HASH, password)
    except (ValueError, TypeError):
        valid = False
    if not user or not valid:
        return jsonify(error="Invalid email or password"), 401
    session.clear()
    session.permanent = True
    session["user_id"] = user["id"]
    session["csrf_token"] = secrets.token_urlsafe(32)
    return jsonify(ok=True, user={"alias": user["alias"], "email": user["email"]}, csrf_token=session["csrf_token"])


@app.post("/api/logout")
@login_required
def logout():
    session.clear()
    return jsonify(ok=True)


@app.get("/api/vault")
@login_required
def vault():
    with connect() as db:
        ideas = db.execute("SELECT i.id,i.title,i.status,i.created_at,i.updated_at,(SELECT e.score FROM evaluations e WHERE e.idea_id=i.id AND e.owner_id=i.owner_id ORDER BY e.created_at DESC LIMIT 1) AS score,(SELECT e.decision FROM evaluations e WHERE e.idea_id=i.id AND e.owner_id=i.owner_id ORDER BY e.created_at DESC LIMIT 1) AS decision,(SELECT e.id FROM evaluations e WHERE e.idea_id=i.id AND e.owner_id=i.owner_id ORDER BY e.created_at DESC LIMIT 1) AS evaluation_id FROM ideas i WHERE i.owner_id=? ORDER BY i.updated_at DESC LIMIT 100", (g.user["id"],)).fetchall()
    return jsonify([dict(row) for row in ideas])


@app.get("/api/history")
@login_required
def history():
    with connect() as db:
        rows = db.execute("SELECT e.id,e.idea_id,e.created_at,e.score,e.decision,i.title FROM evaluations e JOIN ideas i ON i.id=e.idea_id AND i.owner_id=e.owner_id WHERE e.owner_id=? ORDER BY e.created_at DESC LIMIT 100", (g.user["id"],)).fetchall()
    return jsonify([dict(row) for row in rows])


@app.post("/api/ideas")
@login_required
def create_idea():
    limited = rate_limit("evaluation", 10, 3600)
    if limited:
        return limited
    data = json_input()
    idea_text = str(data.get("idea", "")).strip()
    title = str(data.get("title", "")).strip()[:120] or "Untitled concept"
    try:
        report_preview = evaluate(idea_text)
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    idea_id = str(uuid.uuid4())
    created = now()
    initial_status = "graveyard" if report_preview["score"] < 51 else "active"
    with connect() as db:
        db.execute("INSERT INTO ideas(id,owner_id,title,idea,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?)", (idea_id, g.user["id"], title, report_preview["idea"], initial_status, created, created))
        report = save_evaluation(db, idea_id, report_preview["idea"], title=title, status=initial_status)
    return jsonify(idea_id=idea_id, status=initial_status, report=report), 201


@app.get("/api/ideas/<idea_id>")
@login_required
def get_idea(idea_id):
    with connect() as db:
        idea = safe_idea(db, idea_id)
        evaluations = db.execute("SELECT id,created_at,score,decision,report FROM evaluations WHERE idea_id=? AND owner_id=? ORDER BY created_at DESC", (idea_id, g.user["id"])).fetchall()
        reports = []
        for row in evaluations:
            report = json.loads(row["report"])
            job = db.execute("SELECT status,stage,progress,intelligence,id FROM analysis_jobs WHERE evaluation_id=? AND owner_id=? ORDER BY created_at DESC LIMIT 1", (row["id"], g.user["id"])).fetchone()
            if job:
                intelligence = json.loads(job["intelligence"] or "{}")
                report.update({"analysis_job_id": job["id"], "analysis_status": job["status"], "analysis_progress": job["progress"], "agent_findings": [{"agent_id": item["agent_id"], "agent": item["agent"], "status": item["status"], "origin": item["origin"], "finding": ((item.get("output") or {}).get("findings") or [item.get("error") or "No finding yet; analyst has not run."])[0], "recommendations": (item.get("output") or {}).get("recommended_actions", []), "evidence": (item.get("output") or {}).get("evidence", []), "source_refs": (item.get("output") or {}).get("source_refs", []), "assumptions": (item.get("output") or {}).get("assumptions", []), "missing_information": (item.get("output") or {}).get("missing_information", []), "confidence": (item.get("output") or {}).get("confidence", "not assessed"), "error": item.get("error")} for item in intelligence.get("agents", [])], "research_sources": intelligence.get("research", {}).get("sources", []), "research_status": intelligence.get("research", {}).get("message", "Research pending"), "research_provider_status": intelligence.get("research", {}).get("status", "not_started"), "analysis_provider_status": intelligence.get("provider_status", "not_started"), "completed_agents": intelligence.get("completed_agents", 0), "total_agents": intelligence.get("total_agents", 7)})
                final = db.execute("SELECT id,score,report,created_at FROM final_evaluations WHERE job_id=? AND owner_id=?", (job["id"], g.user["id"])).fetchone()
                if final:
                    final_report = json.loads(final["report"])
                    report["final_evaluation"] = final_report
                    report["final_evaluation_id"] = final["id"]
                    report["evidence_based_score"] = final["score"]
                    report["legacy_screening_score"] = report.get("legacy_screening_score", report.get("score"))
                    report["score"] = final["score"]
                    report["score_breakdown"] = final_report["score_breakdown"]
                    report["evidence_confidence"] = final_report["evidence_confidence"]
                    report["evaluation_mode"] = final_report["evaluation_mode"]
                    report["analysis_status"] = "completed"
            reports.append(report)
    return jsonify(id=idea["id"], title=idea["title"], idea=idea["idea"], status=idea["status"], created_at=idea["created_at"], updated_at=idea["updated_at"], evaluations=reports)


@app.get("/api/analysis-jobs/<job_id>")
@login_required
def get_analysis_job(job_id):
    with connect() as db:
        job = db.execute("SELECT * FROM analysis_jobs WHERE id=? AND owner_id=?", (job_id, g.user["id"])).fetchone()
        if job is None:
            abort(404)
        agents = db.execute("SELECT agent_id,status,error,result,started_at,completed_at,duration_ms,attempt FROM agent_runs WHERE job_id=? AND owner_id=? ORDER BY agent_id", (job_id, g.user["id"])).fetchall()
        sources = db.execute("SELECT source_id,title,publisher,publication_date,research_date,retrieved_at,url,finding,excerpt,quality,verified,confidence,contradiction_group FROM research_sources WHERE job_id=? AND owner_id=? ORDER BY source_id", (job_id, g.user["id"])).fetchall()
        events = db.execute("SELECT id,event_type,stage,detail,created_at FROM workflow_events WHERE job_id=? AND owner_id=? ORDER BY id", (job_id, g.user["id"])).fetchall()
        contradictions = db.execute("SELECT claim_a,claim_b,analyst_a,analyst_b,evidence_a,evidence_b,source_credibility,resolution,remaining_uncertainty,created_at FROM job_contradictions WHERE job_id=? AND owner_id=? ORDER BY created_at", (job_id, g.user["id"])).fetchall()
        final = db.execute("SELECT id,score,created_at,report FROM final_evaluations WHERE job_id=? AND owner_id=?", (job_id, g.user["id"])).fetchone()
    keys = ("id", "idea_id", "evaluation_id", "status", "stage", "progress", "created_at", "updated_at", "started_at", "completed_at", "duration_ms", "attempt", "max_attempts", "cancel_requested", "error")
    intel = json.loads(job["intelligence"])
    return jsonify({**{key: job[key] for key in keys}, "intelligence": intel, "agents": [{**{key: agent[key] for key in ("agent_id", "status", "error", "started_at", "completed_at", "duration_ms", "attempt")}, "result": json.loads(agent["result"]) if agent["result"] else None} for agent in agents], "sources": [dict(source) for source in sources], "events": [dict(event) for event in events], "contradictions": [{**dict(row), "evidence_a": json.loads(row["evidence_a"]), "evidence_b": json.loads(row["evidence_b"]), "source_credibility": json.loads(row["source_credibility"])} for row in contradictions], "final_evaluation": {"id": final["id"], "score": final["score"], "created_at": final["created_at"], "report": json.loads(final["report"])} if final else None})


@app.post("/api/analysis-jobs/<job_id>/start")
@login_required
def start_analysis_job(job_id):
    with connect() as db:
        job = db.execute("SELECT id,status FROM analysis_jobs WHERE id=? AND owner_id=?", (job_id, g.user["id"])).fetchone()
        if not job:
            abort(404)
        if job["status"] not in {"queued", "retry_wait"}:
            return jsonify(status=job["status"], started=False), 409
    if os.environ.get("DEMONS_EYE_WORKER_ENABLED", "0").lower() not in {"1", "true", "yes"}:
        return jsonify(error="Worker is disabled. Start it with `python analysis_worker.py` or set DEMONS_EYE_WORKER_ENABLED=1 and restart the local app."), 503
    ensure_background_worker()
    return jsonify(status="queued", started=True), 202


@app.post("/api/ideas/<idea_id>/analysis-jobs")
@login_required
def enqueue_analysis_job(idea_id):
    data = json_input()
    evaluation_id = str(data.get("evaluation_id", ""))[:80]
    idempotency_key = str(data.get("idempotency_key", ""))[:100] or str(uuid.uuid4())
    with connect() as db:
        idea = safe_idea(db, idea_id)
        evaluation = db.execute("SELECT id FROM evaluations WHERE id=? AND idea_id=? AND owner_id=?", (evaluation_id, idea_id, g.user["id"])).fetchone()
        if not evaluation:
            return jsonify(error="Owned evaluation required"), 404
        existing_for_evaluation = db.execute("SELECT id,status FROM analysis_jobs WHERE owner_id=? AND evaluation_id=? AND status IN ('queued','running','retry_wait','completed') ORDER BY created_at DESC LIMIT 1", (g.user["id"], evaluation_id)).fetchone()
        if existing_for_evaluation:
            return jsonify(job_id=existing_for_evaluation["id"], status=existing_for_evaluation["status"], duplicate=True), 200
        daily_limit = max(1, min(200, int(os.environ.get("DEMONS_EYE_DAILY_JOB_LIMIT", "20"))))
        cutoff = (datetime.now(timezone.utc) - __import__("datetime").timedelta(days=1)).isoformat()
        used_today = db.execute("SELECT COUNT(*) FROM analysis_jobs WHERE owner_id=? AND created_at>=?", (g.user["id"], cutoff)).fetchone()[0]
        if used_today >= daily_limit:
            return jsonify(error="Daily analysis job limit reached"), 429
        existing = db.execute("SELECT id,status FROM analysis_jobs WHERE owner_id=? AND idempotency_key=?", (g.user["id"], idempotency_key)).fetchone()
        if existing:
            return jsonify(job_id=existing["id"], status=existing["status"], duplicate=True), 200
        job_id = str(uuid.uuid4())
        created = now()
        max_attempts = max(1, min(5, int(os.environ.get("DEMONS_EYE_JOB_MAX_ATTEMPTS", "3"))))
        db.execute("INSERT INTO analysis_jobs(id,owner_id,idea_id,evaluation_id,status,stage,progress,intelligence,created_at,updated_at,attempt,max_attempts,idempotency_key) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (job_id, g.user["id"], idea_id, evaluation_id, "queued", "queued", 0, "{}", created, created, 0, max_attempts, f"{evaluation_id}:{idempotency_key}"))
        from venture_intelligence import AGENT_SPECS
        for spec in AGENT_SPECS:
            db.execute("INSERT INTO agent_runs(id,owner_id,job_id,agent_id,status,result,error,created_at,attempt) VALUES(?,?,?,?,?,?,?,?,?)", (str(uuid.uuid4()), g.user["id"], job_id, spec["id"], "queued", None, None, created, 0))
        db.execute("INSERT INTO workflow_events(owner_id,job_id,event_type,stage,detail,created_at) VALUES(?,?,?,?,?,?)", (g.user["id"], job_id, "queued", "queued", "Job accepted and awaiting worker execution.", created))
    if os.environ.get("DEMONS_EYE_WORKER_ENABLED", "0").lower() in {"1", "true", "yes"}:
        ensure_background_worker()
    return jsonify(job_id=job_id, status="queued", duplicate=False, idea_title=idea["title"]), 202


@app.post("/api/analysis-jobs/<job_id>/cancel")
@login_required
def cancel_analysis_job(job_id):
    with connect() as db:
        job = db.execute("SELECT status FROM analysis_jobs WHERE id=? AND owner_id=?", (job_id, g.user["id"])).fetchone()
        if not job:
            abort(404)
        if job["status"] in {"queued", "retry_wait"}:
            db.execute("UPDATE analysis_jobs SET status='cancelled',stage='cancelled',cancel_requested=1,completed_at=?,updated_at=? WHERE id=? AND owner_id=?", (now(), now(), job_id, g.user["id"]))
            db.execute("INSERT INTO workflow_events(owner_id,job_id,event_type,stage,detail,created_at) VALUES(?,?,?,?,?,?)", (g.user["id"], job_id, "cancelled", "cancelled", "Cancelled before execution.", now()))
        elif job["status"] == "running":
            db.execute("UPDATE analysis_jobs SET cancel_requested=1,updated_at=? WHERE id=? AND owner_id=?", (now(), job_id, g.user["id"]))
            db.execute("INSERT INTO workflow_events(owner_id,job_id,event_type,stage,detail,created_at) VALUES(?,?,?,?,?,?)", (g.user["id"], job_id, "cancellation_requested", "running", "Cancellation requested; current provider request may finish first.", now()))
        else:
            return jsonify(status=job["status"], already_terminal=True)
        status = db.execute("SELECT status FROM analysis_jobs WHERE id=?", (job_id,)).fetchone()[0]
    return jsonify(status=status, cancellation_requested=True)


@app.post("/api/analysis-jobs/<job_id>/retry")
@login_required
def retry_analysis_job(job_id):
    with connect() as db:
        job = db.execute("SELECT status,attempt,max_attempts FROM analysis_jobs WHERE id=? AND owner_id=?", (job_id, g.user["id"])).fetchone()
        if not job:
            abort(404)
        if job["status"] not in {"failed", "cancelled"}:
            return jsonify(error="Only failed or cancelled jobs may be retried"), 409
        db.execute("UPDATE analysis_jobs SET status='queued',stage='queued',progress=0,cancel_requested=0,error=NULL,completed_at=NULL,lease_owner=NULL,lease_until=NULL,updated_at=?,attempt=0 WHERE id=? AND owner_id=?", (now(), job_id, g.user["id"]))
        db.execute("INSERT INTO workflow_events(owner_id,job_id,event_type,stage,detail,created_at) VALUES(?,?,?,?,?,?)", (g.user["id"], job_id, "retry_requested", "queued", "Owner requested a safe retry.", now()))
    if os.environ.get("DEMONS_EYE_WORKER_ENABLED", "0").lower() in {"1", "true", "yes"}:
        ensure_background_worker()
    return jsonify(job_id=job_id, status="queued")


_WORKER_THREAD = None
_WORKER_STOP = None
_WORKER_LOCK = threading.Lock()


def ensure_background_worker():
    global _WORKER_THREAD, _WORKER_STOP
    with _WORKER_LOCK:
        if _WORKER_THREAD and _WORKER_THREAD.is_alive():
            return
        from analysis_worker import worker_loop
        _WORKER_STOP = threading.Event()
        _WORKER_THREAD = threading.Thread(target=worker_loop, kwargs={"stop_event": _WORKER_STOP}, name="demons-eye-analysis-worker", daemon=True)
        _WORKER_THREAD.start()


@app.get("/api/usage")
@login_required
def ai_usage():
    with connect() as db:
        rows = db.execute("SELECT provider,model,status,COUNT(*) AS requests,COALESCE(SUM(latency_ms),0) AS latency_ms,COALESCE(SUM(estimated_cost_usd),0) AS estimated_cost_usd FROM ai_usage_records WHERE owner_id=? GROUP BY provider,model,status ORDER BY provider,model,status", (g.user["id"],)).fetchall()
    return jsonify({"usage": [dict(row) for row in rows], "cost_note": "Cost is unknown unless a provider adapter supplies an estimate. No API credentials or raw prompts are returned."})


@app.get("/api/provider-readiness")
@login_required
def provider_readiness():
    ai_enabled = os.environ.get("DEMONS_EYE_AI_ENABLED", "0").lower() in {"1", "true", "yes"}
    ai_key = bool(os.environ.get("OPENAI_API_KEY"))
    brave_key = bool(os.environ.get("DEMONS_EYE_BRAVE_SEARCH_API_KEY"))
    def bounded(name, default, low, high):
        try:
            return min(high, max(low, int(os.environ.get(name, default))))
        except ValueError:
            return int(default)
    return jsonify({"ai": {"enabled": ai_enabled, "credentials_present": ai_key, "ready": ai_enabled and ai_key, "provider": "OpenAI-compatible" if ai_enabled and ai_key else None, "model": os.environ.get("DEMONS_EYE_MODEL", "gpt-4o-mini") if ai_enabled and ai_key else None}, "research": {"credentials_present": brave_key, "ready": brave_key, "provider": "Brave Search" if brave_key else None, "page_verification_opt_in": os.environ.get("DEMONS_EYE_VERIFY_RESEARCH_PAGES", "0").lower() in {"1", "true", "yes"}}, "limits": {"max_agents": bounded("DEMONS_EYE_MAX_AGENTS", "7", 1, 7), "max_research_queries": bounded("DEMONS_EYE_MAX_RESEARCH_QUERIES", "4", 1, 4), "max_tokens_per_agent": bounded("DEMONS_EYE_MAX_TOKENS_PER_AGENT", "900", 200, 2000), "max_retries": bounded("DEMONS_EYE_JOB_MAX_ATTEMPTS", "3", 1, 5), "daily_jobs": bounded("DEMONS_EYE_DAILY_JOB_LIMIT", "20", 1, 200)}, "live_connectivity_test": "not_run; endpoint reports configuration only", "pricing": "not_configured; no cost estimate claimed"})


@app.get("/api/ideas/<idea_id>/investor-package")
@login_required
def investor_package_export(idea_id):
    with connect() as db:
        safe_idea(db, idea_id)
        row = db.execute("SELECT p.id,p.created_at,p.package,e.score,e.report FROM startup_packages p JOIN evaluations e ON e.id=p.evaluation_id AND e.owner_id=p.owner_id WHERE p.idea_id=? AND p.owner_id=? ORDER BY p.created_at DESC LIMIT 1", (idea_id, g.user["id"])).fetchone()
        if not row:
            return jsonify(error="No qualifying private investor package exists"), 404
    package = json.loads(row["package"])
    report = json.loads(row["report"])
    return jsonify({"exported_at": now(), "created_at": row["created_at"], "evaluation_mode": report.get("evaluation_mode", "heuristic_screening"), "original_score": row["score"], "evidence_confidence": report.get("evidence_confidence", "low"), "limitations": package.get("limitations", []), "package": package})


@app.get("/api/ideas/<idea_id>/final-evaluations")
@login_required
def list_final_evaluations(idea_id):
    with connect() as db:
        safe_idea(db, idea_id)
        rows = db.execute("SELECT f.id,f.job_id,f.created_at,f.score,f.report FROM final_evaluations f WHERE f.idea_id=? AND f.owner_id=? ORDER BY f.created_at DESC", (idea_id, g.user["id"])).fetchall()
    return jsonify([{"id": row["id"], "job_id": row["job_id"], "created_at": row["created_at"], "score": row["score"], "report": json.loads(row["report"])} for row in rows])


@app.post("/api/ideas/<idea_id>/evaluate")
@login_required
def reevaluate_idea(idea_id):
    limited = rate_limit("evaluation", 10, 3600)
    if limited:
        return limited
    with connect() as db:
        idea = safe_idea(db, idea_id)
        report = save_evaluation(db, idea_id, idea["idea"], title=idea["title"], status="graveyard" if idea["status"] == "graveyard" else "active")
        new_status = "graveyard" if report["score"] < 51 else "active"
        db.execute("UPDATE ideas SET updated_at=? WHERE id=? AND owner_id=?", (now(), idea_id, g.user["id"]))
        db.execute("UPDATE ideas SET status=? WHERE id=? AND owner_id=?", (new_status, idea_id, g.user["id"]))
        report["status"] = new_status
    return jsonify(report)


@app.post("/api/ideas/<idea_id>/graveyard")
@login_required
def graveyard_idea(idea_id):
    with connect() as db:
        safe_idea(db, idea_id)
        db.execute("UPDATE ideas SET status='graveyard',updated_at=? WHERE id=? AND owner_id=?", (now(), idea_id, g.user["id"]))
    return jsonify(ok=True, status="graveyard")


@app.post("/api/ideas/<idea_id>/publish")
@login_required
def publish_idea(idea_id):
    with connect() as db:
        idea = safe_idea(db, idea_id)
        data = json_input()
        if data.get("confirm_publication") is not True:
            return jsonify(error="Explicit publication confirmation is required"), 400
        if data.get("public_warning_acknowledged") is not True:
            return jsonify(error="Acknowledge that publication makes selected content visible to other users"), 400
        title = str(data.get("title", "")).strip()[:120]
        description = str(data.get("description", "")).strip()[:2000]
        problem = str(data.get("problem", "")).strip()[:1500]
        solution = str(data.get("solution", "")).strip()[:1500]
        industry = str(data.get("industry", "Other")).strip()[:80]
        audience = str(data.get("target_audience", "")).strip()[:500]
        if not all([title, description, problem, solution]):
            return jsonify(error="Title, public summary, problem, and solution are required"), 400
        projection = {"title": title, "description": description, "problem": problem, "solution": solution, "industry": industry, "target_audience": audience}
        special_id = str(uuid.uuid4())
        latest = db.execute("SELECT score FROM evaluations WHERE idea_id=? AND owner_id=? ORDER BY created_at DESC LIMIT 1", (idea_id, g.user["id"])).fetchone()
        if latest is None:
            return jsonify(error="Evaluate this idea before publishing it"), 400
        db.execute("INSERT INTO special_vault(id,idea_id,creator_alias,content,public_score,include_score,created_at) VALUES(?,?,?,?,?,?,?) ON CONFLICT(idea_id) DO UPDATE SET creator_alias=excluded.creator_alias,content=excluded.content,public_score=excluded.public_score,include_score=excluded.include_score,created_at=excluded.created_at", (special_id, idea_id, g.user["alias"] if data.get("show_creator") is True else None, json.dumps(projection), latest["score"], int(data.get("include_score") is True), now()))
        special = db.execute("SELECT id FROM special_vault WHERE idea_id=?", (idea_id,)).fetchone()
        db.execute("UPDATE ideas SET status='published',updated_at=? WHERE id=? AND owner_id=?", (now(), idea["id"], g.user["id"]))
        db.execute("UPDATE evaluations SET report=json_set(report,'$.status','published') WHERE idea_id=? AND owner_id=?", (idea_id, g.user["id"]))
        db.execute("INSERT INTO audit_log(actor_id,action,resource_id,created_at) VALUES(?,?,?,?)", (g.user["id"], "publish_special_vault_idea", idea_id, now()))
    return jsonify(ok=True, special_id=special["id"], message="Only the explicitly selected public projection is shared."), 201


@app.post("/api/ideas/<idea_id>/unpublish")
@login_required
def unpublish_idea(idea_id):
    with connect() as db:
        idea = safe_idea(db, idea_id)
        db.execute("DELETE FROM special_vault WHERE idea_id=?", (idea_id,))
        db.execute("UPDATE ideas SET status='active',updated_at=? WHERE id=? AND owner_id=?", (now(), idea["id"], g.user["id"]))
        db.execute("UPDATE evaluations SET report=json_set(report,'$.status','active') WHERE idea_id=? AND owner_id=?", (idea_id, g.user["id"]))
        db.execute("INSERT INTO audit_log(actor_id,action,resource_id,created_at) VALUES(?,?,?,?)", (g.user["id"], "unpublish_special_vault_idea", idea_id, now()))
    return jsonify(ok=True)


@app.delete("/api/ideas/<idea_id>")
@login_required
def delete_idea(idea_id):
    with connect() as db:
        idea = safe_idea(db, idea_id)
        db.execute("INSERT INTO audit_log(actor_id,action,resource_id,created_at) VALUES(?,?,?,?)", (g.user["id"], "delete_idea", idea_id, now()))
        db.execute("DELETE FROM ideas WHERE id=? AND owner_id=?", (idea_id, g.user["id"]))
    return jsonify(ok=True)


@app.get("/api/graveyard")
@login_required
def graveyard():
    with connect() as db:
        rows = db.execute("SELECT i.id,i.title,i.status,i.created_at,i.updated_at,e.id AS evaluation_id,e.score,e.decision,e.report FROM ideas i LEFT JOIN evaluations e ON e.id=(SELECT ee.id FROM evaluations ee WHERE ee.idea_id=i.id AND ee.owner_id=i.owner_id ORDER BY ee.created_at DESC LIMIT 1) WHERE i.owner_id=? AND i.status='graveyard' ORDER BY i.updated_at DESC", (g.user["id"],)).fetchall()
    return jsonify([{**{k: row[k] for k in ("id", "title", "status", "created_at", "updated_at", "evaluation_id", "score", "decision")}, "failure_analysis": {"why_it_failed": "Evaluation below the investment-readiness threshold; this is a screening flag, not proof the concept cannot work.", "assumptions_to_validate": ["Validate that the target-customer problem exists and has measurable frequency/severity.", "Test a paying customer, price, and sustainable acquisition channel.", "Confirm technical feasibility, substitutes, and applicable regulatory constraints."], "revisit_when": "Reconsider after obtaining new customer evidence, market shifts, or a material technical change.", "historical_report": json.loads(row["report"]) if row["report"] else None}} for row in rows])


@app.post("/api/ideas/<idea_id>/reconsider")
@login_required
def reconsider_idea(idea_id):
    limited = rate_limit("evaluation", 10, 3600)
    if limited:
        return limited
    with connect() as db:
        idea = safe_idea(db, idea_id)
        report = save_evaluation(db, idea_id, idea["idea"], title=idea["title"], extra={"reconsideration_notice": "Re-scored with the current local heuristic. No live market research or time-series evidence is configured."})
        new_status = "graveyard" if report["score"] < 51 else "active"
        report["status"] = new_status
        db.execute("UPDATE ideas SET status=?,updated_at=? WHERE id=? AND owner_id=?", (new_status, now(), idea_id, g.user["id"]))
    return jsonify(report)


@app.get("/api/community")
@login_required
def community():
    query = str(request.args.get("q", "")).strip()[:100]
    industry = str(request.args.get("industry", "")).strip()[:80]
    sort = request.args.get("sort", "recent")
    order = "sv.public_score DESC, sv.created_at DESC" if sort == "score" else "sv.created_at DESC"
    params = [g.user["id"]]
    match_query, match_industry = bool(query), bool(industry)
    sql = COMMUNITY_SQL[(match_query, match_industry, sort == "score")]
    if match_query:
        params.extend([f"%{query}%"] * 3)
    if match_industry:
        params.append(industry)
    with connect() as db:
        rows = db.execute(sql, params).fetchall()
    result = []
    for row in rows:
        public = json.loads(row["content"])
        public.update({"id": row["id"], "creator_alias": row["creator_alias"], "created_at": row["created_at"], "bookmarked": bool(row["bookmarked"])})
        if row["include_score"]:
            public["score"] = row["public_score"]
        result.append(public)
    return jsonify(result)


@app.post("/api/community/<special_id>/bookmark")
@login_required
def bookmark(special_id):
    with connect() as db:
        if not db.execute("SELECT 1 FROM special_vault WHERE id=?", (special_id,)).fetchone():
            abort(404)
        db.execute("INSERT OR IGNORE INTO bookmarks(user_id,special_id,created_at) VALUES(?,?,?)", (g.user["id"], special_id, now()))
    return jsonify(ok=True)


@app.delete("/api/community/<special_id>/bookmark")
@login_required
def unbookmark(special_id):
    with connect() as db:
        db.execute("DELETE FROM bookmarks WHERE user_id=? AND special_id=?", (g.user["id"], special_id))
    return jsonify(ok=True)


@app.get("/api/export")
@login_required
def export_data():
    with connect() as db:
        rows = db.execute("SELECT i.id,i.title,i.idea,i.status,i.created_at,i.updated_at,e.id AS eval_id,e.created_at AS eval_date,e.report FROM ideas i LEFT JOIN evaluations e ON e.idea_id=i.id AND e.owner_id=i.owner_id WHERE i.owner_id=? ORDER BY i.created_at,e.created_at", (g.user["id"],)).fetchall()
    payload = {"exported_at": now(), "owner": g.user["alias"], "ideas": [{"id": r["id"], "title": r["title"], "idea": r["idea"], "status": r["status"], "created_at": r["created_at"], "evaluation_id": r["eval_id"], "evaluation_date": r["eval_date"], "report": json.loads(r["report"]) if r["report"] else None} for r in rows]}
    response = jsonify(payload)
    response.headers["Content-Disposition"] = "attachment; filename=demons-eye-private-export.json"
    return response


@app.delete("/api/account")
@login_required
def delete_account():
    if json_input().get("confirm_delete") is not True:
        return jsonify(error="Explicit account deletion confirmation required"), 400
    uid = g.user["id"]
    with connect() as db:
        db.execute("INSERT INTO audit_log(actor_id,action,resource_id,created_at) VALUES(?,?,?,?)", (uid, "delete_account", None, now()))
        db.execute("DELETE FROM users WHERE id=?", (uid,))
    session.clear()
    return jsonify(ok=True, message="Account and related ideas, reports, publications, and bookmarks deleted. Backups and external provider retention are not configured.")


@app.get("/api/admin/health")
@login_required
def admin_health():
    if not g.user["is_admin"]:
        return jsonify(error="Forbidden"), 403
    with connect() as db:
        counts = {table: db.execute(sql).fetchone()[0] for table, sql in ADMIN_COUNT_SQL.items()}
    return jsonify(status="local-demo", counts=counts)


@app.errorhandler(413)
def too_large(_error):
    return jsonify(error="Request exceeds the configured 64 KB limit"), 413


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5051, debug=False)