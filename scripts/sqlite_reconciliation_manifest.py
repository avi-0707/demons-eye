"""Create a read-only, deterministic SQLite inventory for a future PG ETL rehearsal.

This never connects to or writes PostgreSQL and never modifies the input SQLite DB.
The report contains HMAC-free content fingerprints, not idea text or email values.
"""
import argparse
import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def sha256(value):
    return hashlib.sha256(value if isinstance(value, bytes) else str(value).encode("utf-8")).hexdigest()


def create_manifest(path: Path) -> dict:
    path = path.resolve()
    connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only=ON")
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        foreign_keys = connection.execute("PRAGMA foreign_key_check").fetchall()
        if integrity != "ok":
            raise RuntimeError(f"SQLite integrity check failed: {integrity}")
        tables = [row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        counts = {}
        fixed_count_sql = {
            "users": "SELECT COUNT(*) FROM users",
            "ideas": "SELECT COUNT(*) FROM ideas",
            "evaluations": "SELECT COUNT(*) FROM evaluations",
            "special_vault": "SELECT COUNT(*) FROM special_vault",
            "bookmarks": "SELECT COUNT(*) FROM bookmarks",
            "audit_log": "SELECT COUNT(*) FROM audit_log",
            "venture_packages": "SELECT COUNT(*) FROM venture_packages",
        }
        for table, query in fixed_count_sql.items():
            if table in tables:
                counts[table] = connection.execute(query).fetchone()[0]
        for table in tables:
            if table.startswith("legacy_evaluations_") or table == "legacy_venture_packages":
                # Legacy schemas vary. sqlite_master identifiers are quoted.
                identifier = '"' + table.replace('"', '""') + '"'
                counts[table] = connection.execute("SELECT COUNT(*) FROM " + identifier).fetchone()[0]

        users = [dict(row) for row in connection.execute("SELECT id,email,alias,created_at,disabled FROM users ORDER BY id")]
        user_fingerprints = [{"source_id": row["id"], "email_sha256": sha256(row["email"].lower()), "alias_sha256": sha256(row["alias"]), "created_at": row["created_at"], "disabled": row["disabled"]} for row in users]

        idea_rows = connection.execute("SELECT id,owner_id,title,idea,status,created_at,updated_at FROM ideas ORDER BY id").fetchall() if "ideas" in tables else []
        idea_fingerprints = [{"source_id": row["id"], "source_owner_id": row["owner_id"], "title_sha256": sha256(row["title"]), "content_sha256": sha256(row["idea"]), "status": row["status"], "created_at": row["created_at"], "updated_at": row["updated_at"]} for row in idea_rows]

        evaluation_rows = connection.execute("SELECT id,owner_id,idea_id,created_at,score,decision,report FROM evaluations ORDER BY id").fetchall() if "evaluations" in tables else []
        evaluation_fingerprints = [{"source_id": row["id"], "source_owner_id": row["owner_id"], "idea_id": row["idea_id"], "created_at": row["created_at"], "score": row["score"], "decision": row["decision"], "report_sha256": sha256(row["report"])} for row in evaluation_rows]

        publication_rows = connection.execute("SELECT sv.id,sv.idea_id,i.owner_id,sv.creator_alias,sv.content,sv.public_score,sv.include_score,sv.created_at FROM special_vault sv JOIN ideas i ON i.id=sv.idea_id ORDER BY sv.id").fetchall() if "special_vault" in tables else []
        publication_fingerprints = [{"source_id": row["id"], "idea_id": row["idea_id"], "source_owner_id": row["owner_id"], "creator_alias_sha256": sha256(row["creator_alias"] or ""), "projection_sha256": sha256(row["content"]), "public_score": row["public_score"], "include_score": row["include_score"], "created_at": row["created_at"]} for row in publication_rows]

        known_ids = {row["id"] for row in users}
        orphan_ideas = [row["id"] for row in idea_rows if row["owner_id"] not in known_ids]
        owner_by_idea = {row["id"]: row["owner_id"] for row in idea_rows}
        orphan_evaluations = [row["id"] for row in evaluation_rows if row["idea_id"] not in owner_by_idea or owner_by_idea.get(row["idea_id"]) != row["owner_id"]]
        orphan_publications = [row["id"] for row in publication_rows if row["idea_id"] not in owner_by_idea]
        legacy = [{"table": name, "count": counts.get(name), "preservation": "ownerless legacy rows; retain in quarantine pending explicit ownership decision"} for name in tables if name.startswith("legacy_")]

        report = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "source_path": str(path),
            "source_sha256": sha256(path.read_bytes()),
            "read_only": True,
            "postgres_connected": False,
            "postgres_import_performed": False,
            "integrity_check": integrity,
            "sqlite_foreign_key_violations": len(foreign_keys),
            "counts": counts,
            "entity_fingerprint_counts": {"users": len(user_fingerprints), "ideas": len(idea_fingerprints), "historical_evaluations": len(evaluation_fingerprints), "publications": len(publication_fingerprints)},
            "users": user_fingerprints,
            "ideas": idea_fingerprints,
            "historical_evaluations": evaluation_fingerprints,
            "community_public_projections": publication_fingerprints,
            "orphan_checks": {"ideas_without_owner": orphan_ideas, "evaluations_missing_owner_matched_idea": orphan_evaluations, "publications_without_source_idea": orphan_publications},
            "legacy_ownerless_records": legacy,
            "destination_counts": None,
            "reconciliation_status": "source inventory only; PostgreSQL destination comparison pending a separately approved disposable PG service",
        }
        report["manifest_sha256"] = sha256(json.dumps(report, sort_keys=True, separators=(",", ":")))
        return report
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--expect-sha256", help="abort if input differs from verified backup checksum")
    args = parser.parse_args()
    actual_hash = sha256(args.source.resolve().read_bytes())
    if args.expect_sha256 and actual_hash.lower() != args.expect_sha256.lower():
        raise SystemExit("Source checksum mismatch; refusing to build reconciliation manifest")
    report = create_manifest(args.source)
    if any(report["orphan_checks"].values()):
        report["reconciliation_status"] = "BLOCKED: orphaned records found; do not import"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.output.resolve()), "source_sha256": report["source_sha256"], "manifest_sha256": report["manifest_sha256"], "counts": report["counts"], "orphan_checks": report["orphan_checks"], "legacy_ownerless_records": report["legacy_ownerless_records"], "reconciliation_status": report["reconciliation_status"], "postgres_connected": False, "postgres_import_performed": False}, indent=2))


if __name__ == "__main__":
    main()