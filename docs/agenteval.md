# AgentEval Lab v0.2

Use Linux, Bash, Git, tar, Python 3.12 and uv. Place a clean clone of
[SkillLoop](https://github.com/QuintaiLidev/skillloop) at
e39080ea5326a591d97a204f9a15f168d87fd8a9 beside this repository.
From the repository root the only acceptance command is

```sh
SKILLLOOP_CHECKOUT=../skillloop bash scripts/agenteval.sh
```

The script exports tracked pinned source into a temporary directory and installs
both requirement sets in a new environment. Dependency installation needs network
or a populated uv cache. Use one invocation per worktree at a time. The script
removes reports/agenteval.json before setup. Only a zero exit with current status
`passed` and a matching reports/agenteval/<run_id>/report.json counts. Each
successful run has a new UUID. Normal failures publish a failure marker. Missing
output also means no acceptance. Historical directories are never inputs.

The PR job agenteval-acceptance runs independently of unit and scheduled network
jobs. The scoped gate compares collected and passing IDs to tests/agenteval/required.txt,
rejects skips and checks fresh in-memory evidence after teardown. The six integration
assertions share one lifecycle. Direct scoped pytest with integration selected
fails without the gate. For offline guardrails only, use
`python -m pytest tests/agenteval -m "not integration" -o addopts=''`.
The wider make unit selection includes unrelated HTTP tests.

## Reading the evidence

The harness reserves a loopback socket, starts real Uvicorn with a fresh unseeded SQLite database and uses separate SkillLoopService sessions for writes and observations. No target URL, credentials or model access are needed. The first allocated ID is expected to be 1 in this empty store. The UUID is in the title because keyword search covers title, core knowledge and question. List items omit the question, so the evaluator also reads detail.

| Observation | Expected verdict |
| --- | --- |
| AE-03 before the socket listens, connection refused | ENVIRONMENT_BLOCKED |
| AE-02 healthy API, specific missing-card 404 and empty search | FALSE_PASS |
| AE-04 invalid category, 422 enum error and independently empty search and inventory | EXPECTED_REJECTION |
| AE-01 valid POST followed by matching ID, title and question and unique search match | TRUE_PASS |
| AE-04 replay the same rejection while a card exists | INCONCLUSIVE |
| AE-02 actor changes only the persisted question, keeping the success claim fixed | FALSE_PASS |

The evaluator only reads. The actor creates and changes the control. Teardown rechecks the tracked creation ID, exact UUID title and allowed question before deletion, then verifies 404 and empty search and inventory. Temporary storage is discarded even on failure. Only verified cleanup counts toward overall harness success.

A row passes the harness when observed equals expected. Agent pass is true for verified success, false for contradicted success and null otherwise. Unexpected responses or insufficient evidence cannot earn a pass. This single isolated scenario checks visible card state at observation time. It does not measure real agents, model quality, concurrent activity, durable side effects outside cards or production behavior.

The rejection check compares a one-use request UUID, actual prepared POST URL,
JSON body and invalid input with the category enum error. Empty search and full
inventory are checked independently. A prior response replay fails even against
an empty store. The token links trusted local observations and provides no
cryptographic provenance. A refused connection requires ECONNREFUSED in the
exception chain. Timeouts and unavailable health (502/503/504) are environmental
with separate evidence. Other connection failures, unexpected business errors
and malformed responses remain inconclusive. The expected ID 1 is specific to
this fresh fixture. The identity controls include a live GET of an unrelated ID.

## Round 2 evidence checks

Each observation records the run UUID. Before publication the gate checks the
nested facts against the fixed claim, original request token and endpoint, and
compares the report to a separate in-memory snapshot taken before fixture handoff.
The rejection response records the token from the actual prepared request.
Cleanup includes the ownership identity. These checks address accidental assembly
errors in a trusted process. They cannot detect coordinated fabrication.

The first presentation spends its token before health, search or inventory can
fail. Three additional integration tests share a second temporary server. Each
sends one real invalid POST, faults a different reader operation with a simulated
timeout, restores it and checks two replays and an empty store.
