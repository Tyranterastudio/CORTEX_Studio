import re

# Built-in names the context assembler supplies. Authors may use them without declaring them.
BUILTIN_VARIABLES = frozenset({"user_message", "conversation_history", "retrieved_context"})

_PLACEHOLDER = re.compile(r"\{\{(.*?)\}\}", re.DOTALL)
_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


def placeholders(text: str) -> tuple[set[str], list[str]]:
    """Return the valid variable names used in `text`, and the raw text of malformed ones."""
    names: set[str] = set()
    malformed: list[str] = []
    for match in _PLACEHOLDER.finditer(text):
        name = match.group(1).strip()
        if _NAME.match(name):
            names.add(name)
        else:
            malformed.append(match.group(0)[:80])
    return names, malformed
