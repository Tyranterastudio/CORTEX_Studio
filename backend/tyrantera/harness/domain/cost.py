"""Orders the models that a request fits: by list price, or by the time they took before."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from statistics import median

from tyrantera.harness.domain.budget import (
    call_cost,
    input_room,
    output_tokens,
    tokens_for,
)
from tyrantera.harness.domain.config import HarnessConfig, ModelBinding, Provider

# Fewer than this say too little, as one answer can be long or have to wait for a model to load.
ENOUGH = 3


@dataclass(frozen=True)
class Pace:
    """How long a model took to answer earlier requests, and whether it failed a moment ago."""

    seconds: tuple[float, ...] = ()
    failing: bool = False


def _fitting(
    config: HarnessConfig, estimated_tokens: int
) -> tuple[list[tuple[ModelBinding, int]], list[str]]:
    """The models this request fits, with its size in their tokens, and in words the others."""
    fits: list[tuple[ModelBinding, int]] = []
    left_out: list[str] = []
    for binding in config.models.bindings:
        tokens = tokens_for(config, binding, estimated_tokens)
        room = input_room(config, binding)
        if tokens > room:
            left_out.append(
                f"{_name(binding)}, which may get {room:,} input tokens and needs {tokens:,}"
            )
        else:
            fits.append((binding, tokens))
    return fits, left_out


def _name(binding: ModelBinding) -> str:
    return f"{binding.id} ({binding.model})"


def fastest(
    config: HarnessConfig, estimated_tokens: int, paces: Mapping[str, Pace]
) -> tuple[list[ModelBinding], str]:
    """The models this request fits, fastest first, and why in words. `paces` is by binding id.

    A model's time is the median of its measurements. One with fewer than `ENOUGH` goes before all
    others, so that it gets measured: the first of them as listed, and the rest only after the
    models with a time. One that failed a moment ago comes last.
    """
    fits, left_out = _fitting(config, estimated_tokens)
    timed: list[tuple[float, ModelBinding, str]] = []
    unknown: list[tuple[ModelBinding, str]] = []
    failing: list[tuple[ModelBinding, str]] = []
    for binding, _ in fits:
        pace = paces.get(binding.id, Pace())
        count = len(pace.seconds)
        said = f"{_name(binding)}, measured {count} of the {ENOUGH} times needed"
        if count >= ENOUGH:
            middle = median(pace.seconds)
            said = f"{_name(binding)} at {middle:.2f} seconds, the median of {count} measurements"
        if pace.failing:
            failing.append((binding, f"{said}, last because it failed a moment ago"))
        elif count >= ENOUGH:
            timed.append((middle, binding, said))
        else:
            unknown.append((binding, said))
    # Sorting keeps the order of those that took as long.
    timed.sort(key=lambda item: item[0])
    known = [(binding, said) for _, binding, said in timed]
    order = [*unknown[:1], *known, *unknown[1:], *failing]
    if unknown:
        first = "not measured often enough yet, so it goes first"
    elif timed:
        first = "the fastest that fits"
    else:
        first = "all that fit failed a moment ago, so the first of them"
    return [binding for binding, _ in order], _reason(first, [s for _, s in order], left_out)


def _reason(first: str, order: list[str], left_out: list[str]) -> str:
    reason = f"{first}. In order: {'; '.join(order)}"
    if left_out:
        reason += f". Left out: {'; '.join(left_out)}"
    return reason


def cheapest(
    config: HarnessConfig, estimated_tokens: int, *, on: date | None = None
) -> tuple[list[ModelBinding], str]:
    """The models this request fits, cheapest first, and why in words.

    Each is priced for this input and all the output it may write. The same request gives the same
    order until a list price changes. A model without a known price comes after those with one, in
    the order listed. The registry does not say which models take tools or schemas, so that is not
    part of the choice.
    """
    on = on or datetime.now(UTC).date()
    priced: list[tuple[float, ModelBinding, str]] = []
    unpriced: list[tuple[ModelBinding, str]] = []
    fitting, left_out = _fitting(config, estimated_tokens)
    for binding, tokens in fitting:
        name = _name(binding)
        cost = call_cost(binding, tokens, output_tokens(config, binding), on=on)
        if cost is None:
            unpriced.append((binding, f"{name}, whose price is not known"))
        elif binding.provider == Provider.ollama:
            priced.append((cost, binding, f"{name} at $0, as it runs on your own machine"))
        else:
            priced.append((cost, binding, f"{name} at up to ${cost:.6f}"))
    # Sorting keeps the order of those that cost the same.
    priced.sort(key=lambda item: item[0])
    fits = [(binding, said) for _, binding, said in priced] + unpriced
    first = "the cheapest that fits" if priced else "no price is known, so the first that fits"
    return [binding for binding, _ in fits], _reason(first, [said for _, said in fits], left_out)
