"""SQLite-backed, single-process worker for durable owner-scoped analysis jobs.

Run with ``python analysis_worker.py``. SQLite is the queue; claims are serialized
with BEGIN IMMEDIATE and leases make interrupted work recoverable after restart.
Only one worker process should be used per local application database.
"""
from __future__ import annotations

import json
import os
import socket
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

from demon_engine import evaluate
from venture_intelligence import analyze, deterministic_score_breakdown
from rubric_engine import aggregate_evidence_score
from contradiction_engine import detect_contradictions


def utcnow():
    return datetime.now(timezone.utc)


def stamp(value=None):
    return (value or utcnow()).isoformat()


def database_path():
    from demon_app import DATABASE
    return DATABASE


def db_connect(path=None):
    conn = sqlite3.connect(path or database_path(), timeout=20, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=20000")
    return conn


def event(conn, owner_id, job_id, event_type, stage, detail):
    conn.execute("INSERT INTO workflow_events(owner_id,job_id,event_type,stage,detail,created_at) VALUES(?,?,?,?,?,?)", (owner_id, job_id, event_type, stage, detail[:1000], stamp()))


def recover_stale_jobs(conn=None, path=None, now_time=None):
    own = conn is None
    conn = conn or db_connect(path)
    now_text = stamp(now_time)
    began = False
    try:
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
            began = True
        stale = conn.execute("SELECT id,owner_id,attempt,max_attempts FROM analysis_jobs WHERE status='running' AND (lease_until IS NULL OR lease_until < ?)", (now_text,)).fetchall()
        for job in stale:
            if job["attempt"] < job["max_attempts"]:
                conn.execute("UPDATE analysis_jobs SET status='queued',stage='recovered',lease_owner=NULL,lease_until=NULL,updated_at=?,error=NULL WHERE id=? AND status='running'", (now_text, job["id"]))
                event(conn, job["owner_id"], job["id"], "recovered", "queued", "Expired worker lease; job safely requeued.")
            else:
                conn.execute("UPDATE analysis_jobs SET status='failed',stage='failed',lease_owner=NULL,lease_until=NULL,completed_at=?,updated_at=?,error=? WHERE id=? AND status='running'", (now_text, now_text, "Worker lease expired after maximum attempts.", job["id"]))
                event(conn, job["owner_id"], job["id"], "failed", "failed", "Maximum attempts exhausted after stale lease recovery.")
        if began:
            conn.commit()
        return len(stale)
    except Exception:
        if began:
            conn.rollback()
        raise
    finally:
        if own:
            conn.close()


def claim_job(conn=None, *, worker_id=None, lease_seconds=180, path=None, now_time=None):
    own = conn is None
    conn = conn or db_connect(path)
    worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
    moment = now_time or utcnow()
    current = stamp(moment)
    lease_until = stamp(moment + timedelta(seconds=max(30, min(600, lease_seconds))))
    try:
        conn.execute("BEGIN IMMEDIATE")
        recover_stale_jobs(conn, now_time=moment)
        job = conn.execute("SELECT * FROM analysis_jobs WHERE status='queued' AND cancel_requested=0 AND attempt < max_attempts ORDER BY created_at,id LIMIT 1").fetchone()
        if not job:
            conn.commit()
            return None
        updated = conn.execute("UPDATE analysis_jobs SET status='running',stage='analysis',lease_owner=?,lease_until=?,attempt=attempt+1,started_at=COALESCE(started_at,?),updated_at=? WHERE id=? AND status='queued' AND cancel_requested=0", (worker_id, lease_until, current, current, job["id"]))
        if updated.rowcount != 1:
            conn.rollback()
            return None
        event(conn, job["owner_id"], job["id"], "started", "analysis", f"Worker claimed job attempt {job['attempt'] + 1}.")
        claimed = conn.execute("SELECT * FROM analysis_jobs WHERE id=?", (job["id"],)).fetchone()
        conn.commit()
        return dict(claimed)
    except Exception:
        conn.rollback()
        raise
    finally:
        if own:
            conn.close()


def process_job(job, *, path=None, worker_id=None, analyzer=analyze):
    worker_id = worker_id or job.get("lease_owner")
    conn = db_connect(path)
    started = time.monotonic()
    try:
        source = conn.execute("SELECT i.idea,i.title,e.report FROM ideas i JOIN evaluations e ON e.idea_id=i.id AND e.owner_id=i.owner_id WHERE i.id=? AND i.owner_id=? AND e.id=?", (job["idea_id"], job["owner_id"], job["evaluation_id"])).fetchone()
        if not source:
            raise RuntimeError("Owned idea/evaluation relationship no longer exists.")
        partial = {"agents": [], "usage": []}

        def persist_agent_start(spec):
            conn.execute("BEGIN IMMEDIATE")
            current_state = conn.execute("SELECT status,lease_owner FROM analysis_jobs WHERE id=? AND owner_id=?", (job["id"], job["owner_id"])).fetchone()
            if not current_state or current_state["status"] != "running" or current_state["lease_owner"] != worker_id:
                conn.rollback()
                raise RuntimeError("Job lease lost; refusing to start stale analyst execution.")
            started_at = stamp()
            conn.execute("UPDATE agent_runs SET status='running',started_at=?,attempt=? WHERE job_id=? AND owner_id=? AND agent_id=? AND status IN ('queued','failed')", (started_at, job["attempt"], job["id"], job["owner_id"], spec["id"]))
            conn.execute("UPDATE analysis_jobs SET lease_until=?,updated_at=? WHERE id=? AND owner_id=?", (stamp(utcnow() + timedelta(seconds=180)), started_at, job["id"], job["owner_id"]))
            event(conn, job["owner_id"], job["id"], "agent_started", "analysis", f"{spec['id']} started.")
            conn.commit()

        def persist_agent(agent_result, usage):
            conn.execute("BEGIN IMMEDIATE")
            current_state = conn.execute("SELECT status,cancel_requested,lease_owner FROM analysis_jobs WHERE id=? AND owner_id=?", (job["id"], job["owner_id"])).fetchone()
            if not current_state or current_state["status"] != "running" or current_state["lease_owner"] != worker_id:
                conn.rollback()
                raise RuntimeError("Job lease lost; refusing to persist stale worker output.")
            result = agent_result.get("output")
            completed = stamp()
            duration = int(usage.get("latency_ms", 0))
            conn.execute("UPDATE agent_runs SET status=?,result=?,error=?,completed_at=?,duration_ms=?,attempt=? WHERE job_id=? AND owner_id=? AND agent_id=?", (agent_result["status"], json.dumps(result, ensure_ascii=False) if result is not None else None, agent_result.get("error"), completed, duration, job["attempt"], job["id"], job["owner_id"], agent_result["agent_id"]))
            conn.execute("UPDATE analysis_jobs SET lease_until=?,updated_at=? WHERE id=? AND owner_id=?", (stamp(utcnow() + timedelta(seconds=180)), completed, job["id"], job["owner_id"]))
            conn.execute("INSERT INTO ai_usage_records(id,owner_id,job_id,agent_id,provider,model,status,latency_ms,estimated_cost_usd,created_at,input_tokens,output_tokens,research_calls) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (str(uuid.uuid4()), job["owner_id"], job["id"], usage["agent_id"], usage["origin"], usage.get("model"), usage["status"], duration, usage.get("estimated_cost_usd"), completed, usage.get("input_tokens"), usage.get("output_tokens"), 0))
            partial["agents"].append(agent_result)
            partial["usage"].append(usage)
            completed_count = conn.execute("SELECT COUNT(*) FROM agent_runs WHERE job_id=? AND owner_id=? AND status IN ('completed','failed')", (job["id"], job["owner_id"])).fetchone()[0]
            progress = int(100 * completed_count / 7)
            conn.execute("UPDATE analysis_jobs SET progress=?,stage='analysis',updated_at=?,intelligence=? WHERE id=? AND owner_id=?", (progress, completed, json.dumps({"agents": partial["agents"], "usage": partial["usage"], "status": "running", "completed_agents": sum(1 for x in partial["agents"] if x["status"] == "completed"), "total_agents": 7}, ensure_ascii=False), job["id"], job["owner_id"]))
            event(conn, job["owner_id"], job["id"], "agent_finished", "analysis", f"{agent_result['agent_id']} {agent_result['status']}; {completed_count}/7 terminal.")
            conn.commit()

        try:
            intelligence = analyzer(source["idea"], on_agent=persist_agent, on_agent_start=persist_agent_start)
        except TypeError as exc:
            # Test doubles or custom analyzers without a callback are supported;
            # this catch is narrow to signature mismatch only.
            if "on_agent" not in str(exc) and "on_agent_start" not in str(exc):
                raise
            try:
                intelligence = analyzer(source["idea"], on_agent=persist_agent)
            except TypeError as nested:
                if "on_agent" not in str(nested):
                    raise
                intelligence = analyzer(source["idea"])
                for item, usage in zip(intelligence.get("agents", []), intelligence.get("usage", [])):
                    persist_agent(item, usage)
        serialized = json.dumps(intelligence, ensure_ascii=False)
        duration_ms = int((time.monotonic()-started)*1000)
        conn.execute("BEGIN IMMEDIATE")
        current = conn.execute("SELECT status,cancel_requested,lease_owner FROM analysis_jobs WHERE id=?", (job["id"],)).fetchone()
        if not current or current["lease_owner"] != worker_id or current["status"] != "running":
            conn.rollback()
            return False
        event(conn, job["owner_id"], job["id"], "stage_started", "analysis", "Analyst execution started.")
        if current["cancel_requested"]:
            conn.execute("UPDATE analysis_jobs SET status='cancelled',stage='cancelled',completed_at=?,duration_ms=?,updated_at=?,lease_owner=NULL,lease_until=NULL WHERE id=?", (stamp(), duration_ms, stamp(), job["id"]))
            event(conn, job["owner_id"], job["id"], "cancelled", "cancelled", "Cancellation acknowledged after current analyst operation.")
            conn.commit()
            return True
        for item in intelligence.get("research", {}).get("sources", []):
            conn.execute("INSERT OR IGNORE INTO research_sources(id,owner_id,job_id,source_id,title,publisher,publication_date,research_date,url,finding,quality,verified,retrieved_at,confidence,contradiction_group,excerpt) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (str(uuid.uuid4()), job["owner_id"], job["id"], item["id"], item["title"], item["publisher"], item["publication_date"], item["research_date"], item["url"], item["finding"], item["quality"], int(item.get("verified", False)), item.get("retrieved_at"), item.get("confidence", "low"), item.get("contradiction_group"), item.get("excerpt", "")))
        explicit_mode = intelligence.get("evaluation_mode")
        intelligence["evaluation_mode"] = explicit_mode or ("live_ai_plus_verified_research" if intelligence.get("provider_status") == "configured" and intelligence.get("verified_source_count") else "live_ai_analysis" if intelligence.get("provider_status") == "configured" else "mocked_testing" if os.environ.get("DEMONS_EYE_TEST_MODE") == "mock" else "heuristic_screening")
        serialized = json.dumps(intelligence, ensure_ascii=False)
        agent_rows = conn.execute("SELECT agent_id,status,result,error FROM agent_runs WHERE job_id=? AND owner_id=? ORDER BY agent_id", (job["id"], job["owner_id"])).fetchall()
        if len(agent_rows) != 7 or any(row["status"] != "completed" or not row["result"] for row in agent_rows):
            attempts_available = job["attempt"] < job["max_attempts"]
            retrying = intelligence["status"] != "completed" and attempts_available
            terminal = "queued" if retrying else "failed"
            conn.execute("UPDATE analysis_jobs SET status=?,stage=?,completed_at=?,duration_ms=?,updated_at=?,lease_owner=NULL,lease_until=NULL,error=? WHERE id=?", (terminal, "retry_wait" if retrying else "failed", None if retrying else stamp(), duration_ms, stamp(), "Retrying failed or missing analyst runs." if retrying else "No final evaluation: all seven analysts did not complete successfully.", job["id"]))
            if retrying:
                conn.execute("UPDATE agent_runs SET status='queued',result=NULL,error='Retry scheduled',started_at=NULL,completed_at=NULL WHERE job_id=? AND owner_id=? AND status='failed'", (job["id"], job["owner_id"]))
            event(conn, job["owner_id"], job["id"], "retry_scheduled" if retrying else "failed", terminal, "Finalisation refused because one or more analysts did not complete.")
            conn.commit()
            return retrying
        persisted_agents = [{"agent_id": row["agent_id"], "status": row["status"], "output": json.loads(row["result"]), "error": row["error"]} for row in agent_rows]
        source_rows = conn.execute("SELECT source_id AS id,title,publisher,publication_date,research_date,retrieved_at,url,finding,excerpt,quality,verified,confidence FROM research_sources WHERE job_id=? AND owner_id=? ORDER BY source_id", (job["id"], job["owner_id"])).fetchall()
        persisted_sources = [dict(row) for row in source_rows]
        contradictions = detect_contradictions(persisted_agents, persisted_sources)
        score_result = aggregate_evidence_score(persisted_agents, persisted_sources, contradictions)
        research_failed = intelligence.get("research", {}).get("status") == "failed"
        evaluation_mode = intelligence.get("evaluation_mode", "heuristic_screening")
        final_report = {"id": str(uuid.uuid4()), "idea_id": job["idea_id"], "original_evaluation_id": job["evaluation_id"], "analysis_job_id": job["id"], "created_at": stamp(), "completion_timestamp": stamp(), "scoring_methodology_version": score_result["methodology_version"], "evaluation_mode": evaluation_mode, "score_type": "evidence_based_demon_score", "score": score_result["score"], "evidence_based_score": score_result["score"], "legacy_screening_score": evaluate(source["idea"])["score"], "evidence_confidence": score_result["evidence_confidence"], "score_breakdown": score_result["categories"], "insufficient_categories": score_result["insufficient_categories"], "analysts": persisted_agents, "research": {"status": intelligence.get("research", {}).get("status", "unknown"), "failed": research_failed, "sources": persisted_sources, "source_counts": {"verified_pages": sum(bool(x["verified"]) for x in persisted_sources), "unverified_snippets": sum(not bool(x["verified"]) for x in persisted_sources)}}, "contradictions": contradictions, "status": score_result["status"], "disclaimer": score_result["disclaimer"]}
        attempts_available = job["attempt"] < job["max_attempts"]
        partial_failure = intelligence["status"] != "completed"
        final_status = "queued" if partial_failure and attempts_available else "failed" if partial_failure else "completed"
        terminal_at = None if final_status == "queued" else stamp()
        for item in contradictions:
            conn.execute("INSERT OR IGNORE INTO job_contradictions(id,owner_id,job_id,claim_a,claim_b,analyst_a,analyst_b,evidence_a,evidence_b,source_credibility,resolution,remaining_uncertainty,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", (str(uuid.uuid4()), job["owner_id"], job["id"], item["claim_a"], item["claim_b"], item["analyst_a"], item["analyst_b"], json.dumps(item["evidence_a"]), json.dumps(item["evidence_b"]), json.dumps(item["source_credibility"]), item["resolution"], item["remaining_uncertainty"], stamp()))
        # Enhancement uses only the completed evidence score. The preliminary
        # keyword score is retained as a labeled reference and never triggers it.
        if final_status == "completed" and final_report["evidence_based_score"] > 90:
            from venture_generation import enhance_concept, investor_package
            original_idea = source["idea"]
            findings = [{"weaknesses": agent["output"].get("risks", []), "assumptions": agent["output"].get("assumptions", []), "recommendations": agent["output"].get("recommended_actions", [])} for agent in persisted_agents]
            enhancement = enhance_concept(original_idea, final_report["evidence_based_score"], findings, persisted_sources)
            package = investor_package(original_idea, enhancement, final_report, persisted_sources)
            package_id = str(uuid.uuid4())
            conn.execute("INSERT OR IGNORE INTO enhanced_ideas(id,owner_id,idea_id,original_evaluation_id,concept,rationale,enhanced_evaluation,created_at) VALUES(?,?,?,?,?,?,?,?)", (str(uuid.uuid4()), job["owner_id"], job["idea_id"], job["evaluation_id"], json.dumps(enhancement["concept"], ensure_ascii=False), json.dumps(enhancement["rationale"], ensure_ascii=False), json.dumps({"score": enhancement["enhanced_score"], "confidence": enhancement["enhanced_evidence_confidence"], "status": enhancement["status"]}), stamp()))
            conn.execute("INSERT OR IGNORE INTO venture_packages(id,owner_id,idea_id,evaluation_id,created_at,package) VALUES(?,?,?,?,?,?)", (package_id, job["owner_id"], job["idea_id"], job["evaluation_id"], stamp(), json.dumps(package, ensure_ascii=False)))
            conn.execute("INSERT OR IGNORE INTO startup_packages(id,owner_id,idea_id,evaluation_id,package,created_at) VALUES(?,?,?,?,?,?)", (str(uuid.uuid4()), job["owner_id"], job["idea_id"], job["evaluation_id"], json.dumps(package, ensure_ascii=False), stamp()))
            final_report["enhancement"] = enhancement
            final_report["investor_package"] = package
        if final_status == "completed":
            conn.execute("INSERT OR IGNORE INTO final_evaluations(id,owner_id,idea_id,job_id,created_at,score,report) VALUES(?,?,?,?,?,?,?)", (final_report["id"], job["owner_id"], job["idea_id"], job["id"], final_report["completion_timestamp"], score_result["score"], json.dumps(final_report, ensure_ascii=False)))
            stored = conn.execute("SELECT id,report FROM final_evaluations WHERE owner_id=? AND job_id=?", (job["owner_id"], job["id"])).fetchone()
            final_report = json.loads(stored["report"])
        conn.execute("UPDATE analysis_jobs SET status=?,stage=?,progress=?,intelligence=?,completed_at=?,duration_ms=?,updated_at=?,lease_owner=NULL,lease_until=NULL,error=? WHERE id=?", (final_status, "retry_wait" if final_status == "queued" else final_status, int(100*intelligence["completed_agents"]/max(1,intelligence["total_agents"])), serialized, terminal_at, duration_ms, stamp(), "Retrying failed analyst runs." if final_status == "queued" else None if final_status == "completed" else "One or more analyst runs failed after maximum attempts.", job["id"]))
        # Upsert individual agents allows safe retry after process interruption.
        for item, usage in zip(intelligence["agents"], intelligence["usage"]):
            conn.execute("UPDATE agent_runs SET status=?,result=?,error=?,completed_at=COALESCE(completed_at,?),duration_ms=?,attempt=? WHERE job_id=? AND owner_id=? AND agent_id=?", (item["status"], json.dumps(item["output"], ensure_ascii=False) if item["output"] is not None else None, item["error"], stamp(), usage.get("latency_ms", 0), job["attempt"], job["id"], job["owner_id"], item["agent_id"]))
        if final_status == "completed":
            conn.execute("UPDATE analysis_jobs SET intelligence=? WHERE id=? AND owner_id=?", (json.dumps({**intelligence, "final_evaluation_id": final_report["id"], "final_score": final_report["score"], "evidence_confidence": final_report["evidence_confidence"], "contradictions": contradictions}, ensure_ascii=False), job["id"], job["owner_id"]))
            event(conn, job["owner_id"], job["id"], "final_evaluation_created", "complete", f"Immutable evidence evaluation {final_report['id']} stored; score {final_report['score']}/100.")
        if final_status == "queued":
            conn.execute("UPDATE agent_runs SET status='queued',result=NULL,error='Retry scheduled',started_at=NULL,completed_at=NULL WHERE job_id=? AND owner_id=? AND status='failed'", (job["id"], job["owner_id"]))
        event(conn, job["owner_id"], job["id"], "retry_scheduled" if final_status == "queued" else final_status, final_status, f"Analysis attempt finished with {intelligence['completed_agents']}/{intelligence['total_agents']} analysts; attempt {job['attempt']}/{job['max_attempts']}.")
        conn.commit()
        return True
    except Exception as exc:
        conn.rollback()
        conn.execute("BEGIN IMMEDIATE")
        current = conn.execute("SELECT attempt,max_attempts,lease_owner FROM analysis_jobs WHERE id=?", (job["id"],)).fetchone()
        if current and current["lease_owner"] == worker_id:
            retry = current["attempt"] < current["max_attempts"]
            new_status = "queued" if retry else "failed"
            finished = None if retry else stamp()
            conn.execute("UPDATE analysis_jobs SET status=?,stage=?,error=?,lease_owner=NULL,lease_until=NULL,completed_at=?,updated_at=? WHERE id=?", (new_status, "retry_wait" if retry else "failed", type(exc).__name__, finished, stamp(), job["id"]))
            event(conn, job["owner_id"], job["id"], "retry_scheduled" if retry else "failed", new_status, f"Worker error ({type(exc).__name__}); {'retry queued' if retry else 'attempt limit reached'}.")
        conn.commit()
        return False
    finally:
        conn.close()


def run_once(path=None, worker_id=None, analyzer=analyze):
    job = claim_job(worker_id=worker_id, path=path)
    return False if job is None else process_job(job, path=path, worker_id=worker_id or job["lease_owner"], analyzer=analyzer)


def worker_loop(stop_event: threading.Event | None = None, poll_seconds=1.0, path=None):
    stop_event = stop_event or threading.Event()
    worker_id = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
    while not stop_event.is_set():
        if not run_once(path=path, worker_id=worker_id):
            stop_event.wait(max(0.1, min(10, poll_seconds)))


if __name__ == "__main__":
    worker_loop()