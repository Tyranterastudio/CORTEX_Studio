# Roadmap

Phases follow section 20 of [CLAUDE.md](../CLAUDE.md). A phase is done when its deliverable works and
is tested, not when its screens exist.

| Phase | Deliverable | State |
|---|---|---|
| 0. Audit | Architecture assessment and plan | Done |
| 1. Foundation | Create, edit, save and retrieve harness configurations | Done |
| 2. Builder | Complete, validated configuration experience | In progress; see below |
| 3. Runtime | Real harness execution | Not started |
| 4. Playground | End-to-end testing of a harness | Not started |
| 5. Evaluation | Repeatable quality measurement | Not started |
| 6. Observability | Trace explorer and analytics | Not started |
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
- **Token budget and cost of one full call**, both labelled as estimates.

## Phase 2, next

1. **Settings for each guardrail kind**, as typed models instead of open JSON.
2. **Context preview**: which sources are included, cut or dropped for given test content.
3. **Checking an example response** against the output schema.
4. **Reusable prompt fragments**, shared between a workspace's harnesses and versioned like them.
5. **Registry entries for other providers**, each checked against that provider's documentation.

## Phase 3

Provider adapters behind one interface, starting with one real provider, then the execution state
machine, routing, tool execution with approvals, output validation, retries, budgets and traces.
It needs two decisions first: where provider credentials are encrypted, and which queue runs
long-lived work.
