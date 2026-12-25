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
- **Token budget and cost of one full call**, both labelled as estimates.

## Phase 2, next

1. **Conditional instructions and reusable fragments.**
2. **Visual schema builder** beside the JSON editor.
3. **Settings for each guardrail kind**, as typed models instead of open JSON.
4. **Context preview**: which sources are included, cut or dropped for given test content.
5. **Registry entries for other providers**, each checked against that provider's documentation.

## Phase 3

Provider adapters behind one interface, starting with one real provider, then the execution state
machine, routing, tool execution with approvals, output validation, retries, budgets and traces.
It needs two decisions first: where provider credentials are encrypted, and which queue runs
long-lived work.
