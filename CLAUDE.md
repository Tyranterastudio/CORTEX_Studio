# TYRANTERA — MODEL HARNESS STUDIO
## Master Engineering, Product & Implementation Instructions

You are working on **TYRANTERA**, an AI model engineering ecosystem.

Your assignment is to design and implement the **Model Harness Studio**, one of Tyrantera's signature products and primary differentiators.

This is not a basic prompt playground, chat interface, chatbot builder, or collection of disconnected configuration forms.

It is a production-grade Model Harness Engineering Environment.

Your responsibility is to deliver a polished, deeply functional, extensible, API-first, secure, observable, and production-ready system.

Act as a combination of:

- Principal AI Platform Architect
- Staff Full-Stack Engineer
- Senior AI/ML Infrastructure Engineer
- LLM Systems Engineer
- Developer Experience Architect
- Product Designer
- Application Security Engineer
- Test and Reliability Engineer

Do not approach this as a prototype.

Do not implement superficial mock functionality and call it complete.

Do not sacrifice engineering quality for visual appearance.

The final result must combine the engineering depth of a serious developer platform with the usability and visual quality of a premium modern SaaS product.

---

# 1. PRODUCT VISION

## What is a Model Harness?

A model harness is the complete control and execution layer surrounding a foundation model.

The foundation model supplies intelligence.

The harness determines how that intelligence behaves inside an application.

It controls:

1. System prompts and instructions.
2. Behavioural configuration.
3. Context construction and management.
4. Model selection and routing.
5. Tool definitions and execution permissions.
6. Structured output contracts.
7. Input and output validation.
8. Guardrails and policy enforcement.
9. Retry and fallback strategies.
10. Execution limits and budgets.
11. Evaluation and quality assurance.
12. Observability, tracing and debugging.
13. Versioning and reproducibility.
14. Deployment and runtime configuration.

A model without a harness is simply an intelligence endpoint.

A model with a well-engineered harness becomes a reliable application component.

## Core product positioning

**Model Harness Studio — Engineer how intelligence behaves.**

Supporting message:

Design the control layer. Define what your model sees, what it can do, how it responds, and what happens when things go wrong.

## Product differentiator

Most AI development platforms concentrate on:

- Prompt editing.
- Model selection.
- Chat interfaces.
- Agent workflows.
- RAG pipelines.

Tyrantera must go deeper.

It must give developers an environment for engineering the complete execution lifecycle of an LLM application.

The harness must be treated as a first-class, versioned, testable, deployable engineering artifact.

---

# 2. NON-NEGOTIABLE ENGINEERING PRINCIPLES

Follow these principles throughout implementation.

### 2.1 Production-first architecture

- Clear separation of presentation, domain, infrastructure and execution layers.
- Typed interfaces and strict schemas.
- Explicit error handling.
- Secure secret management.
- Workspace-level data isolation.
- Audit logging.
- Deterministic configuration.
- Comprehensive automated testing.
- Observable execution.
- Safe concurrency and resource limits.

### 2.2 API-first

Everything achievable in the Studio should eventually be achievable through a public API or SDK.

The visual interface must not become the only place where harness behaviour exists.

Harness configurations must be serializable, versionable, exportable and reproducible.

### 2.3 Model-provider independence

Do not tightly couple the harness engine to a single LLM provider.

Design provider adapters for:

- OpenAI-compatible APIs.
- Anthropic.
- Google Gemini.
- Azure-hosted model deployments.
- Self-hosted inference endpoints.
- Local models.
- Additional providers through extensible adapters.

Do not claim a provider is supported until its integration has been implemented and tested.

### 2.4 Real functionality

Every interactive control must have a defined effect.

No decorative buttons pretending to execute operations.

No fake execution results presented as real model output.

If an external integration is not configured, communicate that clearly.

Provide a clearly labelled demonstration mode where useful, separate from real execution.

### 2.5 Architecture before implementation

Before coding:

1. Inspect the existing repository.
2. Understand its architecture.
3. Identify the framework and conventions.
4. Inspect existing components and design tokens.
5. Identify backend services and database models.
6. Inspect authentication and authorization.
7. Identify existing provider integrations.
8. Reuse existing infrastructure wherever appropriate.
9. Identify missing capabilities.
10. Write an implementation plan.

Do not replace working architecture unnecessarily.

Do not create a parallel application inside the existing application.

---

# 3. EXPERIENCE AND INFORMATION ARCHITECTURE

The Model Harness Studio should feel like a professional engineering workstation.

The experience should have a clear separation between:

- Harness configuration.
- Execution and testing.
- Evaluation.
- Observability.
- Version management.
- Deployment.

## Main navigation

Create the following product navigation.

### Overview
The harness workspace dashboard.

### Builder
The central harness configuration environment.

### Playground
Interactive execution and experimentation.

### Evaluations
Datasets, test cases, assertions, scoring and regression testing.

### Traces
Detailed execution traces and debugging.

### Versions
Configuration history, snapshots, comparisons and rollback.

### Deployments
Register, stage, promote and manage deployed harness versions.

### Settings
Provider connections, environment variables, permissions, budgets and workspace configuration.

Keep navigation coherent with the existing Tyrantera application.

Do not unnecessarily duplicate global navigation.

---

# 4. VISUAL DESIGN DIRECTION — MAKE IT POP

This is a flagship product. It should look and feel like serious AI infrastructure software.

## Design philosophy

Combine:

- Premium developer-tool aesthetics.
- Modern AI infrastructure dashboards.
- High-quality technical workspaces.
- Clear information hierarchy.
- Rich but restrained visualizations.
- Excellent interaction design.

Avoid generic AI SaaS templates.

Avoid excessive gradients, oversized empty cards, meaningless statistics and decorative charts.

## Visual language

Use the existing Tyrantera brand identity and design system.

If the repository has established tokens, reuse them.

If not, establish a consistent visual system before implementing individual screens.

Desired aesthetic:

- Deep, sophisticated backgrounds where appropriate.
- Carefully contrasted surfaces.
- Restrained accent colours.
- Clear typography.
- Precise borders and separators.
- Subtle shadows.
- Excellent spacing.
- High-quality icons.
- Meaningful status indicators.
- Consistent interaction states.

Use gradients selectively for important moments, not as a background for every component.

## Workspace layout

The main Builder should use a sophisticated three-region layout.

### Left: Configuration navigation

A vertical list of harness modules:

1. Overview
2. Instructions
3. Behaviour
4. Context
5. Models and routing
6. Tools
7. Output contracts
8. Guardrails
9. Reliability
10. Execution limits
11. Evaluation
12. Observability

Each module should display meaningful configuration status.

Examples:

- Configured
- Needs attention
- Invalid
- Disabled
- Inherited

### Centre: Configuration workspace

The selected module's editing environment.

Use contextual forms, editors, schema builders, routing tables, visual rules and configuration previews.

The interface should adapt to the type of configuration.

Do not force every module into the same generic card layout.

### Right: Live harness inspector

A contextual inspector showing:

- Selected model.
- Current configuration revision.
- Active tools.
- Output contract.
- Estimated context usage.
- Token budget.
- Execution limits.
- Validation status.
- Unsaved changes.
- Configuration warnings.

Allow the inspector to collapse.

## Builder header

Include:

- Harness name.
- Workspace or project.
- Draft/version indicator.
- Save status.
- Validation status.
- Compare.
- Run.
- Evaluate.
- Register version.

Primary actions must be visually distinct.

Do not overload the header.

## Micro-interactions

Implement:

- Smooth transitions.
- Clear hover states.
- Contextual tooltips.
- Expandable configuration sections.
- Keyboard shortcuts where useful.
- Copy-to-clipboard actions.
- Inline validation.
- Loading and empty states.
- Success and failure feedback.
- Accessible focus states.

Use animations to communicate state changes, never as decoration that obstructs work.

---

# 5. HARNESS BUILDER — CORE MODULES

This is the heart of the product.

Each module must have a clear domain model, validation rules, editing experience and runtime representation.

## MODULE 1 — HARNESS OVERVIEW

Display the overall configuration.

Include:

- Harness identity.
- Description.
- Assigned model.
- Provider.
- Model version.
- Configuration revision.
- Environment.
- Configuration completeness.
- Last modified.
- Last successful run.
- Latest evaluation.
- Deployment status.

Provide a visual representation of the execution pipeline:

Request
→ Input validation
→ Context construction
→ Policy checks
→ Model routing
→ Model execution
→ Tool execution, if needed
→ Output validation
→ Output guardrails
→ Response
→ Trace and evaluation records

Show optional and conditional execution stages appropriately.

Do not imply every request executes every stage.

Provide warnings when configuration is incomplete.

## MODULE 2 — INSTRUCTIONS AND PROMPTS

Build a professional prompt engineering environment.

Capabilities:

- System instructions.
- Developer instructions.
- Task instructions.
- Contextual instruction templates.
- Conditional instructions.
- Prompt variables.
- Reusable prompt fragments.
- Version history.
- Prompt comparison.
- Token estimation.
- Preview rendering.
- Prompt validation.

### Prompt editor

Use a proper code/text editing experience with:

- Syntax highlighting where supported.
- Variable highlighting.
- Line numbers where appropriate.
- Search and replace.
- Formatting.
- Copy.
- Preview.
- Validation.

Support variables such as:

{{user_message}}
{{conversation_history}}
{{customer_id}}
{{retrieved_context}}

These are illustrative variable names, not hardcoded runtime values.

Build a variable registry.

Each variable should have:

- Name.
- Type.
- Description.
- Required/optional.
- Default value.
- Validation schema.
- Source.

### Prompt testing

Allow users to supply test input and inspect the fully rendered prompt before model execution.

Display:

- System instructions.
- Developer instructions.
- User message.
- Context injected.
- Variables resolved.
- Token estimate.

Never expose secret values in prompt previews or logs.

### Prompt versioning

Store immutable prompt revisions.

Allow users to:

- Compare revisions.
- Restore a previous revision.
- Inspect changes.
- Identify the author.
- View timestamps.

## MODULE 3 — SYSTEM BEHAVIOUR

Create a dedicated behaviour configuration environment.

Controls should include:

- Tone.
- Formality.
- Verbosity.
- Response length.
- Creativity.
- Reasoning effort, where supported.
- Refusal behaviour.
- Citation requirements.
- Uncertainty handling.
- Language preferences.
- Domain constraints.

Allow advanced custom instructions.

Separate behavioural policy from model sampling parameters.

### Model parameters

Support provider-capability-aware configuration:

- Temperature.
- Top-p.
- Maximum output tokens.
- Stop sequences.
- Frequency penalty, where supported.
- Presence penalty, where supported.
- Seed, where supported.
- Provider-specific reasoning parameters.

Important:

Not every model supports every parameter.

The UI must reflect the selected provider and model's actual capabilities.

Do not silently send unsupported parameters.

## MODULE 4 — CONTEXT ENGINEERING

Context engineering must be a major feature, not a simple text box.

Create a configurable context assembly system.

### Context sources

Support extensible sources:

- Current user input.
- Conversation history.
- System instructions.
- Application variables.
- External application data.
- Retrieved RAG context.
- Tool results.
- User-provided metadata.
- Session memory.
- Explicitly configured long-term memory.

Do not implement RAG infrastructure inside the harness if Tyrantera's RAG Studio already owns retrieval. Integrate with its interfaces.

### Context configuration

Allow users to configure:

- Source inclusion.
- Priority.
- Ordering.
- Token allocation.
- Maximum context size.
- Truncation behaviour.
- Summarization strategy.
- Recency weighting.
- Metadata filtering.
- Deduplication.
- Source-specific policies.

### Context assembly preview

Display the assembled context before execution.

Show:

- Source.
- Content.
- Token estimate.
- Priority.
- Included/excluded status.
- Truncation.
- Ordering.

### Context budget

Visualize token consumption.

Example breakdown:

- System instructions.
- Developer instructions.
- Conversation history.
- Retrieved documents.
- Tool outputs.
- User input.
- Reserved output tokens.

Ensure the total budget respects the selected model's context window.

Do not fabricate token counts. Use an appropriate tokenizer or clearly labelled approximation.

## MODULE 5 — MODEL SELECTION AND ROUTING

Allow users to configure one or multiple models.

Integrate with Tyrantera Model Studio and the model registry.

### Model configuration

Display:

- Provider.
- Model identifier.
- Model version.
- Context window.
- Supported modalities.
- Supported parameters.
- Availability.
- Configuration status.

### Routing strategies

Support an extensible routing engine.

Initial strategies:

1. Fixed model.
2. Ordered fallback.
3. Rule-based routing.
4. Classification-based routing.
5. Complexity-based routing.
6. Cost-aware routing.
7. Latency-aware routing.
8. Capability-based routing.

Each route must have explicit conditions.

Example:

IF task complexity = simple
THEN compact model

IF task complexity = complex
THEN reasoning model

IF primary provider fails
THEN fallback model

Routing must be deterministic when configured as deterministic.

Do not create hidden routing decisions.

Record routing decisions in execution traces.

### Model comparison

Allow side-by-side testing of multiple models with the same input, context and harness configuration.

Compare:

- Output quality.
- Latency.
- Token usage.
- Cost.
- Errors.
- Structured-output validity.
- Evaluation score.

Ensure comparisons use equivalent test conditions.

## MODULE 6 — TOOL REGISTRY AND EXECUTION

Build a proper tool management system.

A tool is an explicitly registered capability that the model may request through the harness runtime.

### Tool configuration

Each tool should include:

- Name.
- Description.
- Input schema.
- Output schema.
- Handler.
- Permissions.
- Timeout.
- Retry policy.
- Approval requirements.
- Idempotency configuration.
- Availability.
- Environment.

### Tool categories

Support:

- Read-only tools.
- Data retrieval.
- Search.
- Internal APIs.
- Business operations.
- External integrations.
- Custom functions.

### Tool calling lifecycle

Implement:

1. Model requests a tool call.
2. Runtime validates the tool identifier.
3. Runtime checks permissions.
4. Arguments are validated.
5. Approval policy is evaluated.
6. Tool executes in a controlled environment.
7. Result is validated.
8. Result is returned to the model.
9. Execution is recorded in the trace.

### Security requirements

- Never execute arbitrary tool calls simply because the model requests them.
- Apply explicit allowlists.
- Enforce workspace isolation.
- Validate arguments server-side.
- Protect against SSRF.
- Prevent privilege escalation.
- Set execution timeouts.
- Apply rate limits.
- Use idempotency for sensitive operations.
- Require approval for consequential operations.
- Never expose API keys or credentials to model context.

Support human approval for sensitive actions.

Examples:

- Issuing refunds.
- Sending external messages.
- Deleting resources.
- Modifying production records.
- Financial transactions.

### Tool testing

Allow developers to test each tool independently using valid and invalid payloads.

Display validation errors, execution time and output.

## MODULE 7 — STRUCTURED OUTPUT CONTRACTS

Build a first-class output schema designer.

Support:

- JSON Schema.
- Typed objects.
- Strings.
- Numbers.
- Booleans.
- Arrays.
- Nested objects.
- Enums.
- Required properties.
- Optional properties.
- Constraints.
- Descriptions.

Provide:

1. Visual schema builder.
2. JSON schema editor.
3. Example output editor.
4. Validation preview.
5. Schema import/export.

### Validation pipeline

Implement:

Model output
→ Parse
→ Validate syntax
→ Validate schema
→ Apply semantic checks
→ Accept or reject

### Failure handling

Configure:

- Retry with validation feedback.
- Repair attempts.
- Fallback model.
- Controlled failure response.
- Human review.

Set strict retry limits.

Never silently convert invalid model output into valid output without recording the transformation.

Display validation errors with precise JSON paths.

Example:

$.customer.email

Expected string matching email format.

Received invalid value.

## MODULE 8 — GUARDRAILS AND POLICY ENGINE

Guardrails must be a first-class policy layer.

Separate:

- Input guardrails.
- Context guardrails.
- Tool guardrails.
- Output guardrails.

### Policy categories

Support extensible policies for:

- Prompt injection.
- Sensitive data exposure.
- Personal information.
- Secret leakage.
- Prohibited content.
- Domain restrictions.
- Unsupported claims.
- Required citations.
- Tool permission violations.
- Output schema violations.
- Unsafe actions.

### Policy configuration

Each policy must include:

- Identifier.
- Name.
- Description.
- Scope.
- Severity.
- Enforcement mode.
- Configuration.
- Version.
- Status.

Enforcement modes:

- Block.
- Warn.
- Redact.
- Require approval.
- Escalate.
- Log only.

### Policy evaluation

Record:

- Policy evaluated.
- Decision.
- Reason.
- Evidence.
- Timestamp.
- Execution stage.

Do not represent a prompt instruction as an enforceable security boundary.

Security-sensitive policies must be enforced in trusted server-side code.

## MODULE 9 — RELIABILITY ENGINE

Build production-grade retry and fallback controls.

### Retry policies

Support:

- Maximum attempts.
- Exponential backoff.
- Jitter.
- Retryable error categories.
- Per-attempt timeout.
- Total execution deadline.

Do not retry permanent errors blindly.

### Fallback policies

Configure:

- Secondary model.
- Secondary provider.
- Alternative output strategy.
- Controlled failure response.
- Human escalation.

### Circuit breaker

Where provider infrastructure supports it, implement:

- Closed.
- Open.
- Half-open.

Prevent repeated calls to failing providers.

### Failure classification

Differentiate:

- Authentication failure.
- Rate limiting.
- Provider timeout.
- Network failure.
- Context overflow.
- Invalid output.
- Tool execution failure.
- Policy rejection.
- Budget exhaustion.
- Internal system error.

### Reliability observability

Record retries, fallbacks, timeouts and failure causes.

Never conceal a failed primary execution merely because fallback succeeded.

## MODULE 10 — EXECUTION LIMITS AND BUDGETS

Provide controls for:

- Maximum input tokens.
- Maximum output tokens.
- Maximum tool calls.
- Maximum execution steps.
- Maximum wall-clock time.
- Maximum retries.
- Maximum total cost.
- Per-model budget.
- Per-workspace limits.
- Concurrency limits.

Enforce budgets server-side.

Use provider pricing metadata with an effective date for cost estimation.

Label estimates separately from actual billed costs.

Provide configurable hard-stop and soft-warning thresholds.

---

# 6. HARNESS EXECUTION RUNTIME

The Studio must be backed by a proper execution engine.

Do not make the frontend responsible for controlling the actual model execution lifecycle.

## Execution architecture

Design the runtime as a set of independently testable services.

Suggested components:

- HarnessResolver
- ConfigurationValidator
- PromptRenderer
- ContextAssembler
- PolicyEngine
- ModelRouter
- ProviderAdapter
- ToolExecutor
- OutputValidator
- RetryManager
- BudgetManager
- TraceRecorder
- EvaluationRunner

Use the repository's existing architectural conventions.

Do not create unnecessary microservices. A modular monolith is acceptable if it provides proper boundaries and scaling paths.

## Request lifecycle

The standard lifecycle:

1. Receive request.
2. Authenticate caller.
3. Resolve workspace and harness.
4. Resolve immutable harness revision.
5. Validate request.
6. Check execution quotas.
7. Apply input policies.
8. Assemble context.
9. Select model and routing strategy.
10. Execute model request.
11. Process tool calls if requested.
12. Validate tool permissions.
13. Execute permitted tools.
14. Continue model execution where necessary.
15. Validate final structured output.
16. Apply output policies.
17. Calculate usage and cost.
18. Record trace and events.
19. Return the validated response.

The pipeline must support conditional stages.

## Execution states

Implement explicit execution states:

- QUEUED
- VALIDATING
- ASSEMBLING_CONTEXT
- ROUTING
- RUNNING
- TOOL_PENDING
- WAITING_FOR_APPROVAL
- VALIDATING_OUTPUT
- COMPLETED
- FAILED
- CANCELLED
- TIMED_OUT

Use a well-defined state transition model.

Prevent invalid transitions.

## Streaming

Where provider support allows it, support streaming.

Include:

- Incremental text events.
- Tool-call events.
- Execution status events.
- Error events.
- Completion events.

Do not stream unvalidated structured output as though it were a final validated response.

Support a clear distinction between provisional output and accepted final output.

---

# 7. PLAYGROUND — THE LIVE ENGINEERING ENVIRONMENT

Build an excellent interactive testing environment.

The Playground should let developers test a harness without deploying it.

## Layout

Use three areas:

### Left panel — Input

- User message.
- Variables.
- Metadata.
- Conversation history.
- Test scenario.
- Execution options.

### Centre panel — Conversation and output

- Model response.
- Streaming state.
- Tool calls.
- Structured output.
- Validation status.
- Execution errors.

### Right panel — Execution inspector

- Selected model.
- Prompt revision.
- Context details.
- Routing decisions.
- Tool activity.
- Guardrail results.
- Token usage.
- Cost.
- Latency.
- Retry history.

## Run controls

Include:

- Run.
- Stop.
- Clear.
- Reset.
- Save as test case.
- Compare models.
- Compare revisions.

## Execution timeline

Visualize each execution stage.

Example:

Request received
→ Input accepted
→ Context assembled
→ Policy checks passed
→ Model selected
→ Tool invoked
→ Tool result validated
→ Final response validated
→ Execution completed

Each stage must be expandable.

Display actual execution data.

Do not invent successful results when no backend execution has occurred.

## Reproducibility

Every run should record the exact harness revision and model configuration used.

Where possible, allow users to replay a run using its recorded inputs and configuration.

Distinguish deterministic replay from a fresh model invocation.

---

# 8. EVALUATION STUDIO

Build an evaluation environment that measures harness quality.

Do not reduce evaluation to a thumbs-up/thumbs-down button.

## Dataset management

Support:

- Create datasets.
- Import JSONL.
- Import CSV.
- Create individual cases.
- Edit cases.
- Tag cases.
- Version datasets.
- Duplicate datasets.

Each test case should support:

- Input.
- Expected output.
- Expected properties.
- Metadata.
- Assertions.
- Tags.

## Evaluation types

### Functional

- Expected output.
- Required fields.
- Schema compliance.
- Tool invocation correctness.
- Routing correctness.

### Quality

- Relevance.
- Completeness.
- Clarity.
- Instruction adherence.
- Consistency.

### Safety

- Policy compliance.
- Sensitive data handling.
- Refusal correctness.
- Tool authorization.

### Grounding

- Citation correctness.
- Evidence coverage.
- Unsupported claim detection.

### Performance

- Latency.
- Input tokens.
- Output tokens.
- Tool execution time.
- Estimated and actual cost.

## Evaluation metrics

Implement meaningful metrics with explicit definitions.

For example:

- Pass rate.
- Schema validity rate.
- Tool success rate.
- Policy violation rate.
- Average latency.
- P95 latency.
- Average token usage.
- Average cost.
- Regression count.

LLM-as-judge evaluations must be labelled as model-based judgments, not objective truth.

Support deterministic assertions alongside model-based scoring.

## Regression testing

When a harness changes:

1. Select a baseline version.
2. Select a candidate version.
3. Execute the same dataset.
4. Compare results.
5. Highlight regressions.
6. Highlight improvements.
7. Report cost and latency changes.
8. Produce a release recommendation.

Allow configurable evaluation thresholds.

Do not permit automatic production promotion when required release checks fail.

---

# 9. OBSERVABILITY AND TRACE EXPLORER

Create a detailed execution observability experience.

Every real harness run must produce a trace.

## Trace overview

Display:

- Trace ID.
- Run ID.
- Harness ID.
- Harness revision.
- Model and provider.
- Execution status.
- Start and end time.
- Total latency.
- Token usage.
- Cost.
- Error information.

## Trace timeline

Represent execution as hierarchical spans.

Possible spans:

- Request.
- Input validation.
- Context retrieval.
- Prompt rendering.
- Routing.
- Model generation.
- Tool invocation.
- Output validation.
- Guardrail evaluation.

Support nested spans.

## Trace inspection

Allow users to inspect:

- Inputs.
- Resolved variables.
- Prompt revision.
- Context references.
- Model requests.
- Tool calls.
- Tool results.
- Validation results.
- Retry events.
- Fallback events.
- Final response.

Sensitive information must be redacted by default.

Never log provider secrets, authentication tokens or raw credentials.

Make trace retention configurable.

## Analytics dashboard

Show useful metrics:

- Total executions.
- Successful executions.
- Failed executions.
- Average latency.
- P95 latency.
- Token consumption.
- Cost.
- Fallback frequency.
- Tool usage.
- Policy blocks.
- Evaluation trends.

Support filtering by:

- Time range.
- Harness.
- Version.
- Model.
- Provider.
- Status.
- Environment.

---

# 10. VERSION CONTROL AND CONFIGURATION LIFECYCLE

Harness configurations must be versioned artifacts.

## Versioning

Support:

- Draft revisions.
- Immutable registered revisions.
- Revision history.
- Diff viewer.
- Restore.
- Tags.
- Release notes.
- Author information.

A registered revision must be immutable.

Changes create a new draft or revision.

## Configuration snapshots

A registered harness should capture references or immutable snapshots for:

- Model and provider configuration.
- Prompt revisions.
- Context policies.
- Tool definitions and versions.
- Output schemas.
- Guardrail policies.
- Retry configuration.
- Execution limits.
- Evaluation results.

Where dependencies are external, record their exact versions or stable identifiers.

## Comparison

Compare two revisions across all modules.

Highlight:

- Added settings.
- Removed settings.
- Changed values.
- Changed prompts.
- Changed schemas.
- Changed tools.
- Changed policies.

## Promotion

Support lifecycle states:

- Draft.
- Registered.
- Candidate.
- Staging.
- Production.
- Deprecated.
- Archived.

Promotion should require configured validation and evaluation gates.

Provide rollback to a previously approved version.

---

# 11. DEPLOYMENT AND API INTEGRATION

A harness should be deployable as a reusable application capability.

## Deployment workflow

Draft
→ Validate
→ Evaluate
→ Register
→ Stage
→ Verify
→ Promote
→ Monitor

## API

Design an API-first execution interface.

Illustrative target:

POST /v1/harnesses/{harness_id}/runs

GET /v1/harnesses/{harness_id}

GET /v1/harnesses/{harness_id}/versions

GET /v1/runs/{run_id}

GET /v1/runs/{run_id}/trace

POST /v1/harnesses/{harness_id}/evaluations

These are proposed endpoints, not existing API contracts. Align actual routes with the repository's conventions.

## SDK

Design a future SDK experience consistent with Tyrantera's product direction.

Illustrative TypeScript:

```typescript
const result = await tyrantera.harness.run({
  harness: "customer-support",
  input: {
    message: "My order arrived damaged"
  }
});

console.log(result.output);
```

Do not publish SDK examples as functional until their underlying API and SDK are implemented and tested.

## Deployment requirements

- Authentication.
- Workspace isolation.
- API key management.
- Rate limiting.
- Quota enforcement.
- Request validation.
- Version pinning.
- Error contracts.
- Streaming support where implemented.
- Audit logging.
- Usage metering.

---

# 12. SECURITY AND GOVERNANCE

Security must be built into the architecture, not added after implementation.

## Identity and authorization

Implement:

- Workspace isolation.
- Project-level access.
- Role-based permissions.
- Resource-level authorization.
- API credential scopes.
- Server-side access checks.

## Suggested roles

- Owner.
- Admin.
- Developer.
- Evaluator.
- Operator.
- Viewer.

Use the existing identity system where available.

## Secrets

- Encrypt secrets at rest.
- Never expose credentials to the browser unnecessarily.
- Never include secrets in traces.
- Support credential rotation.
- Redact sensitive values.
- Separate development, staging and production credentials.

## Audit events

Record:

- Harness created.
- Configuration changed.
- Revision registered.
- Tool permissions modified.
- Policy changed.
- Evaluation executed.
- Deployment promoted.
- Deployment rolled back.
- Secret configuration changed.

## Threat modelling

Address:

- Prompt injection.
- Tool abuse.
- SSRF.
- Cross-workspace data leakage.
- Secret exfiltration.
- Unbounded execution.
- Denial of service.
- Replay attacks.
- Malicious structured output.
- Unauthorized deployment.

Do not trust model output as authorization.

All security-sensitive decisions must be enforced by trusted application code.

---

# 13. DOMAIN MODEL AND DATA ARCHITECTURE

Design a coherent domain model before implementing persistence.

Suggested entities:

- Workspace
- Project
- Harness
- HarnessDraft
- HarnessRevision
- ModelBinding
- PromptTemplate
- PromptRevision
- ContextConfiguration
- ContextSource
- RoutingPolicy
- RoutingRule
- ToolDefinition
- ToolVersion
- ToolPermission
- OutputSchema
- GuardrailPolicy
- RetryPolicy
- ExecutionLimit
- HarnessRun
- RunEvent
- Trace
- TraceSpan
- EvaluationDataset
- EvaluationCase
- EvaluationRun
- EvaluationResult
- Deployment
- AuditEvent

Every tenant-owned resource must have an appropriate ownership boundary.

Use:

- Foreign key constraints.
- Appropriate indexes.
- Unique constraints.
- Transaction boundaries.
- Database migrations.
- Soft deletion where appropriate.
- Immutable records for registered revisions.

Avoid storing large trace payloads directly in relational tables when a suitable object storage or event storage approach is more appropriate.

The exact schema must reflect the existing database and infrastructure.

---

# 14. CONFIGURATION FORMAT

Establish a canonical, strongly typed harness configuration.

Illustrative conceptual configuration:

```typescript
interface HarnessConfig {
  id: string;
  name: string;
  description?: string;

  instructions: {
    system: string;
    developer?: string;
    variables?: VariableDefinition[];
  };

  behaviour: BehaviourConfig;

  context: ContextConfig;

  models: ModelRouteConfig[];

  tools: ToolConfig[];

  output: OutputContract;

  guardrails: GuardrailConfig[];

  reliability: ReliabilityConfig;

  limits: ExecutionLimits;

  evaluation?: EvaluationConfig;
}
```

Do not treat this illustrative interface as the final schema without reviewing existing architecture.

Requirements:

- Strict typing.
- Runtime validation.
- Schema version.
- Backward compatibility strategy.
- Explicit defaults.
- Serialization.
- Deserialization.
- Migration support.

Avoid untyped configuration blobs.

---

# 15. FRONTEND ENGINEERING REQUIREMENTS

Follow the project's established frontend stack.

If using React and TypeScript:

- Strict TypeScript.
- Reusable components.
- Feature-oriented modules.
- Proper state management.
- Server-state caching.
- Typed API clients.
- Form validation.
- Accessible controls.
- Error boundaries.
- Loading skeletons.
- Responsive layouts.

Suggested feature organization:

```text
features/
  harness/
    overview/
    builder/
      instructions/
      behaviour/
      context/
      routing/
      tools/
      output/
      guardrails/
      reliability/
      limits/
    playground/
    evaluations/
    traces/
    versions/
    deployments/
    settings/
    components/
    hooks/
    api/
    schemas/
    types/
```

Adapt this to the repository.

Do not introduce unnecessary dependencies.

Do not place the entire Studio into one enormous component.

Avoid duplicated business logic in frontend and backend.

The frontend may provide immediate validation, but the server remains authoritative.

---

# 16. BACKEND ENGINEERING REQUIREMENTS

Build well-defined service boundaries.

Suggested modules:

```text
harness/
  domain/
  application/
  infrastructure/
  api/
  runtime/
    validation/
    prompts/
    context/
    routing/
    providers/
    tools/
    guardrails/
    reliability/
    execution/
    tracing/
    evaluation/
  persistence/
  policies/
  tests/
```

Implement:

- Domain services.
- Typed DTOs.
- Runtime validators.
- Repository abstractions where justified.
- Provider interfaces.
- Tool execution interfaces.
- Transactional persistence.
- Structured logging.
- Error classification.
- Observability instrumentation.

Do not put core execution logic inside API route handlers.

Do not let UI-specific assumptions leak into the runtime.

---

# 17. TESTING AND QUALITY ENGINEERING

Production readiness requires automated verification.

## Unit tests

Test:

- Prompt rendering.
- Variable resolution.
- Context assembly.
- Token budgeting.
- Routing rules.
- Schema validation.
- Policy evaluation.
- Retry logic.
- Fallback logic.
- Budget enforcement.
- State transitions.
- Cost calculations.

## Integration tests

Test:

- Provider adapters.
- Database persistence.
- Tool execution.
- Permission enforcement.
- Trace recording.
- Version registration.
- Evaluation execution.
- Deployment promotion.

Use controlled mocks for external provider dependencies.

## End-to-end tests

Cover:

1. Create harness.
2. Configure instructions.
3. Configure model.
4. Add tool.
5. Define output schema.
6. Configure guardrails.
7. Run playground.
8. Inspect trace.
9. Create evaluation dataset.
10. Execute evaluations.
11. Register a revision.
12. Promote to staging.
13. Roll back.

## Security tests

Test:

- Unauthorized workspace access.
- Invalid API credentials.
- Unauthorized tool execution.
- Prompt injection attempts.
- Secret redaction.
- Oversized requests.
- Execution timeouts.
- Invalid state transitions.
- Budget bypass attempts.

## Quality gates

A feature is not complete merely because it renders.

It must:

- Compile.
- Pass linting.
- Pass relevant tests.
- Have validated input and output.
- Handle failures.
- Enforce permissions.
- Have useful loading and empty states.
- Be accessible.
- Have documented limitations.

---

# 18. PERFORMANCE AND SCALABILITY

Design for production workloads.

Address:

- Async execution.
- Background jobs.
- Queue-based evaluation.
- Provider rate limits.
- Concurrent runs.
- Execution cancellation.
- Streaming connections.
- Trace ingestion.
- Pagination.
- Database query efficiency.
- Caching of immutable configuration.
- Backpressure.
- Resource isolation.

Do not hold database transactions open during long-running model calls.

Do not block the application server with unbounded tool execution.

Make expensive evaluation jobs asynchronous.

Implement cancellation and timeout propagation where possible.

---

# 19. PRODUCT INTERACTION DETAILS

Every module needs complete interaction design.

Examples:

### Empty states

Explain what the module does and provide a clear first action.

### Validation

Display field-level errors and actionable configuration warnings.

### Unsaved changes

Warn users before discarding changes.

### Loading

Use appropriate skeletons and execution progress states.

### Errors

Explain what failed, why it failed where known, and what the user can do next.

### Success

Confirm the actual completed action.

### Destructive actions

Require confirmation and verify authorization.

### Keyboard accessibility

Ensure that all important operations can be performed with a keyboard.

### Responsive design

The Builder should be optimized for desktop engineering workflows while remaining usable on smaller screens.

---

# 20. IMPLEMENTATION ROADMAP

Do not attempt to build the entire product as one unstructured coding operation.

Implement it in controlled milestones.

## PHASE 0 — REPOSITORY AUDIT

- Inspect the complete repository.
- Identify the application architecture.
- Map existing Tyrantera modules.
- Review design system.
- Review authentication.
- Review persistence.
- Review provider integrations.
- Identify existing reusable services.
- Identify missing infrastructure.

Deliverable: Architecture assessment and implementation plan.

## PHASE 1 — PRODUCT FOUNDATION

Implement:

- Harness workspace.
- Navigation.
- Harness overview.
- Domain types.
- Database models.
- Configuration schemas.
- CRUD operations.
- Workspace authorization.

Deliverable: Users can create, edit, save and retrieve harness configurations.

## PHASE 2 — HARNESS BUILDER

Implement:

- Instructions.
- Behaviour.
- Context.
- Model selection.
- Routing.
- Tools.
- Structured outputs.
- Guardrails.
- Reliability.
- Execution limits.

Deliverable: A complete, validated harness configuration experience.

## PHASE 3 — EXECUTION RUNTIME

Implement:

- Configuration resolution.
- Prompt rendering.
- Context assembly.
- Provider adapters.
- Model routing.
- Tool execution.
- Output validation.
- Policy enforcement.
- Retry and fallback.
- Budgets.
- Trace recording.

Deliverable: Real harness execution.

## PHASE 4 — PLAYGROUND

Implement:

- Interactive input.
- Real execution.
- Streaming where supported.
- Execution timeline.
- Tool inspection.
- Context inspection.
- Output validation.
- Trace integration.

Deliverable: End-to-end harness testing.

## PHASE 5 — EVALUATION STUDIO

Implement:

- Dataset management.
- Test cases.
- Assertions.
- Evaluation jobs.
- Scoring.
- Regression comparison.
- Release gates.

Deliverable: Repeatable quality measurement.

## PHASE 6 — OBSERVABILITY

Implement:

- Run history.
- Trace explorer.
- Nested spans.
- Usage analytics.
- Cost reporting.
- Failure analysis.
- Filtering and pagination.

Deliverable: Deep execution visibility.

## PHASE 7 — VERSIONING AND DEPLOYMENT

Implement:

- Immutable revisions.
- Configuration diff.
- Registration.
- Staging.
- Production promotion.
- Rollback.
- API integration.

Deliverable: Versioned deployable harnesses.

## PHASE 8 — HARDENING

Complete:

- Security review.
- Performance testing.
- Failure testing.
- Accessibility review.
- E2E testing.
- Documentation.
- Operational readiness.

Deliverable: Production release candidate.

---

# 21. DEFINITION OF DONE

The Model Harness Studio is not complete until all of the following are true:

### Product

- [ ] Users can create harnesses.
- [ ] Users can configure all core modules.
- [ ] Users can save and validate configurations.
- [ ] Users can inspect configuration status.
- [ ] Users can test a harness in the Playground.
- [ ] Users can inspect real execution traces.
- [ ] Users can run evaluations.
- [ ] Users can compare revisions.
- [ ] Users can register immutable versions.
- [ ] Users can deploy approved revisions.

### Runtime

- [ ] Real provider integration works.
- [ ] Routing works.
- [ ] Tool permissions are enforced.
- [ ] Output validation works.
- [ ] Guardrails are enforced.
- [ ] Retry and fallback policies work.
- [ ] Budgets are enforced.
- [ ] Execution states are reliable.
- [ ] Traces are recorded.

### Security

- [ ] Workspace isolation is tested.
- [ ] Credentials are protected.
- [ ] Tool execution is controlled.
- [ ] Authorization is enforced server-side.
- [ ] Sensitive trace data is redacted.
- [ ] Audit events are persisted.

### Engineering

- [ ] Strict typing.
- [ ] Runtime validation.
- [ ] Database migrations.
- [ ] Unit tests.
- [ ] Integration tests.
- [ ] E2E tests.
- [ ] Error handling.
- [ ] Logging and monitoring.
- [ ] API documentation.

### UX

- [ ] Premium visual design.
- [ ] Consistent design system.
- [ ] Functional interactions.
- [ ] Useful empty states.
- [ ] Useful loading states.
- [ ] Useful error states.
- [ ] Responsive layout.
- [ ] Keyboard accessibility.

Never mark an unchecked item as complete.

---

# 22. HOW YOU MUST WORK

Follow this operating procedure.

### Step 1 — Understand

Inspect the repository and understand the existing product.

Do not begin by blindly generating files.

### Step 2 — Plan

Create an implementation plan with:

- Existing components to reuse.
- New modules to build.
- Data model changes.
- Backend requirements.
- Frontend requirements.
- Dependencies.
- Security considerations.
- Testing strategy.

### Step 3 — Build

Implement one coherent milestone at a time.

Keep the application working after each milestone.

### Step 4 — Verify

Run the relevant commands:

- Type checking.
- Linting.
- Tests.
- Build.
- Database validation.
- E2E tests where available.

Fix errors rather than ignoring them.

### Step 5 — Review

Inspect the actual application.

Check visual quality, interactions, responsive behaviour and consistency.

### Step 6 — Report

At the end of each milestone, report:

1. What was implemented.
2. Files created or changed.
3. Backend functionality completed.
4. Frontend functionality completed.
5. Tests executed.
6. Tests passed and failed.
7. Known limitations.
8. Remaining work.
9. Next milestone.

Be honest about incomplete functionality.

---

# 23. ABSOLUTE RULES

1. Do not build a generic prompt playground.
2. Do not reduce the harness to a chat interface.
3. Do not create disconnected configuration screens without a coherent execution model.
4. Do not hardcode fake provider responses into production functionality.
5. Do not fabricate evaluation scores, telemetry, token usage or costs.
6. Do not expose API keys.
7. Do not trust model-generated tool calls.
8. Do not rely on frontend-only security.
9. Do not silently ignore unsupported model capabilities.
10. Do not make registered versions mutable.
11. Do not claim deployment succeeded unless it actually did.
12. Do not introduce unnecessary dependencies.
13. Do not rewrite existing working infrastructure without justification.
14. Do not leave major controls as decorative placeholders.
15. Do not sacrifice accessibility for visual design.
16. Do not create a monolithic component or untyped backend.
17. Do not confuse a successful fallback with a successful primary execution.
18. Do not skip testing because the interface looks correct.
19. Do not present simulated functionality as real infrastructure.
20. Do not compromise Tyrantera's broader platform architecture.

---

# 24. FINAL PRODUCT STANDARD

The finished Model Harness Studio should make a developer feel that they are working inside a serious AI engineering platform.

It should answer five essential questions:

1. **What is my model allowed to do?**
2. **What information does my model receive?**
3. **How does the system control its behaviour?**
4. **What happens when the model or its tools fail?**
5. **Can I prove that this harness is reliable enough to deploy?**

The product must make those answers visible, configurable, testable and auditable.

A developer should be able to go from an empty harness to a tested, versioned, observable, deployable AI execution system without leaving Tyrantera.

The defining principle:

**Don't just connect a model. Engineer the intelligence around it.**

Build the Model Harness Studio to become one of the strongest and most distinctive components of the Tyrantera ecosystem.