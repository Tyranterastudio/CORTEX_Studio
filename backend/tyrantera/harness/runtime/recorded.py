"""What a run was asked, kept so that it can be asked again.

A value that is not stored as it was given is named apart from the others. So whoever runs it again
enters that value anew, and what is left of it is never sent as if it were the value.
"""

from collections.abc import Mapping, Sequence
from typing import Literal

from pydantic import BaseModel, Field, JsonValue

from tyrantera.core.db import storable
from tyrantera.harness.domain.config import HarnessConfig, JsonObject
from tyrantera.harness.runtime.prepare import Turn


class Withheld(BaseModel):
    name: str
    why: Literal["sensitive", "altered"] = Field(
        description="`sensitive` is never stored. `altered` lost some of its text before it was "
        "stored, mostly to a policy that redacts."
    )
    left: JsonValue = Field(description="What is left of an altered value. Never the value.")


class RecordedTurn(BaseModel):
    role: Literal["user", "assistant"]
    text: str
    altered: bool = Field(description="It lost some of its text before it was stored.")


class RecordedRequest(BaseModel):
    model: str | None = Field(
        description="The id of the one model a person picked. Null when the revision chose."
    )
    values: JsonObject = Field(description="Only those stored exactly as they were given.")
    withheld: list[Withheld] = Field(description="Given too, but not stored as they were.")
    history: list[RecordedTurn]


def record_request(
    config: HarnessConfig,
    values: Mapping[str, JsonValue],
    history: Sequence[Turn],
    screened_values: Mapping[str, JsonValue],
    screened_history: Sequence[Turn],
    *,
    model: str | None = None,
) -> RecordedRequest:
    """`values` and `history` are as they were given, the others as the policies left them."""
    sensitive = {v.name for v in config.instructions.variables if v.sensitive}
    out = RecordedRequest(model=model, values={}, withheld=[], history=[])
    for name, given in values.items():
        # A run takes the transcript from its history and ignores this one.
        if name == "conversation_history":
            continue
        if name in sensitive:
            out.withheld.append(Withheld(name=name, why="sensitive", left=None))
        elif (left := _storable(screened_values[name])) != given:
            out.withheld.append(Withheld(name=name, why="altered", left=left))
        else:
            out.values[name] = given
    for turn, screened in zip(history, screened_history, strict=True):
        text = storable(screened.text)
        out.history.append(RecordedTurn(role=turn.role, text=text, altered=text != turn.text))
    return out


def _storable(value: JsonValue) -> JsonValue:
    if isinstance(value, str):
        return storable(value)
    if isinstance(value, dict):
        return {storable(k): _storable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_storable(v) for v in value]
    return value
