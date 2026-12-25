"""Decides what each context source contributes to a request, and what is cut to make it fit.

The Studio's preview and the Phase 3 runtime share this. Sizes are estimates; see `budget.py`.
"""

import math
from collections.abc import Mapping, Sequence
from enum import StrEnum

from pydantic import BaseModel, Field

from tyrantera.harness.domain.budget import characters_per_token, estimate
from tyrantera.harness.domain.config import ContextSource, ContextSourceKind, HarnessConfig
from tyrantera.harness.domain.prompt import Section, render


class SourceStatus(StrEnum):
    included = "included"
    trimmed = "trimmed"
    dropped = "dropped"
    refused = "refused"
    empty = "empty"


class AssembledSource(BaseModel):
    kind: ContextSourceKind
    status: SourceStatus
    kept: list[str | None] = Field(
        description="What is left of each item, in the order given. Null when it was dropped."
    )
    given_tokens: int
    kept_tokens: int


class AssembledContext(BaseModel):
    sources: list[AssembledSource] = Field(description="Sources that are on, in assembly order.")
    available_tokens: int = Field(
        description="Room for sources after instructions, tool definitions and the output schema."
    )
    kept_tokens: int
    refused: bool = Field(description="A source that may not be cut does not fit.")


class _Fitted:
    def __init__(self, source: ContextSource, items: Sequence[str], per_token: float) -> None:
        self.source = source
        self.items = items
        self.per_token = per_token
        self.kept: list[str | None] = list(items)
        self.refused = False
        self.given = self.tokens

    @property
    def tokens(self) -> int:
        return sum(self._size(text) for text in self.kept if text is not None)

    def _size(self, text: str) -> int:
        return math.ceil(len(text) / self.per_token)

    def shrink(self, limit: int) -> None:
        """Cut to at most `limit` tokens, in the way the source asks for."""
        if self.tokens <= limit:
            return
        mode = self.source.truncation
        if mode == "reject":
            self.refused = True
            return
        order = list(range(len(self.items)))
        if mode == "drop_oldest":
            order.reverse()
        kept: list[str | None] = [None] * len(self.items)
        left = limit
        for index in order:
            text = self.kept[index]
            if text is None:
                continue
            size = self._size(text)
            if size > left:
                if mode == "truncate_end":
                    kept[index] = text[: math.floor(left * self.per_token)] or None
                # Later items are dropped too, so what is left has no gap in it.
                break
            kept[index] = text
            left -= size
        self.kept = kept

    def result(self) -> AssembledSource:
        if self.refused:
            status = SourceStatus.refused
        elif not self.items:
            status = SourceStatus.empty
        elif all(text is None for text in self.kept):
            status = SourceStatus.dropped
        elif self.kept != list(self.items):
            status = SourceStatus.trimmed
        else:
            status = SourceStatus.included
        return AssembledSource(
            kind=self.source.kind,
            status=status,
            kept=self.kept,
            given_tokens=self.given,
            kept_tokens=self.tokens,
        )


def assemble(
    config: HarnessConfig,
    contents: Mapping[ContextSourceKind, Sequence[str]],
    *,
    fixed: Sequence[Section] | None = None,
) -> AssembledContext:
    """Fit each source's items, oldest first, into its own cap and then the harness's room.

    When the total is too large, the source with the lowest priority is cut first. Between equal
    priorities, the one listed last is. `fixed` is the rendered prompt without the sources. When
    it is not known yet, every conditional instruction is allowed for.
    """
    per_token = characters_per_token(config)
    prompt = render(config, {}, every_condition=True) if fixed is None else fixed
    available = max(0, estimate(config, prompt).remaining)
    fitted = [
        _Fitted(source, contents.get(source.kind, ()), per_token)
        for source in config.context.sources
        if source.enabled
    ]
    for source in fitted:
        if source.source.max_tokens is not None:
            source.shrink(source.source.max_tokens)

    for source in sorted(reversed(fitted), key=lambda f: f.source.priority):
        excess = sum(f.tokens for f in fitted) - available
        if excess <= 0:
            break
        source.shrink(max(0, source.tokens - excess))
    return AssembledContext(
        sources=[f.result() for f in fitted],
        available_tokens=available,
        kept_tokens=sum(f.tokens for f in fitted),
        refused=any(f.refused for f in fitted),
    )
