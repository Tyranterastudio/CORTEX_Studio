# Roadmap

Phases follow section 20 of [CLAUDE.md](../CLAUDE.md). A phase is done when its deliverable works and
is tested, not when its screens exist.

| Phase | Deliverable | State |
|---|---|---|
| 0. Audit | Architecture assessment and plan | Done |
| 1. Foundation | Create, edit, save and retrieve harness configurations | Done |
| 2. Builder | Complete, validated configuration experience | In progress; see below |
| 3. Runtime | Real harness execution | In progress; see below |
| 4. Playground | End-to-end testing of a harness | First version, for every provider the Builder lists |
| 5. Evaluation | Repeatable quality measurement | In progress; see below |
| 6. Observability | Trace explorer and analytics | First version, per harness, with estimated costs |
| 7. Versions and deployment | Registration, promotion, rollback | Staging, production, release checks, rollback and access keys work. An SDK is not started |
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
3. **Registry entries for OpenAI and Gemini**, with limits and prices checked against their
   documentation. Until then their cost is not known.

## Phase 3, done so far

Models call HTTP tools, with input checks, approvals, protection of private networks and encrypted
API keys.
Harnesses run on local Ollama models, on Claude, OpenAI, Gemini and Azure models with a stored key, and
on any server that speaks OpenAI's Chat Completions. All get routing, streaming, retries, fallback, repair of invalid
output, guardrails decided by code, by a model that judges or by the person running it, time, step and cost limits, cancellation and a history of runs without their content.

## Phase 3, next

1. **Prompt caching** for Claude, which makes long conversations and tool use cheaper.
2. **Warnings** when a run nears a limit. "Warn at" is stored but does nothing yet.
3. **A first run on each hosted provider's real API**, once someone has a key for it.
4. **Escalation** of what a guardrail finds to someone other than the person running it.
5. **A queue** for runs that must survive a restart. Needs a decision on which one.

## Phase 5, done so far

Test cases in sets, with tags, JSONL import and export and CSV import, deterministic checks, evaluations in the background,
comparison with an earlier evaluation, and release bars that block promotion to production. A model can judge a statement about the
answer, always labelled as its opinion.

## Phase 5, next

1. **A queue** for evaluations, so one survives a restart. Same decision as in Phase 3.
