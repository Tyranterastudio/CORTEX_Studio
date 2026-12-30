"""Stops calls to a model that keeps failing, for a while, so that runs do not wait for it.

Every circuit starts closed: calls go through, and failures in a row are counted. After enough of
them it opens, and calls fail at once. When its time is up it is half-open: one call goes through as
a trial. If that works the circuit closes, and if it fails the circuit opens again.

The state is kept in this process only. Another server process finds out for itself.
"""

import math
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from tyrantera.harness.domain.config import ModelBinding, Provider
from tyrantera.harness.runtime.provider import FailureKind, ProviderError

MOST_KEPT = 10_000


@dataclass(frozen=True)
class CircuitKey:
    """Whose calls share a circuit.

    The workspace is part of it, so what one does never stops the calls of another. The attempt
    timeout is too, so a harness that gives a model too little time only stops itself and those
    that give it as little.
    """

    workspace_id: uuid.UUID
    provider: Provider
    address: str | None
    credential: str | None
    model: str
    attempt_timeout_seconds: float


@dataclass
class _Circuit:
    failures: int = 0
    # None while it is closed. Once this has passed, it is half-open.
    open_until: float | None = None
    trying: bool = False


class Circuits:
    """Only models that failed last time take up memory, and never more than `most` of them."""

    def __init__(
        self,
        failures: int,
        open_seconds: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        most: int = MOST_KEPT,
    ) -> None:
        self._limit = failures
        self._open_seconds = open_seconds
        self._clock = clock
        self._most = most
        # The one that changed longest ago comes first.
        self._circuits: dict[CircuitKey, _Circuit] = {}

    @contextmanager
    def call(
        self, workspace_id: uuid.UUID, binding: ModelBinding, attempt_timeout_seconds: float
    ) -> Iterator[None]:
        """Around one call. Raises `circuit_open` instead of letting it start.

        Only errors that say the provider is unwell count. An answer sets the count back. Anything
        else, such as a refused request or a run that was stopped, says nothing either way.
        """
        key = CircuitKey(
            workspace_id,
            binding.provider,
            binding.base_url,
            binding.credential,
            binding.model,
            attempt_timeout_seconds,
        )
        trial = self._admit(key)
        try:
            yield
        except ProviderError as error:
            if not error.unwell:
                raise
            left = self._failed(key, trial)
            if left is None:
                raise
            # The next attempt would only be refused.
            raise ProviderError(
                error.kind,
                f"{error.message} {key.model} has failed several times in a row, so it is not "
                f"called again for {_seconds(left)}.",
                final=True,
            ) from None
        else:
            self._answered(key, trial)
        finally:
            if trial is not None:
                trial.trying = False

    def _admit(self, key: CircuitKey) -> _Circuit | None:
        """Let a call start, or refuse it. Returns the circuit when this call is its trial."""
        circuit = self._circuits.get(key)
        if circuit is None or circuit.open_until is None:
            return None
        left = circuit.open_until - self._clock()
        if left <= 0 and not circuit.trying:
            circuit.trying = True
            return circuit
        when = (
            f"It can be tried again in {_seconds(left)}."
            if left > 0
            else "Another call is trying it now."
        )
        raise ProviderError(
            FailureKind.circuit_open,
            f"{key.model} was not called, because it failed several times in a row. {when}",
        )

    def _failed(self, key: CircuitKey, trial: _Circuit | None) -> float | None:
        """Count a failure. Returns how many seconds the circuit stays open, if it is."""
        circuit = self._circuits.pop(key, None) or _Circuit()
        self._circuits[key] = circuit
        if len(self._circuits) > self._most:
            del self._circuits[next(iter(self._circuits))]
        now = self._clock()
        if circuit.open_until is None or circuit is trial:
            circuit.failures += 1
            if circuit is trial or circuit.failures >= self._limit:
                circuit.open_until = now + self._open_seconds
        # A call from before it opened changes nothing, but has to know.
        return None if circuit.open_until is None else max(0, circuit.open_until - now)

    def _answered(self, key: CircuitKey, trial: _Circuit | None) -> None:
        circuit = self._circuits.get(key)
        # A late answer to a call from before it opened does not close it. Only the trial does.
        if circuit is not None and (circuit.open_until is None or circuit is trial):
            del self._circuits[key]


def _seconds(left: float) -> str:
    whole = max(1, math.ceil(round(left, 3)))  # 30.000000004 is 30
    return f"{whole} second{'' if whole == 1 else 's'}"
