"""Encrypts every stored API key again with the current `TYR_SECRET_KEY`.

Run `python -m tyrantera.harness.rekey` after moving the earlier key to `TYR_OLD_SECRET_KEYS`.
"""

import asyncio
import sys

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import undefer

from tyrantera.core.config import get_settings
from tyrantera.core.db import make_engine, make_sessionmaker
from tyrantera.core.loop import new_event_loop
from tyrantera.core.vault import CannotOpen, Vault
from tyrantera.harness.credentials import reseal
from tyrantera.harness.models import Credential
from tyrantera.identity import models as _identity  # noqa: F401  Its tables are referred to.


async def rekey(sessionmaker: async_sessionmaker[AsyncSession], vault: Vault) -> tuple[int, int]:
    """How many were encrypted again, and how many could not be read."""
    done = lost = 0
    async with sessionmaker() as session:
        rows = await session.scalars(
            select(Credential)
            .where(Credential.key_id != vault.key_id)
            .options(undefer(Credential.sealed))
            .with_for_update()
        )
        for row in rows:
            try:
                await reseal(vault, row)
                done += 1
            except CannotOpen:
                lost += 1
        await session.commit()
    return done, lost


async def _main() -> int:
    settings = get_settings()
    vault = settings.make_vault()
    if vault is None:
        print("TYR_SECRET_KEY is not set.")
        return 1
    engine = make_engine(settings.database_url)
    done, lost = await rekey(make_sessionmaker(engine), vault)
    await engine.dispose()
    print(f"Encrypted {done} again. {lost} could not be read and have to be entered again.")
    return 1 if lost else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_main(), loop_factory=new_event_loop))
