import re
from collections.abc import Iterator

# Built-in names the context assembler supplies. Authors may use them without declaring them.
BUILTIN_VARIABLES = frozenset({"user_message", "conversation_history", "retrieved_context"})

# The length bound keeps matching linear on text full of unclosed braces.
_PLACEHOLDER = re.compile(r"\{\{(.{0,200}?)\}\}", re.DOTALL)
_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
# {{> refund-policy }} puts a fragment in. Its name may have hyphens, which a variable's may not.
_FRAGMENT = re.compile(r"^>\s*([a-z][a-z0-9_-]{0,63})$")


def placeholders(text: str) -> tuple[set[str], list[str]]:
    """Return the valid variable names used in `text`, and the raw text of malformed ones."""
    names: set[str] = set()
    malformed: list[str] = []
    for match in _PLACEHOLDER.finditer(text):
        name = match.group(1).strip()
        if _NAME.match(name):
            names.add(name)
        elif not _FRAGMENT.match(name):
            malformed.append(match.group(0)[:80])
    return names, malformed


def fragment_uses(text: str) -> list[str]:
    """Names of the fragments that `text` puts in, once for each place."""
    found = (_FRAGMENT.match(m.group(1).strip()) for m in _PLACEHOLDER.finditer(text))
    return [match.group(1) for match in found if match]


def split_fragments(text: str) -> Iterator[tuple[str, str | None]]:
    """Yield `text` in order as (raw text, fragment name). Everything else has no name."""
    end = 0
    for match in _PLACEHOLDER.finditer(text):
        use = _FRAGMENT.match(match.group(1).strip())
        if not use:
            continue
        if match.start() > end:
            yield text[end : match.start()], None
        yield match.group(0), use.group(1)
        end = match.end()
    if end < len(text):
        yield text[end:], None


def split(text: str) -> Iterator[tuple[str, str | None]]:
    """Yield `text` in order as (raw text, variable name). Plain text has no name."""
    end = 0
    for match in _PLACEHOLDER.finditer(text):
        name = match.group(1).strip()
        if not _NAME.match(name):
            continue
        if match.start() > end:
            yield text[end : match.start()], None
        yield match.group(0), name
        end = match.end()
    if end < len(text):
        yield text[end:], None


# Tool addresses use single braces, as OpenAPI does: https://api.example.com/orders/{order_id}
_PATH_PARAMETER = re.compile(r"\{([a-z][a-z0-9_]{0,63})\}", re.IGNORECASE)


def path_parameters(url: str) -> list[str]:
    """Argument names an address needs, in order, each once."""
    return list(dict.fromkeys(_PATH_PARAMETER.findall(url)))
