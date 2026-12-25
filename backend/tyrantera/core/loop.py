import asyncio


def new_event_loop() -> asyncio.AbstractEventLoop:
    """A loop the Postgres driver accepts on every platform.

    Windows defaults to a proactor loop, which psycopg refuses. Pass this wherever a loop is
    created: `asyncio.run(..., loop_factory=...)`, or `--loop tyrantera.core.loop:new_event_loop`
    for uvicorn.
    """
    return asyncio.SelectorEventLoop()
