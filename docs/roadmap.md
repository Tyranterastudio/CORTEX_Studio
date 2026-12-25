# Roadmap

Phases follow section 20 of [CLAUDE.md](../CLAUDE.md). A phase is done when its deliverable works and
is tested, not when its screens exist.

| Phase | Deliverable | State |
|---|---|---|
| 0. Audit | Architecture assessment and plan | Done |
| 1. Foundation | Create, edit, save and retrieve harness configurations | Done |
| 2. Builder | Complete, validated configuration experience | In progress; see below |
| 3. Runtime | Real harness execution | In progress; see below |
| 4. Playground | End-to-end testing of a harness | First version, for Ollama models |
| 5. Evaluation | Repeatable quality measurement | In progress; see below |
| 6. Observability | Trace explorer and analytics | First version, per harness; costs come with priced providers |
| 7. Versions and deployment | Registration, promotion, rollback | Revision history, comparison and restore exist |
| 8. Hardening | Release candidate | Not started |

## Phase 2, done so far

- **Model registry** (`harness/domain/registry.py`): context windows, output limits, accepted
  parameters, lifecycle and list prices, with the date they were checked. Anthropic models only.
- **Prompt preview** with test values. Sensitive values are redacted on the server.
- **Conditional instructions**, added when a variable matches. Routing rules use the same conditions
  (`harness/domain/condition.py`).
- **Schema builder**: tool inputs and the response schema as a list of fields, or as JSON. Keywords
  the fields view does not cover are kept and named.
- **Guardrail settings** for each kind, checked on save. Nothing enforces them until Phase 3.
- **Context preview** (`harness/domain/context.py`): what is kept, cut or dropped for test content.
- **Token budget and cost of one full call**, both labelled as estimates.

## Phase 2, next

1. **Checking an example response** against the output schema. A schema's `pattern` can stall the server, so this needs a time
   limit that also covers the regular expression engine.
2. **Reusable prompt fragments**, shared between a workspace's harnesses and versioned like them.
3. **Registry entries for other providers**, each checked against that provider's documentation.

## Phase 3, done so far

Models call HTTP tools, with input checks, approvals and protection of private networks.
Harnesses run on local Ollama models: routing, streaming, retries, fallback, repair of invalid
output, enforcement of guardrails that look for specific text, time and step limits, cancellation and a history of runs without their content.

## Phase 3, next

1. **Encrypted credentials**, for tools and hosted providers. Needs a decision on where the key lives.
2. **Guardrails that need judgement** by a model or a person.
3. **Hosted providers**, once credentials can be stored.
4. **Cost caps**, once a provider with prices can run.
5. **A queue** for runs that must survive a restart. Needs a decision on which one.

## Phase 5, done so far

Test cases with JSONL import and export, deterministic checks, evaluations in the background,
comparison with an earlier evaluation, and release bars.

## Phase 5, next

1. **A model as judge** for relevance, clarity and correctness, always labelled as a judgement.
2. **Several datasets** per harness, with tags and CSV import.
3. **Release gates** that block promotion, with Phase 7.
