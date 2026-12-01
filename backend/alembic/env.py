"""Alembic environment. Only Screwceus API tables are managed: the shared Neon database also holds
tables from an older app, which autogenerate must never try to drop."""

from __future__ import annotations

from alembic import context
from screwceus_api import models
from screwceus_api.config import get_settings, normalize_database_url
from screwceus_api.db import make_engine
from sqlmodel import SQLModel

VERSION_TABLE = "screwceus_alembic_version"

config = context.config
target_metadata = SQLModel.metadata


def database_url() -> str:
    # Tests set sqlalchemy.url programmatically; otherwise DATABASE_URL from the environment / backend/.env.
    return normalize_database_url(config.get_main_option("sqlalchemy.url") or get_settings().database_url)


def include_name(name: str | None, type_: str, parent_names: dict) -> bool:
    if type_ == "table":
        return name in models.TABLE_NAMES
    return True


def run_migrations_offline() -> None:
    context.configure(url=database_url(), target_metadata=target_metadata, literal_binds=True,
                      version_table=VERSION_TABLE, include_name=include_name, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = make_engine(database_url())
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, version_table=VERSION_TABLE,
                          include_name=include_name, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
