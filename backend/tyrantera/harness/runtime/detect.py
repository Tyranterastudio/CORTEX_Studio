"""Finds specific text by its shape.

This runs on text that a stranger or a model wrote, and a search keeps every other thread waiting
until it finds something. So the time has to grow with the length of the text only, whatever is in
it. Shapes are a filter, not proof: spelling an address out in words gets past them.
"""

import ipaddress
import re
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from functools import partial
from itertools import accumulate

from tyrantera.harness.domain.config import Guardrail, PersonalData


@dataclass(frozen=True)
class Found:
    start: int
    end: int
    label: str


Detector = Callable[[str], Iterator[Found]]

_MAX_LOCAL = 64
_LOCAL = re.compile(r"[\w.+-]+")
_DOMAIN = re.compile(r"@[\w-]{1,63}(?:\.[\w-]{1,63}){1,8}")
_DIGIT_GROUPS = re.compile(r"\d+(?:[ -]\d+)*")
_PHONE = re.compile(r"(?<![\w.+-])(?:\+|\(|\d)[\d ().-]{6,20}\d(?!\w)")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_ADDRESS = re.compile(r"(?<![\w.:])[0-9a-fA-F:.]{3,45}(?![\w:])")
_SECRETS = re.compile(
    r"""
    (?=[-AgnxrsaCcPp])(?:  # Only a faster no: how each of these can begin.
    -----BEGIN\ [A-Z ]{0,30}PRIVATE\ KEY-----(?:[^-]|-(?!----))*+(?:-----END[A-Z ]{0,40}-----)?
    | \b(?:AKIA|ASIA)[0-9A-Z]{16}\b
    | \bgh[pousr]_[0-9A-Za-z]{36,255}
    | \bgithub_pat_[0-9A-Za-z_]{22,255}
    | \bglpat-[\w-]{20,255}
    | \bnpm_[0-9A-Za-z]{36}\b
    | \bxox[abeoprs]-[0-9A-Za-z-]{10,255}
    | \bAIza[\w-]{35}
    | \b[rs]k_(?:live|test)_[0-9A-Za-z]{16,255}
    | \bsk-[\w-]{20,255}
    | (?i:\b(?:api[_-]?key|access[_-]?token|client[_-]?secret|passw(?:or)?d)
        ["']?\ {0,3}[:=]\ {0,3}["']?)[^\s"',;]{8,255}
    )
    """,
    re.VERBOSE,
)
# A JSON web token: eyJ….eyJ….… The first part is found from its end. Trying every eyJ instead takes
# seconds on text that is full of them.
_TOKEN = re.compile(r"(?<![\w-])[\w-]{13,}+\.(?=eyJ[\w-]{10,4000}+\.(?P<signature>[\w-]{10,4000}))")
_TOKEN_START = re.compile(r"\beyJ")


def _emails(text: str) -> Iterator[Found]:
    done = 0
    for domain in _DOMAIN.finditer(text):
        at = domain.start()
        # Backwards from the @, so that text without one costs nothing.
        local = _LOCAL.match(text[max(done, at - _MAX_LOCAL) : at][::-1])
        if local:
            done = domain.end()
            yield Found(at - local.end(), done, "email address")


def _cards(text: str) -> Iterator[Found]:
    for run in _DIGIT_GROUPS.finditer(text):
        groups = list(re.finditer(r"\d+", run.group()))
        index = 0
        while index < len(groups):
            if groups[index].group()[0] not in "23456":
                index += 1
                continue
            size = 0
            for last in range(index, len(groups)):
                size += len(groups[last].group())
                if size > 19:
                    index += 1
                    break
                digits = "".join(g.group() for g in groups[index : last + 1])
                if size >= 13 and _luhn(digits):
                    offset = run.start()
                    yield Found(
                        offset + groups[index].start(), offset + groups[last].end(), "card number"
                    )
                    index = last + 1
                    break
            else:
                index += 1


def _luhn(digits: str) -> bool:
    doubled = (int(d) * (1 + i % 2) for i, d in enumerate(reversed(digits)))
    return sum(d - 9 if d > 9 else d for d in doubled) % 10 == 0


def _phones(text: str) -> Iterator[Found]:
    for match in _PHONE.finditer(text):
        value = match.group()
        count = sum(c.isdigit() for c in value)
        fewest = 8 if value[0] == "+" else 10
        if fewest <= count <= 15 and not _DATE.match(value) and not _is_address(value):
            yield Found(*match.span(), "phone number")


def _addresses(text: str) -> Iterator[Found]:
    for match in _ADDRESS.finditer(text):
        value = match.group().rstrip(".")
        if _is_address(value):
            yield Found(match.start(), match.start() + len(value), "IP address")


def _is_address(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


def _secrets(text: str) -> Iterator[Found]:
    """Both kinds in the order of the text. What starts inside an earlier one is part of it."""
    others, tokens = _SECRETS.finditer(text), _TOKEN.finditer(text)
    other, token, done = next(others, None), next(tokens, None), 0
    while other or token:
        start = _token_start(token, text, done) if token else None
        if token and start is None:
            token = next(tokens, None)
        elif token and start is not None and (other is None or start < other.start()):
            done = token.end("signature")
            yield Found(start, done, "secret")
            if other and other.start() < done:
                others = _SECRETS.finditer(text, done)
                other = next(others, None)
        elif other:
            done = other.end()
            yield Found(*other.span(), "secret")
            other = next(others, None)


def _token_start(token: re.Match[str], text: str, done: int) -> int | None:
    dot = token.end() - 1
    start = _TOKEN_START.search(text, max(done, token.start(), dot - 4003), dot - 10)
    return start.start() if start else None


@dataclass
class _Terms:
    """Terms by their characters, so that a beginning that many of them share is tried once."""

    written: set[str] = field(default_factory=set)
    then: dict[str, "_Terms"] = field(default_factory=dict)
    ends: bool = False

    def add(self, term: str) -> None:
        at = self
        for char in term:
            # Characters that the pattern takes for the same one have to share a place here.
            at = at.then.setdefault("i" if char in "ıİ" else char.casefold(), _Terms())
            at.written.add(char)
        at.ends = True

    def pattern(self) -> str:
        """The longest term is tried first, so "red fox" is not found as just "red"."""
        here = ""
        if self.written:
            written = re.escape("".join(sorted(self.written)))
            here = r"\s+" if " " in self.written else f"[{written}]"
        choices = [then.pattern() for then in self.then.values()]
        if self.ends:
            choices.append(r"(?!\w)")
        return here + (choices[0] if len(choices) == 1 else f"(?:{'|'.join(choices)})")


def _terms(pattern: re.Pattern[str], text: str) -> Iterator[Found]:
    for match in pattern.finditer(text):
        yield Found(*match.span(), "prohibited phrase")


_PERSONAL: dict[PersonalData, Detector] = {
    PersonalData.email: _emails,
    PersonalData.payment_card: _cards,
    PersonalData.phone: _phones,
    PersonalData.ip_address: _addresses,
}


def detectors(policy: Guardrail) -> list[Detector]:
    match policy.kind:
        case "personal_information":
            wanted = policy.settings.personal_data or list(PersonalData)
            return [find for kind, find in _PERSONAL.items() if kind in wanted]
        case "secret_leakage":
            return [_secrets]
        case "prohibited_content":
            terms = _Terms()
            for words in map(str.split, policy.settings.terms):
                if words:
                    terms.add(" ".join(words))
            if not terms.then:
                return []
            return [partial(_terms, re.compile(rf"(?<!\w){terms.pattern()}", re.IGNORECASE))]
        case _:
            raise ValueError(f"{policy.kind} does not look for specific text")


def find(text: str, wanted: Sequence[Detector]) -> list[Found]:
    """What is there, in order and without overlaps. An earlier detector wins a tie."""
    found = sorted((f for detect in wanted for f in detect(text)), key=lambda f: f.start)
    ends = [0, *accumulate((f.end for f in found), max)]
    return [f for f, reached in zip(found, ends, strict=False) if f.start >= reached]


def redact(text: str, found: Sequence[Found]) -> str:
    parts, at = [], 0
    for f in found:
        parts += [text[at : f.start], f"[{f.label} removed]"]
        at = f.end
    return "".join([*parts, text[at:]])


def citations(text: str) -> int:
    """How many different sources are cited, as [1] or as a link."""
    numbered = set(re.findall(r"\[\d{1,3}\]", text))
    links = set(re.findall(r"https?://[^\s<>()\[\]\"']{1,2000}", text))
    return max(len(numbered), len(links))
