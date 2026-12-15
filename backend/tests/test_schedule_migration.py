"""Existing milestone memberships retain dates and get deterministic queue positions."""

import os
import sqlite3
import subprocess
import sys
from pathlib import Path


def test_schedule_migration_preserves_links_and_dates(tmp_path):
    path = tmp_path / "schedule.db"
    env = {**os.environ, "DATABASE_URL": f"sqlite+aiosqlite:///{path}"}
    backend = Path(__file__).resolve().parents[1]

    def migrate(*args):
        subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            cwd=backend,
            env=env,
            check=True,
            capture_output=True,
        )

    migrate("upgrade", "e022")
    with sqlite3.connect(path) as db:
        db.execute(
            "INSERT INTO users (id,username,email,password_hash,display_name,role,avatar_url,is_active,created_at,updated_at) VALUES ('u','user','user@example.com','x','User','admin','',1,'2026-01-01','2026-01-01')"
        )
        for ms_id in ["m1", "m2"]:
            db.execute(
                "INSERT INTO milestones (id,name,description,status,owner_id,start_date,due_date,created_at,updated_at) VALUES (?,?,'','open','u','2026-06-01','2026-06-30','2026-01-01','2026-01-01')",
                (ms_id, ms_id),
            )
        for issue_id, created in [("b", "2026-01-01"), ("a", "2026-01-01"), ("c", "2026-01-02")]:
            db.execute(
                "INSERT INTO issues (id,title,description,status,priority,reporter_id,created_at,updated_at,issue_type,time_estimate_ms,start_date,due_date) VALUES (?,?,'','open','medium','u',?,'2026-01-01','bug',3600000,'2026-06-02','2026-06-10')",
                (issue_id, issue_id, created),
            )
            db.execute(
                "INSERT INTO issue_milestones (milestone_id,issue_id) VALUES (?,?)",
                ("m1", issue_id),
            )
        db.execute("INSERT INTO issue_milestones (milestone_id,issue_id) VALUES ('m2','b')")
    migrate("upgrade", "head")
    with sqlite3.connect(path) as db:
        assert db.execute(
            "SELECT issue_id,schedule_order FROM issue_milestones WHERE milestone_id='m1' ORDER BY schedule_order"
        ).fetchall() == [("a", 0), ("b", 1), ("c", 2)]
        assert db.execute(
            "SELECT issue_id,schedule_order FROM issue_milestones WHERE milestone_id='m2'"
        ).fetchall() == [("b", 0)]
        assert db.execute(
            "SELECT start_date,due_date,time_estimate_ms FROM issues WHERE id='a'"
        ).fetchone() == ("2026-06-02", "2026-06-10", 3600000)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    migrate("downgrade", "e022")
    migrate("upgrade", "head")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM issue_milestones").fetchone() == (4,)
