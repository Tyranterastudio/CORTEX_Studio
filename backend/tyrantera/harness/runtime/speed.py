"""Remembers how long models took to answer, for harnesses that choose the fastest.

A measurement is the time a model worked on one request until its answer was accepted: all its
calls, with retries and the waits between them, but not tools, other models or people. Time to the
first words would favour a model that starts early and writes slowly, and says nothing about a JSON
answer, which is of no use before its end.

How long an answer is depends on the instructions and the settings, so only runs of the very same
configuration are compared, in one workspace. Which requests a model got still differs. Several
measurements and their median even that out, but do not remove it.

It is kept in this process only, like the circuits. Another one measures for itself.
"""

import json
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from hashlib import sha256

from tyrantera.harness.domain.config import HarnessConfig, ModelBinding
from tyrantera.harness.domain.cost import Pace

MOST_KEPT = 1_000
MOST_EACH = 20
# After this a measurement no longer counts, so a model that was slow gets another turn.
FRESH_SECONDS = 24 * 60 * 60
FAILING_SECONDS = 10 * 60

_Key = tuple[uuid.UUID, bytes]


@dataclass
class _Record:
    # When each answer came, and how long it took.
    answers: deque[tuple[float, float]] = field(default_factory=lambda: deque(maxlen=MOST_EACH))
    failed_at: float | None = None


class Speeds:
    def __init__(
        self, *, clock: Callable[[], float] = time.monotonic, most: int = MOST_KEPT
    ) -> None:
        self._clock = clock
        self._most = most
        # By configuration, then by the id of the model in it. The one that changed longest ago
        # comes first.
        self._records: dict[_Key, dict[str, _Record]] = {}

    def paces(self, workspace_id: uuid.UUID, config: HarnessConfig) -> dict[str, Pace]:
        """What is known about the models of a configuration, by their id in it."""
        if config.models.strategy != "fastest":
            return {}
        now = self._clock()
        return {
            id_: Pace(
                seconds=tuple(took for at, took in r.answers if now - at < FRESH_SECONDS),
                failing=r.failed_at is not None and now - r.failed_at < FAILING_SECONDS,
            )
            for id_, r in self._records.get(_key(workspace_id, config), {}).items()
        }

    def timer(
        self, workspace_id: uuid.UUID, config: HarnessConfig
    ) -> Callable[[ModelBinding, float | None], None] | None:
        """Takes down what the engine measures. None when the harness has no use for it."""
        if config.models.strategy != "fastest":
            return None
        key = _key(workspace_id, config)

        def add(binding: ModelBinding, seconds: float | None) -> None:
            models = self._records.pop(key, {})
            self._records[key] = models
            if len(self._records) > self._most:
                del self._records[next(iter(self._records))]
            record = models.setdefault(binding.id, _Record())
            now = self._clock()
            record.failed_at = now if seconds is None else None
            if seconds is not None:
                record.answers.append((now, seconds))

        return add


def _key(workspace_id: uuid.UUID, config: HarnessConfig) -> _Key:
    return workspace_id, sha256(json.dumps(config.canonical()).encode()).digest()
