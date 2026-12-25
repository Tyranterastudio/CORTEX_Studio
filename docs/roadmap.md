# Roadmap

Phases follow section 20 of [CLAUDE.md](../CLAUDE.md). A phase is done when its deliverable works and
is tested, not when its screens exist.

| Phase | Deliverable | State |
|---|---|---|
| 0. Audit | Architecture assessment and plan | Done |
| 1. Foundation | Create, edit, save and retrieve harness configurations | Done |
| 2. Builder | Complete, validated configuration experience | Forms for every module exist; the rest is below |
| 3. Runtime | Real harness execution | Not started |
| 4. Playground | End-to-end testing of a harness | Not started |
| 5. Evaluation | Repeatable quality measurement | Not started |
| 6. Observability | Trace explorer and analytics | Not started |
| 7. Versions and deployment | Registration, promotion, rollback | Revision history, comparison and restore exist |
| 8. Hardening | Release candidate | Not started |

## Phase 2, next

1. **Model registry**: context windows, supported parameters and dated prices, so the Builder can
   hide parameters a model does not accept. Until then it says that this is not checked.
2. **Prompt preview**: render instructions with test values, with sensitive ones redacted.
3. **Token estimates and a context budget**, labelled as estimates.
4. **Conditional instructions and reusable fragments.**
5. **Visual schema builder** beside the JSON editor.
6. **Settings for each guardrail kind**, as typed models instead of open JSON.

## Phase 3

Provider adapters behind one interface, starting with one real provider, then the execution state
machine, routing, tool execution with approvals, output validation, retries, budgets and traces.
It needs two decisions first: where provider credentials are encrypted, and which queue runs
long-lived work.
