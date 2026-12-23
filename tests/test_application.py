"""Pytest adapter so security regressions run in the pytest CI gate."""
import unittest

from test_demons_eye import DemonEyeTests


def _claim_job_process(path, worker, out):
    from analysis_worker import claim_job
    claimed = claim_job(path=path, worker_id=worker)
    out.put(claimed["id"] if claimed else None)


def test_full_security_regression_suite():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(DemonEyeTests)
    result = unittest.TestResult()
    suite.run(result)
    assert result.wasSuccessful(), "\n".join(str(item) for item in result.errors + result.failures)


def test_persistent_worker_claim_completion_and_owner_isolation():
    import json
    import tempfile
    from pathlib import Path
    from unittest.mock import patch
    import demon_app
    from analysis_worker import claim_job, process_job, recover_stale_jobs

    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "worker-test.sqlite3"
        old = demon_app.DATABASE
        demon_app.DATABASE = path
        try:
            demon_app.initialize()
            client = demon_app.app.test_client()
            response = client.post("/api/register", json={"email": "worker@example.test", "password": "strong-worker-2026"})
            token = response.json["csrf_token"]
            created = client.post("/api/ideas", json={"idea": "A clinic has a costly patient problem and the buyer will pay for a monthly workflow solution."}, headers={"X-CSRF-Token": token})
            assert created.status_code == 201
            evaluation_id, idea_id = created.json["report"]["id"], created.json["idea_id"]
            job_id = created.json["report"]["analysis_job_id"]
            queued = client.post(f"/api/ideas/{idea_id}/analysis-jobs", json={"evaluation_id": evaluation_id, "idempotency_key": "same-request"}, headers={"X-CSRF-Token": token})
            assert queued.status_code == 200 and queued.json["duplicate"]
            assert queued.json["job_id"] == job_id
            claimed = claim_job(path=path, worker_id="worker-a")
            assert claimed["status"] == "running" and claimed["attempt"] == 1
            # A second claimant cannot duplicate the running job.
            assert claim_job(path=path, worker_id="worker-b") is None
            assert process_job(claimed, path=path, worker_id="worker-a")
            status = client.get(f"/api/analysis-jobs/{claimed['id']}")
            assert status.status_code == 200 and status.json["status"] == "completed"
            assert status.json["started_at"] and status.json["completed_at"] and status.json["duration_ms"] is not None
            assert len(status.json["events"]) >= 3
            with demon_app.connect() as db:
                original_before = db.execute("SELECT report FROM evaluations WHERE id=?", (evaluation_id,)).fetchone()[0]
                assert db.execute("PRAGMA foreign_key_check").fetchall() == []
            other = demon_app.app.test_client()
            other.post("/api/register", json={"email": "other-worker@example.test", "password": "strong-worker-2027"})
            assert other.get(f"/api/analysis-jobs/{claimed['id']}").status_code == 404
            with demon_app.connect() as db:
                assert db.execute("SELECT report FROM evaluations WHERE id=?", (evaluation_id,)).fetchone()[0] == original_before
        finally:
            demon_app.DATABASE = old


def test_stale_worker_lease_recovers_then_exhausts_bounded_attempts():
    import tempfile
    from pathlib import Path
    import demon_app
    from analysis_worker import claim_job, recover_stale_jobs

    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "stale.sqlite3"
        old = demon_app.DATABASE
        demon_app.DATABASE = path
        try:
            demon_app.initialize()
            with demon_app.connect() as db:
                db.execute("INSERT INTO users(id,email,password_hash,alias,created_at) VALUES('u','u@example.test','hash','u','now')")
                db.execute("INSERT INTO ideas(id,owner_id,title,idea,created_at,updated_at) VALUES('i','u','idea','long enough idea text','now','now')")
                db.execute("INSERT INTO evaluations VALUES('e','u','i','now',1,'rethink','{}')")
                db.execute("INSERT INTO analysis_jobs(id,owner_id,idea_id,evaluation_id,status,stage,progress,intelligence,created_at,updated_at,attempt,max_attempts,lease_owner,lease_until) VALUES('j','u','i','e','running','analysis',0,'{}','now','now',1,2,'crashed','2000-01-01T00:00:00+00:00')")
            assert recover_stale_jobs(path=path) == 1
            claimed = claim_job(path=path, worker_id="restarted")
            assert claimed["id"] == "j" and claimed["attempt"] == 2
            with demon_app.connect() as db:
                db.execute("UPDATE analysis_jobs SET status='running',lease_until='2000-01-01T00:00:00+00:00' WHERE id='j'")
            assert recover_stale_jobs(path=path) == 1
            with demon_app.connect() as db:
                job = db.execute("SELECT status,error FROM analysis_jobs WHERE id='j'").fetchone()
            assert job["status"] == "failed"
        finally:
            demon_app.DATABASE = old


def test_worker_persists_agent_results_incrementally():
    import tempfile
    from pathlib import Path
    import demon_app
    from analysis_worker import claim_job, process_job

    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "incremental.sqlite3"
        old = demon_app.DATABASE
        demon_app.DATABASE = path
        try:
            demon_app.initialize()
            with demon_app.connect() as db:
                db.execute("INSERT INTO users(id,email,password_hash,alias,created_at) VALUES('u','u@example.test','hash','u','now')")
                db.execute("INSERT INTO ideas(id,owner_id,title,idea,created_at,updated_at) VALUES('i','u','idea','long enough idea text','now','now')")
                db.execute("INSERT INTO evaluations VALUES('e','u','i','now',1,'rethink','{}')")
                db.execute("INSERT INTO analysis_jobs(id,owner_id,idea_id,evaluation_id,status,stage,progress,intelligence,created_at,updated_at,max_attempts) VALUES('j','u','i','e','queued','queued',0,'{}','now','now',3)")
                from venture_intelligence import AGENT_SPECS
                for spec in AGENT_SPECS:
                    db.execute("INSERT INTO agent_runs(id,owner_id,job_id,agent_id,status,created_at) VALUES(?,?,?,?,?,?)", (spec['id'],'u','j',spec['id'],'queued','now'))
            job = claim_job(path=path, worker_id="incremental")

            def partial(_idea, on_agent):
                spec = {"findings": ["One verified worker result"]}
                for agent in [{"agent_id": "customer", "agent": "Customer", "status": "completed", "origin": "heuristic_simulated", "output": spec, "error": None}]:
                    on_agent(agent, {"agent_id": agent['agent_id'], "origin": "heuristic_simulated", "status": "completed", "latency_ms": 1})
                raise RuntimeError("simulated process interruption")

            assert not process_job(job, path=path, worker_id="incremental", analyzer=partial)
            with demon_app.connect() as db:
                row = db.execute("SELECT status,result FROM agent_runs WHERE job_id='j' AND agent_id='customer'").fetchone()
                queued = db.execute("SELECT COUNT(*) FROM agent_runs WHERE job_id='j' AND status='queued'").fetchone()[0]
            assert row["status"] == "completed" and row["result"]
            assert queued == 6
        finally:
            demon_app.DATABASE = old


def test_job_cancellation_and_idempotent_submission():
    import tempfile
    from pathlib import Path
    import demon_app

    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "cancel.sqlite3"
        old = demon_app.DATABASE
        demon_app.DATABASE = path
        try:
            demon_app.initialize()
            client = demon_app.app.test_client()
            registered = client.post("/api/register", json={"email": "cancel@example.test", "password": "strong-cancel-2026"})
            token = registered.json["csrf_token"]
            result = client.post("/api/ideas", json={"idea": "A school has an urgent costly problem and the buyer can pay for a monthly solution."}, headers={"X-CSRF-Token": token})
            job_id = result.json["report"]["analysis_job_id"]
            idea_id, evaluation_id = result.json["idea_id"], result.json["report"]["id"]
            first = client.post(f"/api/ideas/{idea_id}/analysis-jobs", json={"evaluation_id": evaluation_id, "idempotency_key": "retry-safe"}, headers={"X-CSRF-Token": token})
            assert first.status_code == 200 and first.json["job_id"] == job_id
            cancel = client.post(f"/api/analysis-jobs/{job_id}/cancel", json={}, headers={"X-CSRF-Token": token})
            assert cancel.status_code == 200 and cancel.json["status"] == "cancelled"
            assert client.get(f"/api/analysis-jobs/{job_id}").json["status"] == "cancelled"
        finally:
            demon_app.DATABASE = old


def test_sqlite_backup_restore_preserves_analysis_job_state():
    import tempfile
    import sqlite3
    from pathlib import Path
    import demon_app
    from scripts.sqlite_backup import backup, integrity

    with tempfile.TemporaryDirectory() as temporary:
        source = Path(temporary) / "source.sqlite3"
        snapshot = Path(temporary) / "snapshot.sqlite3"
        restored = Path(temporary) / "restored.sqlite3"
        old = demon_app.DATABASE
        demon_app.DATABASE = source
        try:
            demon_app.initialize()
            with demon_app.connect() as db:
                db.execute("INSERT INTO users(id,email,password_hash,alias,created_at) VALUES('u','u@example.test','hash','u','now')")
                db.execute("INSERT INTO ideas(id,owner_id,title,idea,created_at,updated_at) VALUES('i','u','idea','long enough idea text','now','now')")
                db.execute("INSERT INTO evaluations VALUES('e','u','i','now',1,'rethink','{}')")
                db.execute("INSERT INTO analysis_jobs(id,owner_id,idea_id,evaluation_id,status,stage,progress,intelligence,created_at,updated_at,max_attempts) VALUES('j','u','i','e','running','analysis',40,'{}','now','now',3)")
                db.execute("INSERT INTO workflow_events(owner_id,job_id,event_type,stage,detail,created_at) VALUES('u','j','started','analysis','test','now')")
            backup(source, snapshot)
            src = sqlite3.connect(snapshot)
            dst = sqlite3.connect(restored)
            src.backup(dst)
            dst.close(); src.close()
            result = integrity(restored)
            assert result["integrity_check"] == "ok" and result["foreign_key_violations"] == 0
            restored_db = sqlite3.connect(restored)
            assert restored_db.execute("SELECT status,progress FROM analysis_jobs WHERE id='j'").fetchone() == ("running", 40)
            assert restored_db.execute("SELECT COUNT(*) FROM workflow_events WHERE job_id='j'").fetchone()[0] == 1
            restored_db.close()
        finally:
            demon_app.DATABASE = old


def test_final_evidence_evaluation_is_immutable_separate_and_private():
    import tempfile
    import json
    import pytest
    from pathlib import Path
    import demon_app
    from analysis_worker import claim_job, process_job
    from venture_intelligence import AGENT_SPECS

    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "final.sqlite3"
        old = demon_app.DATABASE
        demon_app.DATABASE = path
        try:
            demon_app.initialize()
            client = demon_app.app.test_client()
            reg = client.post("/api/register", json={"email": "final@example.test", "password": "strong-final-2026"})
            token = reg.json["csrf_token"]
            created = client.post("/api/ideas", json={"idea": "A platform enabling neighbourhood households to aggregate grocery demand and negotiate wholesale purchasing prices."}, headers={"X-CSRF-Token": token})
            report, idea_id = created.json["report"], created.json["idea_id"]
            original_score = report["score"]
            assert report["evidence_based_score"] is None and report["preliminary_only"] is True
            job = claim_job(path=path, worker_id="final-worker")

            def no_evidence_analyzer(idea, on_agent=None, on_agent_start=None):
                agents, usage = [], []
                for spec in AGENT_SPECS:
                    if on_agent_start: on_agent_start(spec)
                    output = {"findings": ["No independent evidence; founder statement only."], "evidence": [], "source_refs": [], "assumptions": [], "risks": [], "missing_information": [], "confidence": "low", "recommended_actions": [], "evaluation": {"score": 100, "maximum": 100, "reasoning": "Ignored"}, "rubric_assessments": []}
                    item = {"agent_id": spec["id"], "agent": spec["name"], "status": "completed", "origin": "provider_model", "output": output, "error": None}
                    use = {"agent_id": spec["id"], "status": "completed", "origin": "provider_model", "model": "mock", "latency_ms": 1}
                    agents.append(item); usage.append(use)
                    if on_agent: on_agent(item, use)
                return {"status": "completed", "provider_status": "configured", "model": "mock", "evaluation_mode": "mocked_testing", "research": {"status": "failed", "message": "mocked search failure", "sources": [], "queries": []}, "agents": agents, "usage": usage, "completed_agents": 7, "total_agents": 7, "verified_source_count": 0}

            assert process_job(job, path=path, worker_id="final-worker", analyzer=no_evidence_analyzer)
            with demon_app.connect() as db:
                original_after = db.execute("SELECT report,score FROM evaluations WHERE id=?", (report["id"],)).fetchone()
                final = db.execute("SELECT score,report FROM final_evaluations WHERE job_id=?", (job["id"],)).fetchone()
                assert db.execute("SELECT COUNT(*) FROM final_evaluations WHERE job_id=?", (job["id"],)).fetchone()[0] == 1
                assert db.execute("SELECT COUNT(*) FROM venture_packages WHERE evaluation_id=?", (report["id"],)).fetchone()[0] == 0
            assert original_after["score"] == original_score
            assert json.loads(final["report"])["legacy_screening_score"] == original_score
            assert final["score"] == 0
            assert json.loads(final["report"])["evaluation_mode"] == "mocked_testing"
            with demon_app.connect() as db:
                with pytest.raises(Exception):
                    db.execute("UPDATE final_evaluations SET score=100 WHERE job_id=?", (job["id"],))
            other = demon_app.app.test_client()
            other.post("/api/register", json={"email": "final-other@example.test", "password": "strong-final-2027"})
            assert other.get(f"/api/ideas/{idea_id}/final-evaluations").status_code == 404
            assert client.get(f"/api/ideas/{idea_id}/final-evaluations").json[0]["score"] == 0
            ready = client.get("/api/provider-readiness")
            assert ready.status_code == 200 and ready.json["live_connectivity_test"].startswith("not_run")
        finally:
            demon_app.DATABASE = old


def test_two_processes_atomically_claim_distinct_jobs(tmp_path):
    import sqlite3
    import multiprocessing
    from analysis_worker import claim_job
    import demon_app

    db_path = tmp_path / "concurrency.sqlite3"
    old = demon_app.DATABASE
    demon_app.DATABASE = db_path
    try:
        demon_app.initialize()
        with demon_app.connect() as db:
            db.execute("INSERT INTO users(id,email,password_hash,alias,created_at) VALUES('u','u@example.test','hash','u','now')")
            db.execute("PRAGMA journal_mode=WAL")
            for idx in range(2):
                db.execute("INSERT INTO ideas(id,owner_id,title,idea,created_at,updated_at) VALUES(?,?,?,?,?,?)", (f"i{idx}","u","idea","a sufficiently long idea description","now","now"))
                db.execute("INSERT INTO evaluations VALUES(?,?,?,?,?,?,?)", (f"e{idx}","u",f"i{idx}","now",1,"rethink","{}"))
                db.execute("INSERT INTO analysis_jobs(id,owner_id,idea_id,evaluation_id,status,stage,progress,intelligence,created_at,updated_at,max_attempts) VALUES(?,?,?,?,?,?,?,?,?,?,?)", (f"j{idx}","u",f"i{idx}",f"e{idx}","queued","queued",0,"{}","now","now",3))
        ctx = multiprocessing.get_context("spawn")
        output = ctx.Queue()
        processes = [ctx.Process(target=_claim_job_process,args=(str(db_path),f"process-{idx}",output)) for idx in range(2)]
        for process in processes: process.start()
        for process in processes: process.join(20)
        assert all(process.exitcode == 0 for process in processes)
        ids = [output.get(timeout=2), output.get(timeout=2)]
        assert set(ids) == {"j0", "j1"}
        with sqlite3.connect(db_path) as db:
            assert db.execute("SELECT COUNT(DISTINCT lease_owner) FROM analysis_jobs WHERE status='running'").fetchone()[0] == 2
    finally:
        demon_app.DATABASE = old