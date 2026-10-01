"""Database plumbing: URL resolution, naming convention, declarative base.

PROTOTYPE - synthetic data only. See docs/data-protection.md before any real data.

The server stores and syncs history. It never computes a dose: that is the on-device
dosing engine's job (packages/dosing-engine, ADR 0002).
"""

from __future__ import annotations

import os

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

DEFAULT_DATABASE_URL = "postgresql+psycopg://postgres:postgres@localhost:5432/insuliscan_dev"

# Every constraint gets a predictable name, so a failing test can assert on the name the
# database reports rather than on a message that changes between PostgreSQL versions.
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s",
    "pk": "pk_%(table_name)s",
}

metadata = MetaData(naming_convention=NAMING_CONVENTION)


class Base(DeclarativeBase):
    metadata = metadata


def database_url() -> str:
    """Resolve the database URL from DATABASE_URL, falling back to a local dev database."""
    return os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)
