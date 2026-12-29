"""Whether the database has the tables that this program needs."""

import asyncio
import logging
from enum import StrEnum
from pathlib import Path

from alembic.script import ScriptDirectory
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, ProgrammingError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tyrantera.core.errors import Unavailable, error_response

logger = logging.getLogger(__name__)

COMMAND = "alembic upgrade head"
READY_SECONDS = 3
CHECK_SECONDS = 5
_UNDEFINED_TABLE = "42P01"
_UNDEFINED_COLUMN = "42703"
_FOLDER = Path(__file__).parents[2] / "migrations"


class State(StrEnum):
    current = "current"
    # Tables or columns are missing.
    behind = "behind"
    # A newer version of the program has migrated it.
    ahead = "ahead"


_PROBLEMS = {
    State.behind: (
        "database_not_migrated",
        "The database is older than this server. Whoever runs the server has to run "
        f"“{COMMAND}”, in development “uv run {COMMAND}” in the folder backend.",
    ),
    State.ahead: (
        "database_newer",
        "The database belongs to a newer version of this server, which has to be started instead.",
    ),
}


class Migrations:
    """The migrations that came with this program. Read once, so make it when the server starts."""

    def __init__(self) -> None:
        folder = ScriptDirectory(str(_FOLDER))
        self.newest = set(folder.get_heads())
        self.known = {script.revision for script in folder.walk_revisions()}

    async def state(self, session: AsyncSession) -> State:
        """One small query, so there is no need to keep its answer, which a restore could change."""
        try:
            applied = set(await session.scalars(text("SELECT version_num FROM alembic_version")))
        except ProgrammingError as exc:
            if getattr(exc.orig, "sqlstate", None) != _UNDEFINED_TABLE:
                raise
            return State.behind
        if self.newest <= applied:
            return State.current
        return State.ahead if applied - self.known else State.behind

    async def ready(self, session: AsyncSession) -> None:
        """A database that is ahead is fine: during an upgrade the old servers go on for a while."""
        try:
            async with asyncio.timeout(READY_SECONDS):
                state = await self.state(session)
        except TimeoutError:
            raise Unavailable("The database is not answering.") from None
        if state is State.behind:
            code, message = _PROBLEMS[state]
            raise Unavailable(message, code=code)

    async def wait(self, maker: async_sessionmaker[AsyncSession]) -> None:
        """Return once the tables are there. The log says what is wrong, once for each cause."""
        state: State | None = State.current
        while True:
            before = state
            try:
                async with maker() as session:
                    state = found = await self.state(session)
            except (SQLAlchemyError, OSError) as exc:
                state = None
                if before is not None:
                    error = str(getattr(exc, "orig", exc))
                    logger.warning("database does not answer yet", extra={"error": error})
            else:
                if found is not before:
                    _report(found)
                if found is not State.behind:
                    return
            await asyncio.sleep(CHECK_SECONDS)


def _report(state: State) -> None:
    match state:
        case State.current:
            logger.info("database is ready")
        case State.behind:
            logger.error(f"database is behind the server, run: {COMMAND}")
        case State.ahead:
            logger.warning("database is newer than the server")


def install(app: FastAPI) -> None:
    @app.exception_handler(ProgrammingError)
    async def _missing(request: Request, exc: ProgrammingError) -> JSONResponse:
        """A table or column that is not there is a defect, unless the database is the wrong one."""
        if getattr(exc.orig, "sqlstate", None) not in (_UNDEFINED_TABLE, _UNDEFINED_COLUMN):
            raise exc
        try:
            async with request.app.state.sessionmaker() as session:
                state = await request.app.state.migrations.state(session)
        except DBAPIError:
            raise exc from None
        if state is State.current:
            raise exc
        _report(state)
        code, message = _PROBLEMS[state]
        return error_response(Unavailable.status, code, message)
