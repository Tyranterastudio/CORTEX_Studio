# Using Cortex Studio

How to do each thing in the Studio. To install it, see the [README](../README.md).

- [Run a harness on a local model](#run-a-harness-on-a-local-model)
- [Run a harness on a Claude model](#run-a-harness-on-a-claude-model)
- [Run a harness on another provider](#run-a-harness-on-another-provider)
- [See what your harnesses did](#see-what-your-harnesses-did)
- [Compare models or revisions](#compare-models-or-revisions)
- [Let the cheapest model answer](#let-the-cheapest-model-answer)
- [Let the fastest model answer](#let-the-fastest-model-answer)
- [Let a small model sort the requests](#let-a-small-model-sort-the-requests)
- [Keep harnesses to some people](#keep-harnesses-to-some-people)
- [Share prompt text between harnesses](#share-prompt-text-between-harnesses)
- [Let a model use a tool](#let-a-model-use-a-tool)
- [Let the server store API keys](#let-the-server-store-api-keys)
- [Have someone else check a run](#have-someone-else-check-a-run)
- [Measure a harness](#measure-a-harness)
- [Release a revision](#release-a-revision)
- [Call a harness from your application](#call-a-harness-from-your-application)
- [Look back at runs](#look-back-at-runs)

## Run a harness on a local model

1. Install Ollama and a model, for example `ollama pull llama3.2`.
2. In the Builder, open **Models and routing**, choose **Ollama, on this machine** and pick a model.
3. Save, then open **Playground**.

The server finds Ollama at `http://127.0.0.1:11434`. Large models can take longer than the default
limits: raise the attempt timeout (60 s) under Reliability and the run time (120 s) under Execution
limits.

## Run a harness on a Claude model

You need an API key from the [Claude Console](https://platform.claude.com), which bills what you use.

1. Let the server [store API keys](#let-the-server-store-api-keys), once.
2. Under **Settings**, choose **Store a key**, for Claude models.
3. In the Builder, open **Models and routing**, choose **Anthropic**, a model and your key.
4. Save, then open **Playground**.

Each run shows an estimated cost, from the tokens the API reported and its list prices. Set a cost
limit under **Execution limits** to stop a run before a call that could pass it. An evaluation runs
every test case, so it costs as much as all of them together.

If runs follow each other within five minutes or call tools, turn on **Cache the start of the prompt**
for the model. The run then shows how much of its input came from the cache.

Thinking uses output tokens too. If a run ends before its answer, raise the output limit.

## Run a harness on another provider

OpenAI, Google Gemini and Azure work the same way: store a key for them under **Settings**, then choose
the provider, a model and the key in the Builder. For Azure, also give your resource's address, such as
`https://your-resource.openai.azure.com`, and use the deployment's name as the model.

For any other server that speaks OpenAI's Chat Completions, such as vLLM, LM Studio, llama.cpp or a
gateway, choose **OpenAI-compatible** or **Self-hosted** and give its base URL. The key is optional. An
address on your own machine or network has to be allowed first, for example with
`TYR_MODEL_PRIVATE_HOSTS=["127.0.0.1:1234"]` in `backend/.env`.

For the OpenAI (GPT-5.5 and newer) and Gemini models in the registry, the Builder shows limits and list
prices, runs show an estimated cost, and a cost limit works. For any other model, for Azure and for your
own server there is no price, so a cost limit cannot stop them.

## See what your harnesses did

A workspace opens on its **Overview**: runs, completion, time, tokens and estimated cost of the last 1 to
90 days, cost and time by model, the latest runs and evaluations, and what is in production. It can show
one project. Until something has run, it shows the steps to a first run instead.

## Compare models or revisions

In the **Playground**, write a message and choose **Compare** instead of **Run**. It goes once to each of
two to four models of the harness, or saved revisions, with the same values and earlier messages. The
answers appear side by side with their time, tokens, estimated cost, errors and a link to each trace.

A model you compare answers alone, without routing or fallback. Every run makes its own tool calls, so
a tool that changes data can do so once for each. The runs start together and count towards the
workspace's limit of runs at a time (4, `TYR_MAX_CONCURRENT_RUNS`). One that does not fit says so and
can be tried again.

## Let the cheapest model answer

Under **Models and routing**, choose **The cheapest that fits, then the next cheapest if it fails**. For
each request the server estimates what every model in the list would cost at list prices, and leaves out
those the request is too long for. Ollama counts as $0. A model whose price is not known is only tried
after the others. The trace shows the order, the estimates and what was left out.

## Let the fastest model answer

Choose **The fastest so far that fits, then the next fastest if it fails**. The server measures how long
each model takes until its answer is accepted, and picks the lowest median. A model with fewer than three
measurements goes first until it has them, so slow models answer too at the start, and again a day later.
The trace shows each time, how many measurements it rests on and what was left out.

## Let a small model sort the requests

Choose **By category, which a model picks**, then **Start with simple and complex**, or describe two to
eight categories of your own. For each request, the model that sorts picks one, and the model of that
category answers. If sorting fails or the model is not sure, the default category counts. Its model also
answers when the chosen one fails.

Sorting is one more model call, which counts towards the run's limits. A request can be worded to get
another category, so use this to spend well and not to decide what someone may do.

## Keep harnesses to some people

Under **Settings**, an owner or admin creates a project and chooses its members. Someone's role in a project
counts there instead of their role in the workspace. A private project and its harnesses are hidden from
everyone else, except owners and admins. Put a harness in a project when you create it, or later with
**Move to a project** in its menu. API keys, fragments and review notices still belong to the whole
workspace, so a notice in your team's chat also names a private harness.

## Share prompt text between harnesses

Under **Fragments**, write text that several harnesses need, such as a refund policy. In a harness, add
it under **Instructions** and write `{{> refund-policy}}` where it should go. The harness keeps the
revision it has. When a newer one is out, the Builder shows what changed and lets you take it.

## Let a model use a tool

Under **Tools**, give a tool a name, a description, its inputs and an HTTP address, then save. The
Playground can call it alone under **Test a tool**. Use a model that supports tools, such as
`qwen3`. Tools marked "Every call" wait for you to approve each call in the Playground.

The server refuses to call private addresses, including your own machine. To allow one, name it in
`backend/.env` and restart: `TYR_TOOL_PRIVATE_HOSTS=["localhost:3000"]`.

A tool that needs an API key uses one stored under **Settings**, chosen in the tool.

## Let the server store API keys

Keys are stored encrypted, so the server first needs a key of its own to encrypt with. Once:

1. In `backend`, run `uv run python -m tyrantera.core.vault`.
2. Put the line it prints in `backend/.env`, and keep a copy somewhere safe. With Docker, use `.env`
   next to `compose.yaml` instead.
3. Restart the server.

Then store the API keys under **Settings**. Each key belongs to one server
and is never sent anywhere else. If you lose the server's key, the stored API keys cannot be read and
have to be entered again.

To replace the server's key, move the old one to `TYR_OLD_SECRET_KEYS=["…"]`, set the new
`TYR_SECRET_KEY`, restart, and run `uv run python -m tyrantera.harness.rekey` in `backend`. When it
reports that nothing was unreadable, remove the old one. Wait a day with that if applications send an
`Idempotency-Key`: a repeat whose answer cannot be read any more is refused with `answer_unreadable`. Background
runs need the old key as long: without it one that waits is not run, and an answer is not shown.
Use a different key for each environment.

## Have someone else check a run

Under **Guardrails**, a policy can **Escalate to a reviewer**. When it finds something, the run waits up
to 10 minutes for another owner, admin or operator, who sees the text under **Reviews** and lets it
through or stops it. The audit log keeps who decided. It works for runs from the Playground and from
your applications. Nobody can review a run they started themselves, so add a second person under
**Settings** to try it from the Playground.

To tell reviewers outside the Studio, an owner or admin opens **Settings**, **Review notices**, and stores a
webhook address of Slack, Discord or Microsoft Teams, or of a server of your own. **Send a test** says whether
it works. The server [encrypts the address](#let-the-server-store-api-keys) like an API key. The message has the
harness, the policy and where it applied, whether a person or an application started the run, the time left
and a link. It never has the text or the reason. Set `TYR_PUBLIC_URL` so that the link opens for everyone.

A server of your own gets JSON, signed as [Standard Webhooks](https://www.standardwebhooks.com) describes, with
the key that is shown once when you store the address. Any library for that works, or a few lines:

```python
def is_ours(key: str, headers: Mapping[str, str], body: bytes) -> bool:
    sent_at = headers["webhook-timestamp"]
    signed = f"{headers['webhook-id']}.{sent_at}.".encode() + body
    mac = hmac.digest(base64.b64decode(key.removeprefix("whsec_")), signed, "sha256")
    expected = "v1," + base64.b64encode(mac).decode()
    fresh = abs(time.time() - int(sent_at)) < 300
    return fresh and hmac.compare_digest(expected, headers["webhook-signature"])
```

A notice can come twice if your answer got lost. It then has the same `webhook-id`.

## Measure a harness

Under **Evaluations**, add test cases: a message and what has to be true of the result. You can also
save a run from the Playground as one, or import a JSONL file with one case per line:

```json
{"name": "Greets", "values": {"user_message": "Hello"}, "checks": [{"kind": "contains", "text": "hello"}]}
```

Or import a CSV file with column names in the first row. `user_message` is required. `name`, `tags`,
`expect`, `contains`, `not_contains`, `equals` and `judged` are optional, and any other column has to be
a variable of the harness:

```csv
user_message,name,tags,contains
"My order is late, help",Late order,smoke;orders,sorry
```

Cases live in **test sets**. A harness can have several, such as a quick one for every change and a
thorough one for a release. You can copy a set with its cases and tags. Tags
narrow a list or a report down to some of its cases.

**Evaluate** runs every case of the chosen set against the saved revision, on the server, one at a time. The report
compares it with an earlier evaluation and with the release bars set in the Builder. When cases were added,
changed or removed since, the report and the Releases page say how many. Tools that need
no approval are really called; calls that need one are declined.

An evaluation survives a restart of the server. It keeps its results and goes on with the other cases. The
case that was under way is run again, unless it had called a tool that can change something. Then the
evaluation ends as interrupted and says why.

For what no text match can catch, such as tone or whether an answer is complete, use a check of the
kind **A model judges that**, with a statement like "It apologises and says what happens next". Choose
the model in the Builder, under **Evaluation**. Any model of the harness will do, including one in
Ollama. The report shows its reason. It is an opinion and can be wrong, above all from a small model,
so read some of them before you trust the pass rate.

## Release a revision

**Releases** shows what runs in staging and in production. Put a revision in staging, try it, then
promote it. Production only takes the revision that is in staging. If that revision sets release bars,
it has to be evaluated and to clear them on every test set it was evaluated on. A revision without
bars is not held back.

**Roll back** puts back a revision that production has run before, without evaluating it again.
Developers can change staging. Production takes an operator, an admin or an owner.

## Call a harness from your application

Under **Releases**, make an access key. It is shown once, and runs whatever is in one stage of one
harness. The page has a request in Python, JavaScript and curl to start from:

```sh
curl "http://localhost:8000/v1/harnesses/$HARNESS_ID/runs" \
  -H "Authorization: Bearer $TYRANTERA_KEY" \
  -H "Content-Type: application/json" \
  -d '{"values": {"user_message": "Hello"}}'
```

The answer has a `status`. A run that failed is still a `200`, with `output` null, an `error` for you
and the harness's `failure_message` for your user. Add `"stream": true` to get one JSON event per line
instead: `delta` events are provisional, and only the last one, `result`, holds the accepted response.

A guardrail that escalates makes the call wait up to 10 minutes for a reviewer, so set your timeout
above that. A streamed call gets a `waiting` event then.

To repeat a call safely, for example after a timeout, send an `Idempotency-Key` header: a name of your
own for this call, such as a UUID, 1 to 255 visible ASCII characters. Send the same one with the same body
again, and the harness does not run twice:

| The first call | A repeat gets |
|---|---|
| Has ended, also if the run failed | The same answer, with the header `Idempotency-Replayed: true` |
| Is still going | `409` `call_in_progress`. Ask again a little later |
| Had another body | `422` `idempotency_key_reused` |
| Was refused before it ran, or the server stopped during it | A run. After a crash this can take a minute |

- Such a run goes on when your connection closes, so that a repeat can get its answer. Without the header,
  closing the connection stops the run.
- A repeat with `"stream": true` gets only the `started` and `result` events.
- The answer is stored, encrypted, for 24 hours, also if the harness stores no content. Without the header
  it is not. After that, the same name starts a new run.
- To try a failed run again, use a new name. If the server stopped in the middle of a run, tools may
  already have been called.

For a run that takes long, add `"background": true`. The answer comes at once, as a `202` with the `id` of the
run, and the run survives a restart of the server. Look it up until `status` is no longer `queued` or
`running`:

```sh
RUNS="http://localhost:8000/v1/harnesses/$HARNESS_ID/runs"
curl "$RUNS" \
  -H "Authorization: Bearer $TYRANTERA_KEY" \
  -H "Content-Type: application/json" \
  -d '{"background": true, "values": {"user_message": "Hello"}}'
curl "$RUNS/$RUN_ID" -H "Authorization: Bearer $TYRANTERA_KEY"                 # how it stands
curl -X POST "$RUNS/$RUN_ID/cancel" -H "Authorization: Bearer $TYRANTERA_KEY"  # stop it
```

- What you send is stored, encrypted, until the run has ended, and the answer with its `output` for 24 hours
  after that, also if the harness stores no content. The server needs a
  [key of its own](#let-the-server-store-api-keys) for that and refuses with `no_secret_key` without one.
- What can refuse a call does so before the `202`. The revision that is in the stage then is the one that runs.
- If the server stops during it, the run starts again, up to three times. That can call the model and tools that
  only read again, and ask a reviewer again. If a tool that can change something was called, it ends as `failed`
  with `interrupted` instead.
- With an `Idempotency-Key`, a repeat gets a `202` with the same run, as it is by then.
- Stopping a run that has ended changes nothing. A run without `background` cannot be stopped this way.
- A run that waits when its access key is revoked ends as `cancelled`, and one that waits for 24 hours as `failed`
  with `waited_too_long`. At most 1,000 may wait in a workspace (`too_many_waiting`).

To look up a run later, `GET /v1/harnesses/$HARNESS_ID/runs/$RUN_ID` with the same access key gives the
same answer. Unless it was a background run, its `output` is null when the harness does not store content, and it is only
found once it has ended. Only runs that this key started are found. This does not count as a run. It has a pace of its own: 60 a minute, or the
key's own if that is higher.

Refusals have a status of their own: `401` for a key that is unknown, expired or revoked, `404` when
nothing is in the stage, and `429` when the key or the workspace has too many runs. After `rate_limited`,
wait for the seconds in `Retry-After`.

From TypeScript or JavaScript, use the client in [sdk/typescript](../sdk/typescript/README.md) instead. It
throws when a run failed, waits long enough for a reviewer, and repeats only what is safe to repeat.
It is not published to npm: build it from this repository.

Keep keys on a server. To replace one, make a second, switch your application over, then revoke the first.

## Look back at runs

**Traces** shows where the time of each run went, and what all runs add up to. Prompts and responses
are stored only if you turn that on under **Observability** in the Builder. Runs are kept for the
number of days set there.

**Run again**, on the trace of a run whose content was stored, sends the same values and earlier messages to
the same revision and shows the new answer beside the recorded one. It is not a playback: the model is asked
anew, so the answer can differ, and tools run again. A value that is sensitive, or that a policy took text out
of, was not stored whole, so you enter it again. **Save as test case** is there too. A run whose content was not
stored cannot be run again.
