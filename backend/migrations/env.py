import asyncio

from alembic import context
from sqlalchemy import Connection

from tyrantera.audit import models as _audit  # noqa: F401
from tyrantera.core.config import get_settings
from tyrantera.core.db import Base, make_engine
from tyrantera.core.loop import new_event_loop
from tyrantera.harness import models as _harness  # noqa: F401
from tyrantera.identity import models as _identity  # noqa: F401


def _run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def _main() -> None:
    engine = make_engine(
        context.get_x_argument(as_dictionary=True).get("url") or get_settings().database_url
    )
    async with engine.connect() as connection:
        await connection.run_sync(_run)
    await engine.dispose()


asyncio.run(_main(), loop_factory=new_event_loop)
