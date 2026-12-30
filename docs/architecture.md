# Architecture

## Audit (Phase 0)

The audit on 25 December 2026 found the repository empty: no commits, branches, application code,
design system, database or provider integrations. No other Tyrantera code was visible from the
GitHub account. The owner confirmed that this repository is where the foundation starts.

So Phase 1 had nothing to reuse, and also built what the Studio depends on: sign-in, workspaces,
roles, an audit log, a design language and a deployment path.

## Shape

One deployable service and one Postgres database. The backend is a modular monolith: each package
owns its tables, rules and routes, so one can be split out later if load calls for it.

```
Browser ── React app ──► FastAPI service ──► Postgres
                          │
                          ├─ core       settings, errors, request guard, logging
                          ├─ identity   accounts, sessions, workspaces, roles
                          ├─ audit      append-only event log
                          └─ harness
                             ├─ domain  configuration, validation, diff, pipeline, models, prompts, budget (no I/O)
                             ├─ runtime prepares, runs and checks a harness; providers
                             ├─ service transactions and persistence
                             └─ api     HTTP only
```

`harness/domain` imports nothing from the web or database layers. The runtime uses the same
configuration model, prompt rendering and context assembly as the previews, so the editor and the
executor cannot disagree.

## How a save works

1. The Builder keeps a draft in the browser and sends it to `POST /v1/harness-config/validate` as
   you type. The frontend holds no configuration rules of its own.
2. Saving sends the whole configuration with the revision it started from.
3. The server checks the role, locks the harness row, and compares that revision with the latest.
   If someone saved in between, it answers `409 revision_conflict` and changes nothing.
4. Otherwise it appends an immutable revision and an audit event in one transaction.

Structural errors, such as a negative limit, are refused. Semantic errors, such as a missing model,
are saved and reported, because a draft has to be allowed to be unfinished.

## Shared prompt text

A fragment is prompt text that a workspace's harnesses share, with revisions of its own
(`harness/fragments.py`). A harness holds a copy of the revision it uses, and saving refuses a copy that
differs from the original. So a harness changes only when someone updates it, and the renderer needs no
database. See [ADR 0006](adr/0006-prompt-fragments.md).

## How a run works

`POST /v1/workspaces/{id}/harnesses/{id}/runs` runs a saved revision and streams one JSON event per
line. The last event is always the result.

1. The server checks the role and the revision. It refuses a harness with errors, or one that asks
   for something it cannot do yet (a schema with `pattern`), instead of leaving it out.
2. `runtime/guardrails.py` applies the input and context policies to every value and earlier turn.
   If one blocks, no model is called. Policies about meaning are judged next, by the model the
   harness names. See below.
3. `runtime/prepare.py` assembles the context, renders the messages and chooses the models to try. When
   a classifier chooses, the engine asks it after all policies on the request and the added context.
4. `runtime/engine.py` calls the model within the run time, attempt timeout and step limits. It
   retries only the kinds of failure the harness allows, then falls back if configured. A model that
   keeps failing is left alone for a while. See below. It moves
   through fixed states and refuses any other transition.
5. When the model asks for a tool, `runtime/toolbox.py` decides. See below.
6. A JSON response is checked against the schema, then the output policies apply. Text streamed before
   that is marked provisional. When a policy can block, redact or ask a person, nothing is streamed.
7. The run is recorded: states, failures, policy decisions, timings and token counts as the provider reported them.
   Prompts and responses are stored only if the harness asks for it. Runs older than the harness's retention are deleted when it
   next runs.

No database connection is held while a model works. Closing the connection cancels the run and stops
the model, except for a call with an `Idempotency-Key` or a [background run](#background-runs). See
[Repeated calls](#repeated-calls).

## The overview

`GET /v1/workspaces/{id}/overview` (`harness/overview_api.py`) adds up the stored runs of the harnesses
the caller may see, with the same query that a harness's own usage page uses (`volume_of` in
`trace_api.py`). Nothing is counted in advance, so runs past a harness's retention are gone from it too,
and the page says so.

## How a comparison works

The Playground starts one ordinary run for each variant, so each has its own checks, limits and trace,
and the server keeps no record that they belong together. Revisions differ in `revision`. Models differ
in `model`, which names one model of the revision and takes the place of routing and fallback. A model
that judges policies stays the same. The routing step says that a person picked the model. A stage and
an access key cannot name one.

Fastest and cheapest are marked among accepted answers, once all runs have ended and only if every
number is known. Time is not marked if one of them waited for a person.

## How models are called

Each provider has an adapter that translates to and from `runtime/provider.py`. None of them retries,
so every attempt goes through the engine and is recorded.

| Provider in the Builder | API | Address | Key |
|---|---|---|---|
| Ollama | Ollama's own | Server setting | None |
| Anthropic | Messages | Server setting | Needed |
| OpenAI | Responses | Server setting | Needed |
| Google Gemini | `streamGenerateContent` | Server setting | Needed |
| Azure | Responses, at `/openai/v1` | In the harness | Needed |
| OpenAI-compatible, Self-hosted | Chat Completions | In the harness | If the server asks |

- **OpenAI gets its Responses API** because its newest models do not use tools through Chat
  Completions. Almost every other server speaks Chat Completions. An Azure model without the Responses
  API can be called as OpenAI-compatible, with the same address and `api-key` as the key's header.
- **An address in a harness is checked** the way a tool's is: `runtime/network.py` refuses one that
  leads to a private network, and `runtime/wire.py` connects to the address that was checked. Whoever
  runs the server can allow `host:port` pairs with `TYR_MODEL_PRIVATE_HOSTS`, which also allows http.
- **A key only opens for the server it was stored for**, whichever provider names it.
- **Nothing is dropped silently.** A setting the API does not take is an error when saving. Conversations
  are sent with storage turned off where the API has that choice.
- **A schema is handed over only when it keeps its meaning** (`runtime/fitting.py`). OpenAI's strict form
  has no optional properties, so a schema with one is written into the prompt instead. The engine
  checks the full schema either way.

## How the cheapest model is chosen

With the `cheapest` strategy, `domain/cost.py` orders the models for each request. The same request gets
the same order until a list price changes.

- **The estimate** is the list price of the input and of all the output the model may write. The input is
  counted in each model's own tokens, since the same text can be 60% more tokens for one than for another.
- **A model is left out** when it may get less input than the request needs. That is the harness's limit, or
  less when the model holds less next to its output. Text is only cut to fit the model with the most room,
  so a long conversation can rule out the cheaper ones. An output limit over what a model can write is
  already an error when saving.
- **Ollama counts as $0**, as it does in the cost of a run, and the trace says why.
- **A price that is not known is never taken as low.** Those models come after all others, in the order
  listed. Their size is not known either, so only the harness's limit is checked.
- **On failure the next cheapest is tried.** That is part of the strategy.
- **The trace** has the order, each estimate and what was left out, in the step that chose the model.

## How the fastest model is chosen

With the `fastest` strategy, `runtime/speed.py` measures and `domain/cost.py` orders the models. What fits,
and what the text is cut for, works as for the cheapest.

- **A measurement is the time a model worked on one request** until its answer was accepted. All its calls
  count, with retries and the waits between them. Tools, judges and people do not. Time to the first words
  was not used: it favours a model that starts early and writes slowly, and a JSON answer is of no use
  before its end.
- **Only runs of the same configuration in the same workspace are compared**, because the length of an
  answer depends on the instructions and settings. Any saved change starts from nothing. The median of the
  last 20 measurements of the past 24 hours counts, so one slow start does not decide.
- **A model with fewer than 3 measurements goes first**, in the order listed. If it fails, those with a time
  are tried before another unknown one. After 24 hours a slower model lacks measurements again and
  gets its turn, so it can win back its place.
- **A failure puts a model last for 10 minutes**, or until it answers. Without that, one that never answers
  would always be next to measure. Running out of the run's time while a model works counts too. A call
  that an open circuit stopped does not.
- **Only the first model of a run is timed.** One that takes over can find part of the work done.
- **Runs that name one model and test cases measure too.** So which model answers a test case depends on
  what is known at that moment, and on the cases before it. Its steps say which, and why.
- **The trace** has each time, the number of measurements and what was left out.

## How a classifier chooses the model

With the `classified` strategy, `runtime/classify.py` asks one model of the harness which of the author's 2
to 8 categories a request belongs to. Each category names the model that answers.

- **This is not a security boundary.** The request is sent as data and code only accepts the name of a
  category, so the worst it can do is get another of them. Never let a category decide what someone may do:
  guardrails, tools and limits are the same for all.
- **Policies come first.** The classifier is asked after code, a person and the judge have let the request and
  the added context through, and gets the text after redaction. It sees the user message, earlier turns and
  values. It does not see the added context, or values of sensitive variables.
- **It is an ordinary model call** in a state and span of its own, `classifying`. It counts towards steps, time,
  tokens and cost, and uses retries and the circuit breaker. A limit it runs into ends the run.
- **When it fails, answers something else or is not sure, the default category counts.** A failure is in the
  trace, followed by a step with the category and why it was used.
- **When the chosen model fails, the model of the default category answers.** The author already trusts it with
  any request. No other model is tried, and nothing stands in for the default itself. The same model is next
  when a response does not match the schema and the harness says to try the next one.
- **Text is cut to fit the category model with the least room**, as the category is not known yet. The budget
  panel shows that one, and the cost of one call to the dearest. The classifier's own call is not in it.

## When a model keeps failing

`runtime/circuit.py` keeps a circuit breaker around every model call of a run, also those of a judge.

- **Closed**: calls go through. After 5 failures in a row it opens. A run makes three attempts unless its
  harness says otherwise, so one run alone does not open it.
- **Open**: for 30 seconds calls fail at once with `circuit_open`, before they count as a model call. The
  failure that opens it is not retried either. The run goes on to its next model, if it has one.
- **Half-open**: then one call goes through as a trial, while others still fail at once. If it works the
  circuit closes. If it fails, the 30 seconds start again. If it says nothing, the next call is the trial.

What counts, and for whom:

- **Only an unwell provider counts**: `provider_unavailable`, `provider_timeout` and `network`. An answer
  that arrived but cannot be used does not, nor does a timeout while the model was still writing. An
  answer sets the count back. Everything else changes nothing.
- **Rate limits do not count.** The provider is well and says so quickly. Whether a request passes also
  depends on its size, and waiting between attempts is what the harness already has for it.
- **Calls share a circuit** when the workspace, provider, address, key name, model and attempt timeout are
  the same. So no workspace can stop the calls of another, and a harness with a very short timeout does
  not stop those that wait longer.
- **It is never hidden.** The trace says that the model was not called and why, also when another one
  answered.
- **A harness can turn it off** (`reliability.circuit_breaker`), for example to sit out an outage with many
  attempts because it has no second model.
- **Evaluations do without it.** A case has to show what the harness does, not that the cases before it
  failed. They run one at a time, so they do not crowd a provider that is unwell.

## How Claude is called

`runtime/anthropic.py` uses Anthropic's SDK, with the key the model names in the configuration. The
address is a server setting and the key only opens for it. The SDK's own retries are off, so every
attempt goes through the engine and is recorded.

- **Conversations only grow.** Newer models sign their thinking and refuse it if anything before it
  changed. A response goes back exactly as it came, but only to the model that wrote it.
- **Output schemas are enforced by the API** where it can, also when there are tools. A schema it would
  change the meaning of, such as one with free-form keys, is written into the prompt instead. The
  engine checks the full schema either way.
- **A refusal is a failure**, and falls back only if the harness says so. Anthropic can switch to
  another model by itself; that is left off, because it would hide a routing decision.
- **Caching is asked for per model** (`prompt_cache`), and off by default because keeping input costs a
  quarter more. The marks go after the instructions, which covers the tools too, and at the end of a
  conversation that is likely to go on. A single question is not kept, since nothing would read it back.
  It only helps when the instructions are the same from run to run, so a variable in them defeats it.
- **Cost** is tokens times list price, per call, stored with the run. Input that OpenAI or Gemini had
  cached is counted at its lower price, and input it kept at its higher one. Calls that broke off are not
  in it. The cost limit is stricter: before each call it sets aside the most that call could cost,
  and it counts broken calls in full.

## How a tool call works

A model can only ask. For each call, the server:

1. Refuses a name that is not a tool of this harness, or input that does not match its schema. The
   model is told why and can try again. Every request counts towards the tool call limit.
2. Applies the tool policies to the input.
3. Waits for approval if the tool needs it. Only the person whose run it is can answer, because only
   they are shown the input. After 10 minutes the call is declined. Waiting does not use run time.
4. Looks up the host, refuses it if any address is private, and connects to the address it checked,
   so a name cannot change in between. Redirects are not followed, and answers over 64 KB are refused.
5. Checks the answer against the output schema and the tool policies, then gives it to the model.

Retries send the same `Idempotency-Key`. If a fallback model takes over, it is given the calls
already made, so they are not repeated blindly. A tool's input and answer are streamed to the person
running it and not stored.

Ollama, Gemini and compatible servers are not held to a schema while there are tools, since not all of
their models can do both. With both, the model is told the
schema, and a repair attempt then holds it to the schema without tools.

## How a guardrail decides

- **Code** finds personal information, secrets, prohibited phrases and missing citations. This comes
  first at every stage, so a judge gets the text after redaction.
- **A model** judges prompt injection, off-topic subjects and unsupported claims. `runtime/judge.py`
  sends the rule as instructions and the text as JSON data, and holds the answer to a small schema.
  With no verdict (the model fails, the text is too long, the answer is unreadable) the policy acts
  as if it had found something. Each judgement is a model call that counts towards the run's steps,
  tokens, cost and time, and the record names the model that made it.
- **A person** decides when the policy says so. The run waits up to 10 minutes for whoever started
  it, who sees the text and the judge's reason. Declining, or no answer, stops the run. Evaluations
  have nobody to ask, so there it always stops.
- **A reviewer** decides when the policy escalates: an owner, admin or operator other than whoever
  started the run. `harness/reviews.py` holds the waiting run and `review_api.py` shows it under
  Reviews. The answer goes into the audit log first and only then reaches the run, so one that cannot
  be recorded lets nothing through. If the workspace has nobody else to ask, the run stops at once.
  A run started with an access key can be answered by any reviewer. Testing one tool refuses what a
  policy would escalate, so a test is no way round a reviewer.

The judge's reason can quote what it read, so it is shown to whoever decides and never stored. At the
tool stage, a call's input is judged only for its subject, because the model wrote it. The tool's
answer is judged for injection too. Testing one tool asks no judge and says which policies it skipped.

## How reviewers are told

A workspace can store one webhook address. `harness/review_webhook.py` sends to it, `runtime/webhook.py` writes
the message and makes the call, and `review_webhook_api.py` is what Settings uses.

- **Each service gets a body of its own**, so whoever stores the address says which it is. Slack wants `text`,
  Discord `content` and Teams an Adaptive Card, and none documents what it does with the fields of another.
  Teams means its Workflows, since Microsoft retired the older connectors in May 2026.
- **Names cannot do anything.** People type them, so line breaks and invisible characters are dropped. Slack's
  control characters are escaped and it is told not to look for links. In Discord every sign is escaped and
  mentions are off. In Teams names go into text that is not read as Markdown.
- **The run never waits for it.** Announcing a review only starts a task. A workspace sends one notice at a time
  and 20 may wait, a server sends 8 at once and 500 may wait, and what does not fit is left out. Stopping
  the server ends them all.
- **A notice is sent once.** It is tried up to three times, 2 and 10 seconds apart or as long as the
  service asks, up to 30 seconds. That is only after a failed connection, a 429 or a 5xx. If a
  chat's answer got lost, the message may be there, so it is not repeated. One's own server can tell by the
  `webhook-id`, so there it is. Before each attempt the review has to be still open.
- **The address is a secret.** It is encrypted like an API key, bound to its row, service and host, and only the host
  is shown. For one's own server the signing key is in the same ciphertext.
- **Calls are checked** like those of tools, with the same `TYR_TOOL_PRIVATE_HOSTS`. A second list would add
  nothing, because whoever may store an address may also point a tool at such a host. The answer's text is not read.
- **Links lead to `TYR_PUBLIC_URL`**, or else to the first allowed origin. A request's own headers could name any
  other place.
- **The last result** is kept with the address and shown in Settings, without anything the other server said.

## How an API key is kept

An owner or admin stores a key with a name and the one server it is for. Models and tools refer to the name, so
no key is ever in a configuration, a revision or an export.

- `core/vault.py` encrypts it with AES-256-GCM. The workspace, server and header are part of what is
  authenticated, so a row changed in the database stops opening instead of sending the key elsewhere.
- No route returns a key. Listing shows its name, its server and which harnesses use it.
- `harness/credentials.py` decrypts it for each call, after the address is checked, and refuses if the
  call goes to any other server. Keys are only sent over https, except to an allowed private host.
- If the answer repeats the key, it is removed before the model, the page or the history gets it.
- Storing, replacing and removing are in the audit log, without the key.

## How a trace is made

A run stores its steps, not its spans. `runtime/trace.py` derives nested spans from the steps when a
trace is read, so older runs gain any improvement. The time between a failed attempt and the next one
belongs to no span, which shows retry waits as gaps.

With `capture_content` on, the first request, the accepted response and what the run was given are stored too. Nothing is
stored for a run that a policy blocked, and tool inputs and answers never are. Usage is counted by the
database from the runs still kept, by UTC day. Evaluations are not part of it.

## How a run is run again

`runtime/recorded.py` keeps what a run was given next to its messages, since the messages alone do not say which
values made them. The Playground reads it from the trace, so its address holds only the id of the run and a
reload loses only what was typed.

- **It is a fresh run, not a playback.** It is an ordinary run of the revision the first one had, whatever a
  stage runs now, with the one model a person had picked if there was one. It has its own checks, limits and
  trace. Prices and what a model's name stands for may have changed since. A revision that cannot run any more,
  for example because its key was removed, says so before it starts.
- **Values are kept whole or named.** They are stored before the context is cut to size, also those that only
  choose a model or a condition. A sensitive value is stored by name alone. One that lost text to a policy
  is listed apart with what is left of it, and so is one with a NUL character. The Playground asks for those
  again, and refuses what was left of them as the answer.
- **Not everything can be run again.** Nothing is stored of a run that a policy blocked, or when the harness
  stores no content. Runs from before this was kept have no values to send.
- **A person can run again what an application asked**, with `harness:run`. Whoever may read the harness can
  already read the stored content, and the new run is that person's: it does not use the access key, and
  calls that need approval ask instead of being declined.
- **Both runs are shown as a comparison**, with no fastest or cheapest, since one revision has no winner.

## How an evaluation works

`domain/evaluation.py` holds the checks and the comparison. All but one kind are deterministic: the same run
gets the same verdict. `runtime/evaluator.py` runs the cases one at a time, in the background of a server
process, through the same engine as the Playground.

- **The database holds the state.** An evaluation starts with one pending result per case, each with
  its own copy of the case. Later edits do not change it.
- **Every case belongs to one test set** (`case_api.py`), and an evaluation runs one set. It keeps the
  set's name, so it outlives the set. Requests that name no set mean the oldest one. A copy gets new
  cases, so its results are not compared with those of the original.
- **Changes since are counted, not logged.** The copies in an evaluation are compared with the set as it is
  now, by content. So a case that was changed and changed back is no change, and neither is another name or tag.
  A release keeps the counts from when it was made.
- **Tags are not part of what a case asks**, so tagging one leaves its results comparable.
- **One evaluation per workspace runs at a time**, enforced by a partial unique index.
- **It survives a restart.** The table is a queue (`core/queue.py`, [ADR-0008](adr/0008-durable-work.md)).
  A process takes an evaluation, renews its claim every 5 seconds and goes on at the first case without a
  result. A server that stops gives it back at once. One that was killed loses it after 60 seconds. Until
  a process has it, the API says `waiting`. Renewing is also how a process learns that another one was
  asked to stop it.
- **A result is stored only by the process that has the evaluation**, in one transaction with the check
  for that, which locks the evaluation. So a process that was only slow changes nothing.
- **The case that was under way is run again**, unless a tool that can change something was called in it.
  That is written down before the call. Then the evaluation ends as interrupted, and `note` says why. It does
  too when servers stopped three times without a new result, or when the revision cannot be run any more.
- **Only the same question is compared.** A case that is new, edited or not run both times counts as
  neither better nor worse. A regression bar with nothing to compare with is not met, only unknown.
- **Responses are stored**, unlike those of Playground runs, because a failure cannot be understood
  without one. They are cleared by the first evaluation after the harness's retention time. Verdicts
  stay. Test cases cannot hold values for sensitive variables.
- **A `judged` check asks a model** whether a statement is true of the response. `evaluation.judge`
  names the model, which a normal run never calls. It sees the request after the policies, the added
  context and the response, as data. Each statement is asked in an engine of its own, so it has the
  limits of one run, and its time, tokens and cost are kept with the check and not counted as the
  harness's. No verdict counts as not met. The case's hash covers the judge and its settings, so
  results from different judges are not compared. The reason can quote the response and is cleared
  with it.

## Releases

`releases.py` decides which revision each stage runs. See [ADR 0004](adr/0004-releases.md).

- The `releases` table is the history, and the latest entry for a stage is what the stage runs. There
  is no second place that could disagree with it.
- A change holds the harness's row and names what it replaces. If someone else got there first it is
  refused with `stage_changed`.
- The checks behind the Releases page run again inside that transaction, so the page cannot be used
  to get past them. The release keeps the figures it was allowed on.
- `POST …/runs` takes a `stage`. The run keeps both the stage and the revision it resolved to.

## Access keys

Applications call `POST /v1/harnesses/{id}/runs` in `public_api.py` with an access key. See
[ADR 0005](adr/0005-access-keys.md). `launch.py` starts these runs and those of the Playground alike,
so both get the same checks.

- A key is for one stage of one harness. That route reads only the key, and every other route reads
  only the session cookie, so neither works in place of the other.
- Only the SHA-256 of a key is stored. Making or revoking one is in the audit log and takes the
  permission to release to its stage.
- The answer leaves out tool calls, policy decisions and reasoning. They are in the trace, which names
  the key.
- What needs a person's approval is declined at once. What a policy escalates waits for a reviewer,
  and a streamed call gets a `waiting` event then.
- `GET …/runs/{run_id}` finds only runs that the same key started. It is counted apart from starting runs.

## Repeated calls

A call with an `Idempotency-Key` runs once in 24 hours (`idempotency.py`). See
[ADR 0007](adr/0007-idempotent-calls.md).

1. One `INSERT … ON CONFLICT` into `idempotent_calls` claims the call and commits. Of calls that arrive
   together, one gets the claim. The others find its row and are answered from it.
2. The run starts, without a connection. A heartbeat every 5 seconds shows that its process is alive. After
   60 seconds without one, a repeat takes the claim over and runs.
3. The answer is encrypted and saved in the same transaction as the record of the run, before the caller
   gets it.

A refusal before the run, or a server that stops, gives the claim back. What is stored is the answer the
caller got and keyed hashes of the name and the body, never the prompt. Rows older than 24 hours count as
gone, and each server deletes them every 5 minutes.

## Background runs

With `"background": true` a call gets a `202` and the id of its run (`background.py`). See
[ADR 0008](adr/0008-durable-work.md). The rows of `background_runs` are the queue, and `core/queue.py` hands them
out.

1. The call is checked as if it ran now, and the row keeps the revision it would run. With an
   `Idempotency-Key`, the `202` that repeats get is saved in the same transaction as the row.
2. A process takes the oldest row of a workspace that has a free place in it, and checks everything again. The
   input is stored as it was given, so the policies are those of the server that runs it.
3. `Runner` runs it like any other, with the id of the row. A background run and one that somebody watches
   share the workspace's limit of runs at a time.
4. The record of the run, the encrypted answer and the end of the row are one transaction, which first looks
   whether the row still belongs to this process. If not, nothing is written. The answer takes the place of the
   input.

- **Stopping one writes that down first**, with a record that holds no more than what is known. The process that
  runs it finds out at once, or within 5 seconds if it is another, and adds its steps and counts to that
  record. If an answer arrives in between, the run stays stopped.
- **An interrupted run has empty counts** in its trace, because the process that had them is gone. Its time
  goes from when it was first started until it was found, so it includes the time without a server.
- **A key that was revoked starts nothing more.** What still waits ends as `cancelled`, `access_key_revoked`. A key
  that expired is no reason to: its call was allowed when it was made.
- **A run is not taken by a server that lacks its key**, which happens while a key is being replaced. It waits for one
  that has it, for 24 hours at most.
- **Traces** says how many runs of a harness wait or go on. They are listed once they have ended.

## The TypeScript client

`sdk/typescript` is a client for this route, for servers on Node 20 or later. It has no dependencies.

- A client holds one key with its harness, as the key does. The stage is no option, since the key decides it.
- A run that failed throws, because its 200 is easy to take for success. The error holds the whole run.
- It tries again by itself only after refusals that ran nothing, or when an idempotency key makes a
  repeat harmless.
- Node's `fetch` gives up after 5 minutes of silence, before a reviewer has to answer. The client lifts
  that for its own calls, through the connection settings Node has now, so a proxy stays in use.
- A run in the background is started, waited for and cancelled by its id. Starting one always sends an idempotency
  key, so a lost answer can be asked for again. Ending the wait never stops the run. A run that has not ended has
  a type without an output.
- The waits of one client share the 60 looks a minute that a key has, and go on through 2 minutes without a server.
- Its types are compared with `frontend/openapi.json` when it is tested. Events of a stream are not all
  in that document, so `frontend/e2e/sdk.spec.ts` checks those against the real server.

## Data

| Table | Holds | Notes |
|---|---|---|
| `users`, `user_sessions`, `login_failures` | Accounts and sign-in | Argon2id passwords; only a hash of each session token |
| `workspaces`, `memberships` | Tenants and roles | At least one owner, enforced under a lock |
| `projects`, `project_members` | Harnesses with access of their own | A member belongs to the workspace; no deleting while harnesses are in it |
| `harnesses` | Name, latest revision number, archive state | |
| `harness_revisions` | One full configuration per save | Append-only by database trigger |
| `test_sets`, `evaluation_cases` | Test cases, by set | |
| `releases` | What each stage runs, and every change to it | Append-only by database trigger |
| `access_keys` | Keys of applications, as hashes | Kept once revoked, so runs still name them |
| `idempotent_calls` | Calls that may be repeated, with their encrypted answers | Deleted after 24 hours |
| `review_webhooks` | Where reviewers are told, encrypted, and what came of the last message | One per workspace |
| `harness_runs` | Steps and measurements of each run | Prompt, values and response only if the harness stores content |
| `audit_events` | Who did what | Append-only by database trigger; never holds configuration content |

A composite foreign key ties each revision to its harness's workspace, so a revision cannot belong
to a different tenant than its harness.

## Errors

Every failure has the same body. `code` is stable; `message` is for people.

```json
{ "error": { "code": "revision_conflict", "message": "…", "details": { "head_revision": 5 } } }
```

## The API document

`/openapi.json` describes the whole API and is always there. Any tool that reads OpenAPI can show it.
The page at `/docs` exists only outside production. Its script comes from another site, and here it could do
anything that the person signed in may do. The browser checks it against a fixed hash, and a content
security policy allows nothing else (`core/docs.py`). Its files are 2 MB, so there is no copy in this repository.

## Known limits

- **Runs that are compared go at the same time**, so models on one machine slow each other down, and one
  answer from each says little about which is better. Closing the tab loses the comparison. Its traces stay.
- **No hosted provider has answered a real run yet.** Claude, OpenAI, Azure and Gemini are tested against
  stand-ins that speak each API's format, since no paid key was available. Google's API accepted the shape
  of a full request before refusing its test key. The OpenAI adapters also ran against real llama.cpp and
  Ollama servers, with text and schemas. Those had a tiny untrained model, which cannot ask for tools.
- **A compatible server that refuses `json_schema`** cannot be used with a JSON response. Its refusal is
  shown. Use a free text response there.
- **Prices are known for the listed Claude, OpenAI and Gemini models**, at each provider's standard rate.
  Azure and compatible servers set their own, so their runs show no cost and a cost limit does not stop
  them. OpenAI models before GPT-5.5 and Gemini models before 3 are not listed.
- **Circuit breakers are per server process.** Each process has to see the failures itself, and makes its own
  trial call. A restart forgets them. Each keeps at most 10,000 models that failed last time.
- **The fastest strategy compares different requests.** Each model is timed on the ones it got, so a few
  long answers can make it look slow. It favours models that write less, and does not look at quality. The
  measurements are kept per server process, for 1,000 configurations, and a restart forgets them. A
  harness with few runs a day spends many of them on measuring. A run that a person stops is not counted.
- **A classifier can be wrong or be talked round**, and how often has not been measured here. Test cases can
  check which model answered. One that hangs uses up the run's time, up to the attempt timeout each time.
- **The cheapest strategy does not know which models take tools or schemas**, since the registry does not
  say. It also leaves out what a cache would save. A model that cannot do it fails and the next one is
  tried, or it answers worse, which only an evaluation shows.
- **Prices are copied by hand.** The Builder shows when they were checked. Announced changes are in the
  registry with their dates (`Price.from_date`), and apply by themselves.
- **Gemini does not report what it keeps in its cache.** From 12 January 2027 that costs extra on Gemini 4,
  so from then on all input that was not read from the cache is counted at the higher price.
- **The cost limit relies on estimated input tokens**, so a run can pass it slightly. It cannot stop a
  model whose price is not in the registry.
- **The key that encrypts API keys is in the server's settings**, so whoever can read both that file
  and the database can read them. `Vault` in `core/vault.py` is the place to plug in a key service.
- **Removing a key from a tool's answer looks for the exact text.** A server that sent it back
  reversed or encoded would get past that, so store keys only for servers you trust.
- **What a tool answers can try to steer the model.** A prompt injection policy on tool calls
  has a model look for that, but it can miss some, so give approval to tools that change things.
- **An evaluation that a restart cut off in a case that changes data does not go on**, since nobody can
  know whether the change was made. It keeps its results. Start it again when repeating them does no harm.
- **A score is a yes or no on one statement**, asked once. Asking the same model again can give
  another answer, and nothing measures how often yet.
- **Release bars belong to the revision**, so a revision that sets none is not held back. The Releases
  page says when that is so.
- **The latest finished evaluation of a test set counts**, even if cases were added, changed or removed since.
  The evaluation, the Releases page and the dialog that promotes say how many, but nothing is held back.
- **A run that lost text to a policy can only be run again by someone who knows the text.** Nobody can check that
  what they enter is what was sent.
- **An access key outlives the person who made it.** Revoke the keys someone may have copied when they
  leave. The Releases page shows who made each one.
- **A key's pace is counted per server process**, like the limit on concurrent runs, which keys share
  with the people in the workspace.
- **A call that is repeated runs again** unless it has an `Idempotency-Key`. With one it still does if the
  server died during the run, or the database failed at the moment the answer was to be saved, and more
  than a minute has passed. Tools may then be called twice.
- **Approvals and reviews wait in the server process**, so a restart loses them along with their run. A
  background run starts again and asks a reviewer again, also if one had already let it through.
- **Guardrails decided by code find text by its shape or spelling**, and can be got past by rewording.
- **A judge can be wrong or be talked round** by the text it judges. How often depends on the model,
  and has not been measured here. Check it with your own test cases before relying on it.
- **Reviewers are told through one webhook per workspace**, not by email and not one by one. The message can
  reach someone who may not review, who then only sees that a run waits. If the server stops, notices
  that were not sent yet are lost along with their runs.
- **Slack, Discord and Teams have not received a real notice yet.** The messages follow their documentation and
  are tested against stand-ins. **Send a test** shows whether the service took one.
- **A 5xx from a chat is taken to mean that nothing was posted.** If it was, the notice shows up twice.
- **A waiting run takes up one of the workspace's concurrent runs.**
- **If a run ends while a reviewer's answer is being saved**, the audit log keeps the answer although the
  run did not get it. The reviewer is told so.
- **Looking through a long text costs time.** 1 MB takes up to about 2 seconds of a thread for each policy,
  with text made for that, and other requests wait up to about 0.2 seconds of it. Ordinary text takes under
  10 ms for 100 kB.
- **Whoever made an access key can review the runs it starts**, since the server only knows the key.
- **Runs live in the server process**, except background runs. If it stops abruptly, any other run in progress
  ends without a record.
- **A background run that starts again starts from the beginning**, so models are paid for twice. If the
  database cannot take its record when it ends, it starts again too, or ends as interrupted after a tool that
  can change something.
- **A tool that is marked as only reading can be called again** when a background run starts again. Nothing checks
  that the mark is true.
- **The limit on waiting background runs is not exact.** Calls that arrive together can pass it by a few.
  The limit on concurrent runs is per process.
- **A warning near a limit changes nothing about the run.** It is in the trace and the Playground, and
  the usage page counts such runs. Nobody is told in another way.
- **Checking a response gives up after about two seconds.** That takes a schema whose definitions
  multiply, or one with very many choices.
- **Schemas with `pattern` cannot be run**, because checking one could stall the server.
- **The model registry is a hand-checked list, not a live lookup**, and covers Anthropic, OpenAI and
  Google. Other models are reported as unknown rather than guessed at. Update `SOURCES` when you
  recheck it.
- **Token counts are estimates** from average characters per token. Exact counts need the provider's
  counting endpoint. A finished run shows the provider's own counts.
- **Behaviour settings are instructions, not enforcement.** The preview shows the text they become.
- **The sign-in pause is per email**, so someone could lock another person out for its length. Put
  per-IP rate limiting in front of `/v1/auth` before opening the service to the internet. See
  [Behind a proxy](operations.md#behind-a-proxy).
- **No password reset, email verification or invitations.** A person must sign up before they can be
  added to a workspace.
- **Isolation is enforced in application code and foreign keys**, not Postgres row-level security.
- **Projects hold only harnesses.** API keys, fragments, the review channel and the audit log belong to the
  workspace ([ADR-0009](adr/0009-projects.md)).
- **The TypeScript client is not published**, and there is none for other languages. Applications install
  it from a file built in this repository.
- **The client's longer wait relies on how Node's own `fetch` finds its connections**, which Node does not
  document. It works on Node 20, 22, 24 and 26. A test fails if a later one changes that.
- **An access key only runs a harness.** The rest of the API works with a signed-in session only.
