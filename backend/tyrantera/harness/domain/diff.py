from enum import StrEnum
from typing import Any

from pydantic import BaseModel

from tyrantera.harness.domain.config import Module

# Lists whose entries have a natural key are compared by that key, so reordering or inserting an
# entry does not show up as a change to every later one.
_LIST_KEYS = {
    "instructions.variables": "name",
    "instructions.conditional": "id",
    "instructions.fragments": "name",
    "context.sources": "kind",
    "models.bindings": "id",
    "models.categories": "name",
    "tools.items": "name",
    "guardrails.policies": "id",
}


class ChangeKind(StrEnum):
    added = "added"
    removed = "removed"
    changed = "changed"
    reordered = "reordered"


class Change(BaseModel):
    module: Module
    path: str
    kind: ChangeKind
    before: Any = None
    after: Any = None


def diff(before: dict[str, Any], after: dict[str, Any]) -> list[Change]:
    changes: list[Change] = []
    for module in Module:
        _walk(module, module.value, before[module], after[module], changes)
    return changes


def _keyed(path: str, items: list[Any]) -> dict[str, Any] | None:
    field = _LIST_KEYS.get(path)
    if field is None:
        return None
    keyed = {item[field]: item for item in items}
    # Drafts may hold duplicate keys; fall back to a whole-list comparison.
    return keyed if len(keyed) == len(items) else None


def _walk(module: Module, path: str, before: Any, after: Any, out: list[Change]) -> None:
    if before == after:
        return
    if isinstance(before, dict) and isinstance(after, dict):
        for key in [*before, *(k for k in after if k not in before)]:
            child = f"{path}.{key}"
            if key not in after:
                out.append(
                    Change(module=module, path=child, kind=ChangeKind.removed, before=before[key])
                )
            elif key not in before:
                out.append(
                    Change(module=module, path=child, kind=ChangeKind.added, after=after[key])
                )
            else:
                _walk(module, child, before[key], after[key], out)
        return
    if isinstance(before, list) and isinstance(after, list):
        old, new = _keyed(path, before), _keyed(path, after)
        if old is not None and new is not None:
            for key in [*old, *(k for k in new if k not in old)]:
                child = f"{path}[{key}]"
                if key not in new:
                    out.append(
                        Change(module=module, path=child, kind=ChangeKind.removed, before=old[key])
                    )
                elif key not in old:
                    out.append(
                        Change(module=module, path=child, kind=ChangeKind.added, after=new[key])
                    )
                else:
                    _walk(module, child, old[key], new[key], out)
            shared_old = [k for k in old if k in new]
            shared_new = [k for k in new if k in old]
            if shared_old != shared_new:
                out.append(
                    Change(
                        module=module,
                        path=path,
                        kind=ChangeKind.reordered,
                        before=shared_old,
                        after=shared_new,
                    )
                )
            return
    out.append(
        Change(module=module, path=path, kind=ChangeKind.changed, before=before, after=after)
    )
