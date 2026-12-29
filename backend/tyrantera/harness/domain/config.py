"""The canonical harness configuration, schema version 2.

This is the contract every other part of the Studio builds on: the Builder edits it, revisions
store it, and the runtime will execute it. It is strict (unknown keys are rejected) and fully
defaulted, so `HarnessConfig()` is a valid empty draft.

Structural rules live here. Rules that span fields or modules live in `validation.py`, because a
draft is allowed to be saved while it is still incomplete.

Changing the shape: add a new `schema_version`, and an upgrade step in `load_config`.
"""

import json
from collections.abc import Iterator
from enum import StrEnum
from typing import Annotated, Any, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    model_validator,
)

from tyrantera.harness.domain.template import fragment_uses

CURRENT_SCHEMA_VERSION = 2

Identifier = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{0,63}$")]
Text = Annotated[str, StringConstraints(max_length=100_000)]
ShortText = Annotated[str, StringConstraints(max_length=2_000)]
Effort = Literal["low", "medium", "high", "xhigh", "max"]
StopSequence = Annotated[str, StringConstraints(min_length=1, max_length=200)]


# Pydantic reads 255 levels on Linux and 99 on Windows. Staying under both means that what one
# server saved, every other can open. Nobody writes this by hand.
_MAX_DEPTH = 80


def _usable[T](value: T) -> T:
    """Refuse lone surrogates, which parse as JSON but can be neither stored nor sent."""
    level: list[Any] = [value]
    for _ in range(_MAX_DEPTH):
        level = [
            child
            for item in level
            if isinstance(item, dict | list)
            for child in (item.values() if isinstance(item, dict) else item)
        ]
    if level:
        raise ValueError(f"is nested more than {_MAX_DEPTH} levels deep")
    try:
        json.dumps(value, ensure_ascii=False).encode()
    except UnicodeEncodeError:
        raise ValueError("contains text that is not valid Unicode") from None
    return value


Json = Annotated[JsonValue, AfterValidator(_usable)]
JsonObject = Annotated[dict[str, JsonValue], AfterValidator(_usable)]


class Strict(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        allow_inf_nan=False,
        # Responses always carry every field, and the generated client types should say so.
        json_schema_serialization_defaults_required=True,
    )


class Module(StrEnum):
    instructions = "instructions"
    behaviour = "behaviour"
    context = "context"
    models = "models"
    tools = "tools"
    output = "output"
    guardrails = "guardrails"
    reliability = "reliability"
    limits = "limits"
    evaluation = "evaluation"
    observability = "observability"


class Condition(Strict):
    """A test on one variable. A variable without a value never matches; see `condition.py`."""

    variable: Identifier
    operator: Literal["equals", "not_equals", "in", "greater_than", "less_than"]
    value: Json


# Instructions


class VariableSource(StrEnum):
    request = "request"
    application = "application"
    session = "session"


class Variable(Strict):
    name: Identifier
    type: Literal["string", "number", "boolean", "object", "array"] = "string"
    description: ShortText = ""
    source: VariableSource = VariableSource.request
    required: bool = True
    default: Json = None
    sensitive: bool = Field(
        default=False, description="Redacted from previews and traces, and barred from prompts."
    )


class ConditionalInstruction(Strict):
    id: Slug
    when: Condition
    text: Text = ""


FragmentText = Annotated[str, StringConstraints(max_length=20_000)]
# A few characters put a whole fragment in, so this bounds how far a small request can grow.
MAX_FRAGMENT_USES = 50


class Fragment(Strict):
    """A copy of one revision of a shared fragment, so a harness never changes when it does."""

    name: Slug
    revision: Annotated[int, Field(ge=1, le=2_147_483_647)]
    text: FragmentText


class Instructions(Strict):
    system: Text = ""
    developer: Text = ""
    conditional: Annotated[
        list[ConditionalInstruction],
        Field(max_length=50, description="Sent after the developer instructions, when they match."),
    ] = []
    task: Text = ""
    variables: Annotated[list[Variable], Field(max_length=100)] = []
    fragments: Annotated[
        list[Fragment],
        Field(max_length=20, description="Put in where a prompt says `{{> name}}`."),
    ] = []

    def templates(self) -> Iterator[tuple[str, str]]:
        """Each prompt an author writes here, with its path."""
        for field in ("system", "developer", "task"):
            yield f"instructions.{field}", getattr(self, field)
        for index, item in enumerate(self.conditional):
            yield f"instructions.conditional[{index}].text", item.text

    @model_validator(mode="after")
    def _few_enough_uses(self) -> Self:
        if sum(len(fragment_uses(text)) for _, text in self.templates()) > MAX_FRAGMENT_USES:
            raise ValueError(f"The prompts can use fragments {MAX_FRAGMENT_USES} times in all.")
        return self


# Behaviour


class Behaviour(Strict):
    """Behavioural policy. Sampling parameters belong to a model binding, not here."""

    tone: Literal["neutral", "warm", "direct", "formal", "playful"] = "neutral"
    verbosity: Literal["brief", "balanced", "detailed"] = "balanced"
    uncertainty: Literal["state_uncertainty", "ask_clarifying_question", "decline"] = (
        "state_uncertainty"
    )
    refusal: Literal["explain", "brief", "redirect"] = "explain"
    citations: Literal["off", "when_available", "required"] = "off"
    languages: Annotated[
        list[Annotated[str, StringConstraints(pattern=r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$")]],
        Field(max_length=50, description="BCP 47 tags. Empty means follow the user."),
    ] = []
    domain_constraints: Annotated[list[ShortText], Field(max_length=50)] = []
    custom: Text = ""


# Context


class ContextSourceKind(StrEnum):
    user_input = "user_input"
    conversation_history = "conversation_history"
    variables = "variables"
    retrieved_documents = "retrieved_documents"
    tool_results = "tool_results"
    session_memory = "session_memory"


class ContextSource(Strict):
    kind: ContextSourceKind
    enabled: bool = True
    priority: Annotated[int, Field(ge=1, le=100)] = 50
    max_tokens: Annotated[int, Field(ge=1, le=10_000_000)] | None = None
    truncation: Literal["drop_oldest", "drop_newest", "truncate_end", "reject"] = "drop_oldest"


def _default_sources() -> list[ContextSource]:
    return [
        ContextSource(kind=ContextSourceKind.user_input, priority=100, truncation="reject"),
        ContextSource(kind=ContextSourceKind.conversation_history, priority=50),
    ]


class Context(Strict):
    """Listed order is assembly order. Priority decides what is dropped first."""

    sources: Annotated[list[ContextSource], Field(max_length=20)] = Field(
        default_factory=_default_sources
    )


# Models


class Provider(StrEnum):
    """Adapter families a binding can name. `runtime/prepare.py` lists those that can run."""

    anthropic = "anthropic"
    openai = "openai"
    openai_compatible = "openai_compatible"
    google_gemini = "google_gemini"
    azure = "azure"
    self_hosted = "self_hosted"
    ollama = "ollama"


# These are called wherever a harness says. The others have one address, from the server's settings.
OWN_ADDRESS = frozenset({Provider.azure, Provider.openai_compatible, Provider.self_hosted})


class ModelParameters(Strict):
    """None means "do not send this parameter", never "send a default"."""

    max_output_tokens: Annotated[int, Field(ge=1, le=10_000_000)] | None = None
    temperature: Annotated[float, Field(ge=0, le=2)] | None = None
    top_p: Annotated[float, Field(gt=0, le=1)] | None = None
    stop: Annotated[list[StopSequence], Field(max_length=16)] = []
    seed: int | None = None
    frequency_penalty: Annotated[float, Field(ge=-2, le=2)] | None = None
    presence_penalty: Annotated[float, Field(ge=-2, le=2)] | None = None
    reasoning_effort: Effort | None = None


class ModelBinding(Strict):
    id: Slug = Field(description="Local name that routes and fallbacks refer to.")
    provider: Provider
    model: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    parameters: ModelParameters = Field(default_factory=ModelParameters)
    credential: Slug | None = Field(
        default=None, description="The stored API key to call it with. Not for local models."
    )
    base_url: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = (
        Field(
            default=None,
            description="Where to call it, up to and including `/v1`. Only for `azure`, "
            "`openai_compatible` and `self_hosted`, which have no address of their own.",
        )
    )
    prompt_cache: bool = Field(
        default=False,
        description="Ask Claude to keep the start of the prompt for five minutes. Reading it back "
        "is cheaper than sending it again, and keeping it costs more. Only for `anthropic`.",
    )


class RoutingRule(Condition):
    use: Slug


class Category(Strict):
    """A kind of request that the classifier can choose, and the model that answers it."""

    name: Slug
    description: ShortText = ""
    use: Slug


class Models(Strict):
    strategy: Literal["fixed", "ordered_fallback", "rules", "cheapest", "fastest", "classified"] = (
        Field(
            default="fixed",
            description=(
                "fixed: the first binding. ordered_fallback: bindings in order, on failure. "
                "rules: the first matching rule, otherwise the first binding. "
                "cheapest: the binding with the lowest estimated cost that the request fits, and "
                "on failure the next cheapest. Those without a known price come last, in order. "
                "fastest: the binding with the lowest measured time that the request fits, and on "
                "failure the next fastest. One without enough measurements goes first until it has "
                "them. "
                "classified: the classifier reads the request and picks a category, whose binding "
                "answers. On failure, the binding of the default category."
            ),
        )
    )
    bindings: Annotated[list[ModelBinding], Field(max_length=20)] = []
    rules: Annotated[list[RoutingRule], Field(max_length=100)] = []
    classifier: str | None = Field(
        default=None, description="The model that picks a category, by its id under `bindings`."
    )
    categories: Annotated[list[Category], Field(max_length=8)] = []
    default_category: str | None = Field(
        default=None,
        description="The category that counts when the classifier fails, answers something else or "
        "is not sure.",
    )

    @property
    def by_fit(self) -> bool:
        """Whether each request goes to one of the models that it fits."""
        return self.strategy in ("cheapest", "fastest")

    def category(self, name: str | None) -> Category | None:
        return next((c for c in self.categories if c.name == name), None)

    def sorted_to(self) -> list[ModelBinding]:
        """The bindings that a category uses."""
        used = {c.use for c in self.categories}
        return [b for b in self.bindings if b.id in used]


# Tools


class HttpHandler(Strict):
    """Where a tool's calls go. It names a stored API key and never holds one."""

    kind: Literal["http"] = "http"
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = "GET"
    url: ShortText = Field(
        description="`{argument}` in the path is filled in. GET and DELETE send the other "
        "arguments in the query, the rest as a JSON body."
    )
    credential: Slug | None = Field(
        default=None, description="Name of an API key stored in the workspace, sent with each call."
    )


class Tool(Strict):
    name: Identifier
    description: ShortText = ""
    handler: HttpHandler | None = None
    input_schema: JsonObject = {"type": "object", "properties": {}}
    output_schema: JsonObject | None = None
    effect: Literal["read", "write", "consequential"] = "read"
    approval: Literal["never", "always"] = "never"
    timeout_seconds: Annotated[float, Field(gt=0, le=600)] = 15
    max_attempts: Annotated[int, Field(ge=1, le=10)] = 1
    idempotent: bool = False
    enabled: bool = True


class Tools(Strict):
    items: Annotated[list[Tool], Field(max_length=100)] = []


# Output


class Output(Strict):
    format: Literal["text", "json"] = "text"
    json_schema: JsonObject | None = None
    on_invalid: Literal["retry_with_feedback", "fallback_model", "fail"] = "fail"
    max_repair_attempts: Annotated[int, Field(ge=0, le=5)] = 0


# Guardrails


class GuardrailStage(StrEnum):
    input = "input"
    context = "context"
    tool = "tool"
    output = "output"


class PersonalData(StrEnum):
    email = "email"
    phone = "phone"
    payment_card = "payment_card"
    ip_address = "ip_address"


class GuardrailSettings(Strict):
    """What a policy looks for. `validation.py` says which kind uses which setting."""

    personal_data: Annotated[
        list[PersonalData], Field(description="personal_information: what to find. Empty is all.")
    ] = []
    terms: Annotated[
        list[Annotated[str, StringConstraints(min_length=1, max_length=200)]],
        Field(max_length=500, description="prohibited_content: words or phrases to find."),
    ] = []
    topics: Annotated[
        list[ShortText],
        Field(max_length=50, description="domain_restriction: the subjects that are allowed."),
    ] = []
    min_citations: Annotated[
        int, Field(ge=1, le=100, description="required_citations: the fewest to accept.")
    ] = 1


class Guardrail(Strict):
    id: Slug
    kind: Literal[
        "prompt_injection",
        "personal_information",
        "secret_leakage",
        "prohibited_content",
        "domain_restriction",
        "unsupported_claims",
        "required_citations",
    ]
    stage: GuardrailStage
    severity: Literal["low", "medium", "high", "critical"] = "medium"
    enforcement: Literal["block", "warn", "redact", "require_approval", "escalate", "log"] = "block"
    description: ShortText = ""
    settings: GuardrailSettings = Field(default_factory=GuardrailSettings)
    enabled: bool = True


# These are about meaning, so a model has to judge them. The others are found by code.
JUDGED_KINDS = frozenset({"prompt_injection", "domain_restriction", "unsupported_claims"})


class Guardrails(Strict):
    policies: Annotated[list[Guardrail], Field(max_length=100)] = []
    judge: Annotated[
        str | None, Field(description="The model that judges, by its id under `models.bindings`.")
    ] = None


# Reliability, limits, evaluation, observability


class RetryableError(StrEnum):
    rate_limited = "rate_limited"
    provider_timeout = "provider_timeout"
    provider_unavailable = "provider_unavailable"
    network = "network"


class Reliability(Strict):
    max_attempts: Annotated[int, Field(ge=1, le=10)] = 3
    initial_backoff_ms: Annotated[int, Field(ge=0, le=60_000)] = 500
    max_backoff_ms: Annotated[int, Field(ge=0, le=300_000)] = 8_000
    jitter: bool = True
    attempt_timeout_seconds: Annotated[float, Field(gt=0, le=3_600)] = 60
    retry_on: list[RetryableError] = Field(default_factory=lambda: list(RetryableError))
    circuit_breaker: bool = Field(
        default=True,
        description="Stop calling a model for a while after several failures in a row, also when "
        "that leaves attempts unused. The server's settings say how many and how long.",
    )
    failure_message: ShortText = ""


class Limits(Strict):
    max_input_tokens: Annotated[int, Field(ge=1, le=10_000_000)] = 32_000
    max_output_tokens: Annotated[int, Field(ge=1, le=10_000_000)] = 4_096
    max_steps: Annotated[int, Field(ge=1, le=200)] = 8
    max_tool_calls: Annotated[int, Field(ge=0, le=500)] = 16
    max_wall_clock_seconds: Annotated[float, Field(gt=0, le=3_600)] = 120
    max_cost_usd: Annotated[float, Field(gt=0, le=10_000)] | None = None
    warn_at_percent: Annotated[int, Field(ge=1, le=100)] = 80


class Evaluation(Strict):
    min_pass_rate: Annotated[float, Field(ge=0, le=1)] | None = None
    max_regressions: Annotated[int, Field(ge=0)] | None = None
    max_p95_latency_ms: Annotated[int, Field(ge=1)] | None = None
    judge: str | None = Field(
        default=None,
        description="The model that scores answers for the `judged` checks of test cases, by its "
        "id under `models.bindings`.",
    )


class Observability(Strict):
    capture_content: bool = Field(
        default=False, description="Store prompts and responses in traces, after redaction."
    )
    retention_days: Annotated[int, Field(ge=1, le=365)] = 30


class HarnessConfig(Strict):
    schema_version: Literal[2] = 2
    instructions: Instructions = Field(default_factory=Instructions)
    behaviour: Behaviour = Field(default_factory=Behaviour)
    context: Context = Field(default_factory=Context)
    models: Models = Field(default_factory=Models)
    tools: Tools = Field(default_factory=Tools)
    output: Output = Field(default_factory=Output)
    guardrails: Guardrails = Field(default_factory=Guardrails)
    reliability: Reliability = Field(default_factory=Reliability)
    limits: Limits = Field(default_factory=Limits)
    evaluation: Evaluation = Field(default_factory=Evaluation)
    observability: Observability = Field(default_factory=Observability)

    def canonical(self) -> dict[str, Any]:
        """The fully expanded JSON form that is stored, hashed and compared."""
        return self.model_dump(mode="json")


def _from_v1(stored: dict[str, Any]) -> dict[str, Any]:
    """Version 1 let guardrail settings hold any JSON, which nothing ever read."""
    upgraded = {**stored, "schema_version": 2}
    guardrails = stored.get("guardrails", {})
    policies = [{**p, "settings": {}} for p in guardrails.get("policies", [])]
    return {**upgraded, "guardrails": {**guardrails, "policies": policies}}


def load_config(stored: dict[str, Any]) -> HarnessConfig:
    """Read a stored configuration. Upgrades from older schema versions are applied here."""
    version = stored.get("schema_version")
    if version == 1:
        stored, version = _from_v1(stored), 2
    if version != CURRENT_SCHEMA_VERSION:
        raise ValueError(f"unsupported harness schema_version: {version!r}")
    return HarnessConfig.model_validate(stored)
