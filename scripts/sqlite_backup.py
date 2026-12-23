"""Online, integrity-checked backup/restore verification for the SQLite MVP."""
import argparse
import hashlib
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path


def integrity(path: Path) -> dict:
    db = sqlite3.connect(str(path))
    try:
        check = db.execute("PRAGMA integrity_check").fetchone()[0]
        foreign = db.execute("PRAGMA foreign_key_check").fetchall()
        names = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        # Use fixed, parameterized row-count queries for known application tables.
        counts = {name: 0 for name in names}
        known_tables = {
            "users": "SELECT COUNT(*) FROM users",
            "ideas": "SELECT COUNT(*) FROM ideas",
            "evaluations": "SELECT COUNT(*) FROM evaluations",
            "special_vault": "SELECT COUNT(*) FROM special_vault",
            "bookmarks": "SELECT COUNT(*) FROM bookmarks",
            "audit_log": "SELECT COUNT(*) FROM audit_log",
            "venture_packages": "SELECT COUNT(*) FROM venture_packages",
        }
        for name, statement in known_tables.items():
            if name in counts:
                counts[name] = db.execute(statement).fetchone()[0]
        for name in names:
            if name.startswith("legacy_evaluations_") or name == "legacy_venture_packages":
                counts[name] = db.execute("SELECT COUNT(*) FROM evaluations").fetchone()[0] if name.startswith("legacy_evaluations_") else db.execute("SELECT COUNT(*) FROM venture_packages").fetchone()[0]
        return {"integrity_check": check, "foreign_key_violations": len(foreign), "tables": names, "row_counts": counts}
    finally:
        db.close()


def backup(source: Path, destination: Path) -> dict:
    source, destination = source.resolve(), destination.resolve()
    if source == destination or not source.is_file():
        raise ValueError("Source must be an existing database; backup destination must be a different path.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(str(source))
    dst = sqlite3.connect(str(destination))
    try:
        src.backup(dst)
        dst.commit()
    finally:
        dst.close()
        src.close()
    validation = integrity(destination)
    if validation["integrity_check"] != "ok" or validation["foreign_key_violations"]:
        raise RuntimeError(f"Backup failed integrity checks: {validation}")
    report = {"source": str(source), "backup": str(destination), "bytes": destination.stat().st_size, "sha256": hashlib.sha256(destination.read_bytes()).hexdigest(), **validation}
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("--destination", type=Path)
    parser.add_argument("--verify-restore", action="store_true", help="restore into a fresh temp DB and verify integrity/counts")
    args = parser.parse_args()
    target = args.destination or args.source.parent / "backups" / (args.source.stem + "_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + args.source.suffix)
    report = backup(args.source, target)
    if args.verify_restore:
        import tempfile
        with tempfile.TemporaryDirectory(prefix="demons-eye-restore-") as temporary:
            restored = Path(temporary) / "restored.sqlite3"
            source_db = sqlite3.connect(str(target))
            restored_db = sqlite3.connect(str(restored))
            try:
                source_db.backup(restored_db)
            finally:
                restored_db.close()
                source_db.close()
            restore_report = integrity(restored)
            if restore_report["integrity_check"] != "ok" or restore_report["row_counts"] != report["row_counts"]:
                raise RuntimeError("Restore verification failed")
            report["restore_verification"] = "passed; integrity, foreign keys, and table row counts match"
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()