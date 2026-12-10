# Night Watch

A real-time fraud rule engine for Byte City Bank (BYTE CITY AI Hackathon, RUET CSE Fest 2K27, Mission 01).

The risk desk speaks its fraud rules in English and replaces them mid-night. Night Watch translates each rule into the exact rule language with an LLM. Plain Python code then applies the rules to every event of the night, in order, exactly once, with a correct ledger.

- **Live service:** `https://night-watch-production-3aad1bb7.up.railway.app`
- **Graded API:** `GET /health`, `POST /decide`
- **Console (not graded):** `GET /` shows each night's rules as spoken beside the rules as enforced, a balance timeline, and the ledger.

## How a request flows

```
POST /decide
  │ 1. parse JSON                     → 400 MALFORMED_JSON
  │ 2. validate fields and types      → 400 MISSING_FIELD / INVALID_FIELD / UNKNOWN_TYPE
  │ 3. session and account checks     → 400 UNKNOWN_SESSION / UNKNOWN_ACCOUNT
  ▼
Sequencer (one per night)
  │ duplicate        → replay the stored answer (same seq, same payload)
  │ changed payload  → 409 PAYLOAD_MISMATCH
  │ skipped seq      → 409 STALE_SEQ
  │ otherwise wait in a buffer; process strictly in seq order;
  │ give up on a missing seq after gap_timeout_ms
  ▼
Engine: the bank's pipeline (Problem Statement §10.2)
  money in → frozen → funds → rules → hold capacity → freeze → apply and store
```

| File | Role |
|---|---|
| `app/main.py` | HTTP layer; one process, one worker, so all nights share in-memory state |
| `app/validate.py` | A declarative table of required fields and types per event type |
| `app/sequencer.py` | Ordering, gap timeout, duplicates, stale copies, payload mismatches |
| `app/engine.py` | Balances, holds, analyst verdicts, freezes, hourly hold capacity, ruleset swaps |
| `app/facts.py` | Every built-in fact and all 49 features of the keyword table, as one spec table |
| `app/evaluator.py` | Exact condition semantics: strict types, missing facts, `contains_any` with NFC + lower case |
| `app/compiler.py`, `app/prompt.py` | English rule text → compiled rule JSON |

## The rule compiler: the LLM translates, code decides

- **What the LLM does.** Each rule's text goes to an LLM (OpenAI) with the full rule language, the desk's speaking conventions and the keyword table. The LLM returns the compiled rule as JSON: `when`, `decision`, `reason`, `freeze`, `stop`. It never sees an event and never makes a decision.
- **Checks on what comes back.** Every node of the tree is validated. Anything the table doesn't define becomes `UNDEFINED` and reads as missing, as the spec requires. The outcome words are fixed by the spec, so the decision, reason, freeze and stop are also read with plain pattern matching. Where that matching is certain, it overrides the model.
- **Speed.** `SESSION_START` and `RULES_UPDATE` are answered `ACK` immediately and compile in the background. The first payment that needs the new rules waits for them, bounded by its own deadline. Results are cached by rule text.
- **Failures.** A compile that is late or fails never blocks a night. The engine falls back to the previous ruleset (Rule Language §1.8), or to the default.

**Accuracy.** 49 golden cases written to the desk's conventions, including Banglish and Bangla text, undefined windows, typed values and deep negation. gpt-4.1 compiled all 49 exactly in every live run, with a median of 1.1 s per rule (p95 1.7 s). The smaller models scored 46–48 out of 49. Every run is logged in `evals/results.md`; rerun with `python evals/run_compiler_eval.py`. The model is set with `NW_MODEL` (deployed: `gpt-4.1`).

## System design for a 48-hour unattended run

After submission the service runs for 48 hours with no redeploys while the grader streams many nights at once. Each mechanism below answers a specific way that could go wrong.

| Concern | Design | Where |
|---|---|---|
| Correctness of decisions | **Determinism boundary.** The LLM only translates English into the rule language. Every decision, fact and balance is computed by plain, pure code, so the same night always gets the same answers. | `compiler.py` vs `engine.py`, `facts.py`, `evaluator.py` |
| Ordering and isolation | **One sequencer per night**, like an actor: a single consumer processes that night's events strictly in seq order. Nights share nothing, so they never block or corrupt each other. | `sequencer.py` |
| Exactly-once effects over at-least-once delivery | **Idempotency cache.** Each processed seq stores its response with a fingerprint of the envelope and the type's listed fields. A duplicate replays the stored answer; a changed payload gets `PAYLOAD_MISMATCH`. | `sequencer.py` |
| The 8 s limit | **Deadline propagation.** Every request gets a budget of 6.2 s from arrival, leaving room for the network. A compile wait ends by the earliest deadline among all queued requests of that night, and missing seqs are given up in one step, however many there are. | `sequencer.py`, `engine.py` |
| Slow or failing LLM | **Compile on arrival, hedge, retry, degrade.** Rulesets are acknowledged at once and compiled in the background as soon as they arrive. A call slower than its p95 gets a hedged twin ("The Tail at Scale"), and transient API errors are retried with backoff and jitter inside the budget. If all of that fails, the night keeps the previous ruleset or the default. | `compiler.py`, `engine.py` |
| Bad or hostile input | **Never a 5xx.** Strict validation, every fact guarded, ASCII-escaped responses. A fuzz test sends raw bytes and 1,200 mutated events. | `validate.py`, `facts.py`, `main.py`, `tests/test_fuzz.py` |
| Memory over 48 h | **Bounded state.** A night is evicted 2 h after `SESSION_END`, or after 6 h without events. | `main.py` |
| Seeing problems without redeploying | **Observability.** A startup line, a warning for any request over 4 s, and a stats line every 60 s, also served at `GET /api/stats`: requests by status, slow requests, max latency, live nights, events stored and memory. | `main.py` |
| Reproducible builds | **Pinned dependencies,** the exact versions the tests ran on. One worker, so all of a night's state is in one process. | `requirements.txt`, `Dockerfile` |

## Testing

```bash
uv venv --python 3.12 .venv && uv pip install --python .venv -r requirements.txt
.venv/bin/python -m pytest -q                                  # unit + property tests, no network
.venv/bin/python tests/replay.py --base-url http://127.0.0.1:8000   # grader-style replay of Night 0
```

- **Unit tests** cover validation for every event type, operator semantics, every feature kind and window edge, the pipeline, verdicts, capacity, freezes, and the sequencer's out-of-order, duplicate, gap and stale paths.
- **Property test** (`tests/test_property.py`): generated nights delivered shuffled, concurrently and with duplicates must get exactly the answers they get in order, with balances that never go negative.
- **`tests/replay.py`** replays an organizer night file against any URL the way the grader does, waves included, and diffs every graded field. Night 0 matches 7/7 on the live service.
- **Fuzz test** (`tests/test_fuzz.py`): raw bytes, broken JSON and 1,200 randomly mutated events. Every answer is 200, 400 or 409 with a JSON body, and nothing hangs. It found that a huge but valid `seq` (2**70) could stall the server; that is fixed.
- **Load test** (`tests/load.py`): many practice nights at once, each event duplicated so the copies race, plus 30-request rushes on one account. 36 nights from 6 clients: 0 wrong answers, p99 under 80 ms locally. Against the live service: 15 nights and 264 requests, 0 wrong answers, slowest 717 ms.
- **Three independent audits** (HTTP contract, pipeline and rules, reliability) were checked against the spec. Every confirmed finding is fixed and has a regression test.

## Run locally

```bash
cp .env.example .env        # set OPENAI_API_KEY
set -a; . ./.env; set +a
.venv/bin/uvicorn app.main:app --port 8000 --workers 1
```

## Where the spec is silent: our choices

1. **Several matched rules, none stopping.** The final decision is the most severe matched one (DECLINE > HOLD > APPROVE). `reason_codes` are the matched rules' reasons in evaluation order, deduplicated, without `NONE` (`["NONE"]` if nothing is left). The switch is `COMBINE_MODE` in `app/evaluator.py`.
2. **Duplicate detection ignores `received_at`.** No pipeline step uses it, and a re-delivery may carry a new receive time.
3. **We never answer 422.** The expected answer to a ruleset is always `ACK`, so we acknowledge it and compile in the background. A rule that cannot be compiled never matches; the other rules of its ruleset stay live.
4. **The gap timer** for a missing seq starts when the first later event arrives. All missing seqs before it time out together, so five lost events cost one gap, not five. While the night is busy on an earlier event, a copy that arrives more than the gap plus 2 s after a later event is treated as a late copy (`STALE_SEQ`); §6.2 says late copies come at least 4 s after the give-up.
5. **`received_at` earlier than `ts`** is treated as `INVALID_FIELD`.
6. **Unlisted fields are ignored per event type.** A field counts only on the event types that define it (§7.3). A `device_id` on an `MFS_CASHOUT`, for example, reads as missing, and `event.*` names outside the keyword table are always missing.

## Known limits

- State lives in memory: a restart during the evaluation window loses the nights in flight. Because the engine is deterministic, a write-ahead log of accepted events, replayed at startup, would remove this; it is the next step.
- The compiler depends on the OpenAI API. If it's unreachable, the engine still answers in time, with the previous ruleset or the ruleset's default.
