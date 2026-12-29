import re
from collections.abc import Iterator

# Built-in names the context assembler supplies. Authors may use them without declaring them.
BUILTIN_VARIABLES = frozenset({"user_message", "conversation_history", "retrieved_context"})

_MAX_PLACEHOLDER = 200
_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
# {{> refund-policy }} puts a fragment in. Its name may have hyphens, which a variable's may not.
_FRAGMENT = re.compile(r"^>\s*([a-z][a-z0-9_-]{0,63})$")


def _placeholders(text: str) -> Iterator[tuple[int, int, str]]:
    """Yield the start, end and inside of each {{…}}.

    It looks from the end of one for its start, so that text full of open braces is no slower.
    """
    done, end = 0, text.find("}}")
    while end >= 0:
        start = text.find("{{", max(done, end - _MAX_PLACEHOLDER - 2), end)
        if start >= 0:
            done = end + 2
            yield start, done, text[start + 2 : end].strip()
        end = text.find("}}", max(done, end + 1))


def placeholders(text: str) -> tuple[set[str], list[str]]:
    """Return the valid variable names used in `text`, and the raw text of malformed ones."""
    names: set[str] = set()
    malformed: list[str] = []
    for start, end, name in _placeholders(text):
        if _NAME.match(name):
            names.add(name)
        elif not _FRAGMENT.match(name):
            malformed.append(text[start:end][:80])
    return names, malformed


def fragment_uses(text: str) -> list[str]:
    """Names of the fragments that `text` puts in, once for each place."""
    found = (_FRAGMENT.match(inside) for _, _, inside in _placeholders(text))
    return [match.group(1) for match in found if match]


def split_fragments(text: str) -> Iterator[tuple[str, str | None]]:
    """Yield `text` in order as (raw text, fragment name). Everything else has no name."""
    done = 0
    for start, end, inside in _placeholders(text):
        use = _FRAGMENT.match(inside)
        if not use:
            continue
        if start > done:
            yield text[done:start], None
        yield text[start:end], use.group(1)
        done = end
    if done < len(text):
        yield text[done:], None


def split(text: str) -> Iterator[tuple[str, str | None]]:
    """Yield `text` in order as (raw text, variable name). Plain text has no name."""
    done = 0
    for start, end, name in _placeholders(text):
        if not _NAME.match(name):
            continue
        if start > done:
            yield text[done:start], None
        yield text[start:end], name
        done = end
    if done < len(text):
        yield text[done:], None


# Tool addresses use single braces, as OpenAPI does: https://api.example.com/orders/{order_id}
_PATH_PARAMETER = re.compile(r"\{([a-z][a-z0-9_]{0,63})\}", re.IGNORECASE)


def path_parameters(url: str) -> list[str]:
    """Argument names an address needs, in order, each once."""
    return list(dict.fromkeys(_PATH_PARAMETER.findall(url)))
