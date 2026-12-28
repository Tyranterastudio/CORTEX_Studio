"""JSON Schema as this product reads it: one draft, and no keyword that can stall the server."""

from collections.abc import Callable, Iterator, Mapping
from typing import Any

from jsonschema import Draft202012Validator, validators
from jsonschema.exceptions import ValidationError

Keyword = Callable[[Any, Any, Any, Any], Iterator[ValidationError] | None]


def _key(value: Any) -> Any:
    """Equal for values that JSON Schema calls equal. 1 is 1.0, and is not true."""
    if isinstance(value, bool):
        return bool, value
    if isinstance(value, dict):
        return dict, frozenset((k, _key(v)) for k, v in value.items())
    if isinstance(value, list):
        return list, tuple(map(_key, value))
    return value


def _unique(validator: Any, wanted: Any, value: Any, _: Any) -> Iterator[ValidationError]:
    # The library compares every pair, which takes minutes for a list that fits in one request.
    if wanted and validator.is_type(value, "array") and len({_key(v) for v in value}) < len(value):
        yield ValidationError("has the same item more than once")


def extended(keywords: Mapping[str, Keyword]) -> Any:
    """A validator whose keywords are replaced everywhere in a schema."""
    made: Any = validators.extend(Draft202012Validator, keywords)  # type: ignore[no-untyped-call]
    evolve = made.evolve

    def stay(self: Any, **changes: Any) -> Any:
        # A nested `$schema` would switch to the library's own validator and its keywords.
        schema = changes.get("schema", self.schema)
        if isinstance(schema, dict) and "$schema" in schema:
            changes["schema"] = {k: v for k, v in schema.items() if k != "$schema"}
        return evolve(self, **changes)

    made.evolve = stay
    return made


KEYWORDS: Mapping[str, Keyword] = {**Draft202012Validator.VALIDATORS, "uniqueItems": _unique}
_META = extended(KEYWORDS)(Draft202012Validator.META_SCHEMA)


def schema_error(schema: Mapping[str, Any]) -> ValidationError | None:
    """The first thing that makes this not a JSON Schema."""
    return next(_META.iter_errors(schema), None)
