"""Chooses the cheapest model that a request fits, from list prices."""

from datetime import UTC, date, datetime

from tyrantera.harness.domain.budget import (
    call_cost,
    input_room,
    output_tokens,
    tokens_for,
)
from tyrantera.harness.domain.config import HarnessConfig, ModelBinding, Provider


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
    left_out: list[str] = []
    for binding in config.models.bindings:
        name = f"{binding.id} ({binding.model})"
        tokens = tokens_for(config, binding, estimated_tokens)
        room = input_room(config, binding)
        if tokens > room:
            left_out.append(f"{name}, which may get {room:,} input tokens and needs {tokens:,}")
            continue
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
    reason = f"{first}. In order: {'; '.join(said for _, said in fits)}"
    if left_out:
        reason += f". Left out: {'; '.join(left_out)}"
    return [binding for binding, _ in fits], reason
