import asyncio
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from pathik.adapters.db import models as _models  # noqa: F401
from pathik.adapters.db.base import Base
from sqlalchemy import create_engine, inspect

API_DIR = Path(__file__).resolve().parents[1]


def alembic_config(database_file: Path) -> Config:
    config = Config(str(API_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(API_DIR / "migrations"))
    config.set_main_option("sqlalchemy.url", f"sqlite+aiosqlite:///{database_file.as_posix()}")
    return config


def upgrade(database_file: Path) -> None:
    # Alembic's env.py starts its own event loop, so run it off the test thread's loop.
    asyncio.run(asyncio.to_thread(command.upgrade, alembic_config(database_file), "head"))


@pytest.fixture
def migrated(tmp_path: Path) -> Path:
    database_file = tmp_path / "migrated.db"
    upgrade(database_file)
    return database_file


def test_upgrade_creates_every_table(migrated: Path) -> None:
    engine = create_engine(f"sqlite:///{migrated.as_posix()}")
    tables = set(inspect(engine).get_table_names())
    assert {
        "users",
        "chats",
        "messages",
        "expenses",
        "idempotency_keys",
        "deletion_log",
        "alembic_version",
    } <= tables


def test_models_and_migration_are_in_sync(migrated: Path) -> None:
    """Fails when a model changes without a migration."""
    engine = create_engine(f"sqlite:///{migrated.as_posix()}")
    with engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        diff = compare_metadata(context, Base.metadata)
    assert diff == []


def test_downgrade_removes_everything(tmp_path: Path) -> None:
    database_file = tmp_path / "down.db"
    upgrade(database_file)

    asyncio.run(asyncio.to_thread(command.downgrade, alembic_config(database_file), "base"))

    engine = create_engine(f"sqlite:///{database_file.as_posix()}")
    assert set(inspect(engine).get_table_names()) <= {"alembic_version"}
