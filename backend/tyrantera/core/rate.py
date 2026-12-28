import math
import time
import uuid
from collections import deque
from collections.abc import Callable

from tyrantera.core.errors import TooManyRequests

WINDOW_SECONDS = 60


class RateLimit:
    """How often something happened in the last minute, counted in this process."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._seen: dict[uuid.UUID, deque[float]] = {}

    def count(self, who: uuid.UUID, limit: int, *, doing: str = "start") -> None:
        """Count one more, or refuse it. What is refused does not count."""
        now = self._clock()
        seen = self._seen.setdefault(who, deque())
        while seen and seen[0] <= now - WINDOW_SECONDS:
            seen.popleft()
        if len(seen) >= limit:
            wait = math.ceil(seen[0] + WINDOW_SECONDS - now)
            raise TooManyRequests(
                f"This key may {doing} {limit} runs a minute. Try again in {wait} seconds.",
                code="rate_limited",
                headers={"Retry-After": str(wait)},
            )
        seen.append(now)
