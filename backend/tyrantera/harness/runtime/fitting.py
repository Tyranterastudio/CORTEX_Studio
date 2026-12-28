"""Rewrites a JSON Schema into the part of the language that a provider can hold a model to."""

from collections.abc import Collection
from typing import Any

from tyrantera.harness.domain.config import JsonObject

# These say nothing about what is valid.
_NOTES = frozenset({"$schema", "$id", "$comment", "title", "examples", "default"})
# Leaving one of these out allows more than the schema does, and the engine still checks it.
_LIMITS = frozenset(
    {
        *("minLength", "maxLength", "format", "minimum", "maximum", "exclusiveMinimum"),
        *("exclusiveMaximum", "multipleOf", "minItems", "maxItems", "uniqueItems"),
        *("minProperties", "maxProperties"),
    }
)


def fit(schema: JsonObject, keywords: Collection[str], *, all_required: bool) -> JsonObject | None:
    """The schema with only these keywords, or None when that would change its meaning.

    With `all_required`, the provider has no optional properties and wants objects closed.
    """
    if schema.get("type") != "object":
        return None
    try:
        return _fitted(schema, frozenset(keywords), all_required=all_required)
    except _DoesNotFit:
        return None


class _DoesNotFit(Exception):
    pass


def _fitted(node: Any, keywords: frozenset[str], *, all_required: bool) -> JsonObject:
    if not isinstance(node, dict):
        raise _DoesNotFit
    out: JsonObject = {}
    for key, value in node.items():
        if key in _NOTES or (key in _LIMITS and key not in keywords):
            continue
        if key == "const" and key not in keywords and "enum" in keywords:
            out["enum"] = [value]
        elif key not in keywords:
            raise _DoesNotFit
        elif key in ("properties", "$defs"):
            if not isinstance(value, dict):
                raise _DoesNotFit
            out[key] = {
                name: _fitted(child, keywords, all_required=all_required)
                for name, child in value.items()
            }
        elif key in ("anyOf", "oneOf", "prefixItems"):
            if not isinstance(value, list):
                raise _DoesNotFit
            out[key] = [_fitted(child, keywords, all_required=all_required) for child in value]
        elif key == "items" or (key == "additionalProperties" and isinstance(value, dict)):
            out[key] = _fitted(value, keywords, all_required=all_required)
        elif key == "$ref" and not (isinstance(value, str) and value.startswith("#/$defs/")):
            raise _DoesNotFit
        else:
            out[key] = value
    kind = node.get("type")
    if kind == "object" or (isinstance(kind, list) and "object" in kind):
        properties = node.get("properties")
        required = node.get("required")
        if not isinstance(properties, dict):
            # Keys that are not known beforehand would always come back empty.
            raise _DoesNotFit
        if all_required:
            if set(required if isinstance(required, list) else []) != set(properties):
                raise _DoesNotFit
            if isinstance(node.get("additionalProperties"), dict):
                raise _DoesNotFit
            out["additionalProperties"] = False
    return out
