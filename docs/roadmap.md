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
| 6. Observability | Trace explorer and analytics | First version, per harness and as a workspace overview, with estimated costs |
| 7. Versions and deployment | Registration, promotion, rollback | Staging, production, release checks, rollback, access keys and a TypeScript client work |
| 8. Hardening | Release candidate | In progress; see below |

## Phase 2, done so far

- **Model registry** (`harness/domain/registry.py`): context windows, output limits, accepted
  parameters, lifecycle and list prices, with the date they were checked.
  Claude, OpenAI and Gemini models.
- **Prompt preview** with test values. Sensitive values are redacted on the server.
- **Prompt fragments** (`harness/fragments.py`), shared between a workspace's harnesses and versioned.
  Each harness keeps the revision it has until someone updates it.
- **Conditional instructions**, added when a variable matches. Routing rules use the same conditions
  (`harness/domain/condition.py`).
- **Schema builder**: tool inputs and the response schema as a list of fields, or as JSON. Keywords
  the fields view does not cover are kept and named.
- **Guardrail settings** for each kind, checked on save and enforced during a run.
- **Context preview** (`harness/domain/context.py`): what is kept, cut or dropped for test content.
- **Checking an example response** against the output contract, with the code that checks a run.
- **Token budget and cost of one full call**, both labelled as estimates.

## Phase 3, done so far

Models call HTTP tools, with input checks, approvals, protection of private networks and encrypted
API keys.
Harnesses run on local Ollama models, on Claude, OpenAI, Gemini and Azure models with a stored key, and
on any server that speaks OpenAI's Chat Completions. All get routing, streaming, retries, fallback, repair of invalid
output, guardrails decided by code, by a model that judges, by the person running it or by a reviewer, prompt caching for Claude, time, step and cost limits, warnings near them, cancellation and a history of runs without their content.

A provider that keeps failing is left alone for a while. A harness can let the cheapest model that
fits answer, the one that measured fastest, or the one for the kind of request, which a model sorts.
The Playground compares models or revisions on one message, and runs a stored run again. Reviewers hear
about waiting runs in Slack, Discord, Teams or on a server of one's own. An application can start a run in
the background, and it survives a restart of the server.

## Phase 3, next

1. **A first run on each hosted provider's real API**, once someone has a key for it.

## Phase 5, done so far

Test cases in sets, with tags, JSONL import and export and CSV import, deterministic checks, evaluations in the background,
comparison with an earlier evaluation, and release bars that block promotion to production. A model can judge a statement about the
answer, always labelled as its opinion. An evaluation goes on where it stopped when a server is restarted.

## Phase 7, done so far

Applications call what is in staging or production with an access key. They can repeat a call without
running it twice, and look up how a run ended. `sdk/typescript` does this for Node. It is used from this
repository and not published.

## Phase 7, next

1. **Publishing the TypeScript client**, which needs a package name and an account.

## Phase 8, done so far

Every workspace route is tested against outsiders, all six roles and ids of another workspace. Harnesses can
be kept to a project with members and roles of its own. Pages stay
quick with 100,000 runs. Broken answers from models, a database that goes away and a stop in the middle of
a run are handled and tested. Every screen works by keyboard and on a phone. The
[runbook](operations.md) covers starting, upgrading, backup and incidents. The checks on GitHub build the
Docker image, start it, migrate and stop it, and run every browser test in Chromium, Firefox and WebKit,
which Safari is built on.

## Phase 8, next

1. **A test with real screen readers**, and in Safari itself on a Mac and an iPhone.
