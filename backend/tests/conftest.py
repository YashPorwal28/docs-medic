from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from psycopg import AsyncConnection

from docs_medic import db

SERVER = "postgresql://postgres:test@127.0.0.1:5543"


@pytest.fixture
async def database_url() -> AsyncIterator[str]:
    """A database of its own for each test."""
    name = f"test_{uuid4().hex}"
    async with await AsyncConnection.connect(f"{SERVER}/docsmedic", autocommit=True) as admin:
        await admin.execute(f'CREATE DATABASE "{name}"'.encode())
        yield f"{SERVER}/{name}"
        await admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)'.encode())


@pytest.fixture
async def pool(database_url: str) -> AsyncIterator[db.Pool]:
    pool = await db.open_pool(database_url)
    await db.migrate(pool)
    yield pool
    await pool.close()
