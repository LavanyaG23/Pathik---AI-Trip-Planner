import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient
from pathik.api.main import create_app
from pathik.core.config import Settings


def test_an_older_development_database_gets_new_columns_on_startup(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    # A database from before `runs.pending_interrupt` existed.
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE runs (id VARCHAR(40) PRIMARY KEY, chat_id VARCHAR(40),"
            " status VARCHAR(16), user_message_id VARCHAR(40), assistant_message_id VARCHAR(40),"
            " started_at DATETIME, finished_at DATETIME, heartbeat_at DATETIME,"
            " last_seq INTEGER, error JSON, usage JSON)"
        )
    settings = Settings(
        environment="test", database_url=f"sqlite+aiosqlite:///{path}", log_level="WARNING"
    )
    with TestClient(create_app(settings)) as client:
        assert client.get("/healthz").json() == {"status": "ok"}
    with sqlite3.connect(path) as db:
        columns = {row[1] for row in db.execute("PRAGMA table_info(runs)")}
    assert "pending_interrupt" in columns
