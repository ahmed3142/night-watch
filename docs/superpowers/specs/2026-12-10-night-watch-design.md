# Night Watch: design

Status: approved 2026-12-10 18:20 BST. Source of truth for behaviour: the organizer PDFs (text copies in `hackathon_materials/problem_statement.txt` and `hackathon_materials/rule_language.txt`). This doc records how we implement them and every call we made where they are silent.

## Intent

Byte City Bank's grader streams simulated "nights" of banking events at `POST /decide` and compares every response field with the one correct answer. Marks: facts 18, rule engine 14, concurrency 12, out-of-order 12, Taka 12, ledger 10, idempotency 9, validation 7, isolation 6. The service must be correct, deterministic, fast (8 s hard limit per request) and up for 48 h after 22:00 on 10 Dec.

- **Goals:** exact responses; never time out; never crash; same night → same answers.
- **Non-goals:** a judged frontend, persistence across restarts, horizontal scaling.
- **Anti-goals:** our own fraud heuristics (the spec says they make answers wrong); letting the LLM decide anything except the translation of rule text.

## Approaches considered

1. **LLM translates, code decides (chosen).** An LLM turns each rule's English into the compiled-rule JSON of Rule Language §1.1; deterministic code validates it and runs everything else. Accurate on free wording; one external dependency, mitigated by caching and retries.
2. **Hand-written parser only.** No dependency, but grouping in free English ("on top of both of those either …") is brittle; a miss silently costs marks on every event the rule touches.
3. **LLM decides each event.** Not exact, not repeatable, slow. Rejected.

The user supplied an OpenAI key, so the compiler uses the OpenAI API. The model is picked by our own eval (accuracy first, then p95 latency under ~3 s).

## Stack

Python 3.12, FastAPI, uvicorn with **one worker** (all state is in memory and must be shared), `openai` SDK (async). Railway, Singapore region, always-on. No database.

## Module layout

```
app/
  main.py        FastAPI: GET /health, POST /decide, GET / (optional console), GET /api/state
  model.py       constants: event types, money-in / money-out sets, enums, timestamp parsing
  validate.py    validate_event(obj) -> error code | None   (schema-level 400s)
  facts.py       built-in facts + every feature of the keyword table; is_graded_fact(name)
  evaluator.py   eval_condition(cond, resolve) -> bool; leaf_facts(cond); run_rules(...)
  compiler.py    compile_ruleset(ruleset) -> CompiledRuleset   (LLM + checks + cache)
  prompt.py      the compiler's system prompt (rule language + keyword table + examples)
  engine.py      Session state and the decision pipeline: process(event) -> (status, body)
  sequencer.py   per-session ordering buffer, gap timeout, duplicates, stale, mismatch
tests/           pytest unit tests + tests/replay.py (Night 0 replay against any base URL)
evals/           compiler golden cases + runner
```

## Request handling (main.py → sequencer → engine)

1. Body not JSON / not an object → `400 MALFORMED_JSON`.
2. `validate_event` → `400 MISSING_FIELD | INVALID_FIELD | UNKNOWN_TYPE`.
3. Not `SESSION_START` and session unknown → `400 UNKNOWN_SESSION`.
4. Money event whose `account_id` is not in `config.accounts`, or an `INTERNAL` transfer whose `counterparty.account_id` is not → `400 UNKNOWN_ACCOUNT`.
5. 400s change nothing and are not stored: the seq keeps its turn.
6. Hand to the session's sequencer, which returns the stored or new response.

### Validation details (validate.py)

- Required envelope: `session_id` (str), `seq` (int ≥ 1), `type` (str), `ts`, `received_at` (timestamps).
- `type` not a known event type → `UNKNOWN_TYPE`.
- Required fields per type, from Problem Statement §7.3. Every listed field is required. `memo` is optional and may be null. `counterparty.first_seen`'s key is required but may be null.
- Absent or null → `MISSING_FIELD`. Wrong type or impossible value → `INVALID_FIELD`.
- `INVALID_FIELD` covers:
  - ints that are not ints (`True` is not an int; `5.0` is not an int);
  - `amount` ≤ 0;
  - negative day counts or `avg_monthly_out`;
  - an unknown enum (`rail`, `entry_mode`, `segment`, `age_band`, `verdict`);
  - a malformed timestamp (must match `^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$` and be a real date-time);
  - `first_seen` neither null nor a real `YYYY-MM-DD`;
  - `received_at` earlier than `ts`.
- Nested blocks are validated field by field:
  - customer: `id`, `segment`, `age_band`, `account_age_days`, `last_active_days`, `avg_monthly_out`, `home_geo`;
  - counterparty: `account_id`, `bank`, `name`, `first_seen`;
  - merchant: `id`, `category`, `country`;
  - beneficiary: `account_id`, `bank`, `name`;
  - SESSION_START `config`: `night_start`, `night_end`, `hold_capacity_per_hour` (int ≥ 0), `gap_timeout_ms` (int > 0), `accounts` (`account_id`, `customer_id`, `balance` int ≥ 0), `rules` (object).
  - RULES_UPDATE: `rules` (object).
- Unknown extra fields are ignored.

### Ordering (sequencer.py)

State per session: `next_seq`, `pending{seq → (fingerprint, event, future, deadline)}`, `done{seq → (fingerprint, status, body)}`, `given_up{seq}`, an `arrived` asyncio.Event, and a pump lock.

Fingerprint: canonical JSON (`sort_keys`, compact) of the event **without `received_at`**. Our call: a re-delivery may carry a new receive time, and no pipeline step uses it.

On a valid event with seq `s`:

| Case | Answer |
|---|---|
| `s` in `done` | Same fingerprint: replay the stored status and body. Different: `409 PAYLOAD_MISMATCH`. |
| `s` in `pending` | Same fingerprint: await the same future. Different: `409 PAYLOAD_MISMATCH`. |
| `s` in `given_up`, or `s < next_seq` | `409 STALE_SEQ`. |
| otherwise | Add to `pending` and wake the pump; await the future. |

The pump runs one at a time per session:

```
loop:
  if next_seq in pending: process it (engine), store in done, resolve future, next_seq += 1
  elif pending is non-empty: wait for next_seq to arrive, at most gap_timeout_ms from the moment
       we started waiting for this seq; on timeout: given_up.add(next_seq); next_seq += 1
  else: stop
```

`SESSION_START` creates the session, is stored as seq 1, and sets `next_seq = 2`. A duplicate SESSION_START replays its ACK. A different payload gets 409.

### Pipeline (engine.py), Problem Statement §10.2

**Non-money events:** ACK body `{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}`.

- RULES_UPDATE swaps the live ruleset to a new compile task. It is always ACKed. Our call: the expected answer is always ACK, so we never send 422.
- ANALYST_VERDICT applies §10.4.

**Money in** (SALARY_CREDIT, REMITTANCE_IN): credit, even if frozen. Answer `APPROVE`, `["NONE"]`, `[]`, `[]`, `balance_after`, an explanation, and no facts.

**Money out** (TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY):
1. Frozen → `DECLINE ["ACCOUNT_FROZEN"]`.
2. `available < amount` → `DECLINE ["INSUFFICIENT_FUNDS"]`. Both have `matched_rules []`, `actions []` and `facts {}`.
3. Otherwise await the live compiled ruleset. The wait is bounded by this event's deadline (arrival + 7.2 s). On timeout, use the previous ruleset, or the default if there is none.
4. Compute facts; run the rules.
5. HOLD with this clock-hour's final-HOLD count ≥ `hold_capacity_per_hour` → `APPROVE ["HOLD_CAPACITY_EXCEEDED"]`. `matched_rules` is unchanged.
6. Final DECLINE and any matched DECLINE rule has freeze → `actions [FREEZE]`, and the account is frozen for the rest of the night.
7. Apply the money:
   - APPROVE debits; an approved INTERNAL transfer also credits the receiver now.
   - HOLD reserves (debits available), records an open hold `{seq, account, amount, internal_to}` and increments the hour's count.
   - DECLINE does nothing.
   - Set `balance_after` (sender's available) and the explanation.

**Every processed event** is appended to `history` as `(t_epoch, event)`: valid, non-duplicate, any decision, including RULES_UPDATE and verdicts.

**Analyst verdicts** (§10.4):
- The referenced seq is in `done`, its stored decision is HOLD and the hold is open:
  - FRAUD → release the reserve;
  - LEGIT → capture; on an INTERNAL transfer, credit the receiver.
- Otherwise there is no money effect.
- A FRAUD verdict whose referenced event is a processed TRANSFER adds its `counterparty.account_id` to `confirmed_fraud`, whatever we decided.

**Hour key:** the `YYYY-MM-DDTHH` of the event's `ts`, which is already in Dhaka time.

### Rules (evaluator.py), Rule Language §1.2–1.4

- Enabled rules are sorted by `(priority, id)`. Python string order is code-point order.
- For each rule, if `when` is true: append the id to `matched`, then stop if `stop` is set.
- No match → `default.decision`, `[default.reason]`.
- **Combination (spec is silent; our call, behind `COMBINE_MODE`):**
  - decision = most severe matched (DECLINE > HOLD > APPROVE);
  - reason_codes = matched rules' reasons in evaluation order, deduplicated, `NONE` dropped; `["NONE"]` if empty.
- Leaf semantics:
  - Missing or null fact → false for every op except `is_missing`, which is true.
  - `eq`/`neq` need the same JSON type. bool ≠ int; a type mismatch is false for both.
  - `gt`/`gte`/`lt`/`lte` need ints, not bools.
  - `in`/`not_in`: an element of a different type never equals the fact; an empty list gives in false and not_in true.
  - `contains_any`: the fact must be a str; NFC-normalize and `lower()` both sides; substring test. Empty list → false. An empty-string element matches any present string.
- Groups: empty `all` → true; empty `any` → false; `not` inverts.
- A fact outside the keyword table is always missing.

### Facts (facts.py), Rule Language §1.5–1.6 and §2

`facts` in the response holds every built-in or feature keyword read by any **enabled** rule of the live ruleset. It covers all rules, not only the ones evaluated before a stop. Values are null when missing. `event.*` and undefined names are excluded.

**Built-ins** (money-out events only):
- `account.balance`: available balance before this event.
- `txn.hour`: hour of `ts`.
- `txn.geo_is_home`: only events carrying `geo` (TRANSFER, MFS_CASHOUT); `geo == customer.home_geo`.
- `txn.amount_pct_of_monthly_avg`: `amount*100 // max(1, avg_monthly_out)`.
- TRANSFER only:
  - `counterparty.is_new`: `first_seen is None`.
  - `counterparty.first_seen_days`: Dhaka date of ts − first_seen, in days; missing when null.
  - `counterparty.confirmed_fraud`: bool.
  - `counterparty.mins_since_beneficiary_add`: floor minutes since this customer's latest earlier BENEFICIARY_ADD with `beneficiary.account_id == counterparty.account_id`; missing if never.

**Features:** one table-driven implementation. A spec has these parts:
- **Kind:** `count | distinct | sum | max | latest_field | mins_since`.
- **Event types**, plus an optional **filter**.
- **Key:** account = `account_id`, customer = `customer.id`, card = `card_id`, device = `device_id`, payee = `counterparty.account_id`.
- **Window** W in minutes, over `[t−W, t]` inclusive. Latest/mins-since features have no window.
- **Include current:** whether the current event counts.
- **Empty value:** 0 or missing.

Rules from §1.6:
- If the current event has no key value, the feature is missing.
- Past events without the key never count.
- Sums skip events without `amount`.
- Minutes are floored.

`OUT4` = TRANSFER, MFS_CASHOUT, CARD_TXN, BILL_PAY.

| keyword | kind | types / filter | key | W | cur | empty |
|---|---|---|---|---|---|---|
| f.agents_90m | distinct agent_id | MFS_CASHOUT | account | 90 | yes | 0 |
| f.bills_20m | count | BILL_PAY | account | 20 | no | 0 |
| f.card_30m / card_cnt_5m / card_count_10m / card_txn_15m | count | CARD_TXN | card | 30/5/10/15 | no | 0 |
| f.card_max_120m | max amount | CARD_TXN | card | 120 | yes | missing |
| f.card_max_30m | max amount | CARD_TXN | card | 30 | no | missing |
| f.cash_count_60m | count | MFS_CASHOUT | customer | 60 | no | 0 |
| f.cash_max_45m | max amount | MFS_CASHOUT | account | 45 | no | missing |
| f.cashouts_10m | count | MFS_CASHOUT | account | 10 | no | 0 |
| f.cp_senders_30m | distinct account_id | TRANSFER | payee | 30 | yes | 0 |
| f.cust_amt_60m | sum amount | TRANSFER, LOGIN | customer | 60 | no | 0 |
| f.dev_big_60m | count, amount ≥ 10000 | TRANSFER, MFS_CASHOUT | device | 60 | no | 0 |
| f.dev_fail_30m | count, success == false | LOGIN | device | 30 | no | 0 |
| f.dev_people_60m | distinct customer.id | LOGIN, TRANSFER | device | 60 | no | 0 |
| f.devices_60m | distinct device_id | LOGIN | customer | 60 | no | 0 |
| f.failed_25m, f.failed_logins_{20,30,45,60}m | count, success == false | LOGIN | customer | N | no | 0 |
| f.last_memo | latest → memo | TRANSFER | account | – | no | missing |
| f.last_out_memo | latest → memo | TRANSFER, MFS_CASHOUT | account | – | no | missing |
| f.last_reset_method | latest → method | PASSWORD_RESET | customer | – | no | missing |
| f.mins_since_device_change | mins since latest | DEVICE_CHANGE | customer | – | no | missing |
| f.mins_since_fail | mins since latest, success == false | LOGIN | customer | – | no | missing |
| f.mins_since_login | mins since latest, success == true | LOGIN | customer | – | no | missing |
| f.mins_since_out | mins since latest | OUT4 | account | – | no | missing |
| f.mins_since_reset | mins since latest | PASSWORD_RESET | customer | – | no | missing |
| f.mins_since_sim_swap | mins since latest | SIM_SWAP | customer | – | no | missing |
| f.new_device | latest → new_device_id | DEVICE_CHANGE | customer | – | no | missing |
| f.out_cnt_60m, f.out_count_{10,15,20,25,30}m | count | OUT4 | account | N | no | 0 |
| f.out_new_sum_90m | sum amount, first_seen missing/null | TRANSFER | account | 90 | no | 0 |
| f.out_sum_30m_inc | sum amount | OUT4 | account | 30 | yes | 0 |
| f.out_sum_{15,30,60,90}m | sum amount | OUT4 | account | N | no | 0 |
| f.payers_60m | distinct account_id | TRANSFER | payee | 60 | no | 0 |
| f.senders_15m | distinct account_id | TRANSFER | payee | 15 | yes | 0 |
| f.senders_to_cp_60m | distinct account_id | TRANSFER | payee | 60 | yes | 0 |
| f.small_card_10m | count, amount ≤ 100 | CARD_TXN | card | 10 | no | 0 |
| f.tr_max_60m | max amount | TRANSFER | account | 60 | no | missing |

For latest/mins-since features, "latest earlier" is the latest matching event in history. For `last_memo`-style features, that latest event's field decides: missing or null → missing.

## Compiler (compiler.py + prompt.py)

**Input:** a ruleset. **Output:** `CompiledRuleset(default, rules=[CompiledRule(id, priority, enabled, when, decision, reason, freeze, stop)])`.

1. **Cache.** The key is the exact rule text, so the same text is never sent twice.
2. **Translation.** Every uncached, enabled rule gets one LLM call; calls run in parallel, with JSON output and temperature 0 where the model allows it.
   - The system prompt holds Rule Language §1.3–1.7 and §2 verbatim, the Night 0 example with its compiled answer, and extra guidance:
     - enum plain words map to exact values ("aged 60 or more" means `age_band eq "60+"`, not a number);
     - typed values ("the number 1", "the string \"7000\"");
     - anything outside the table, or a window the table lacks, becomes fact `"UNDEFINED"`.
   - Prompt prefix caching applies automatically.
3. **Checks.**
   - The tree's shape is validated.
   - Ops must be known.
   - Fact names are kept as given. A name outside the table simply reads as missing.
   - On a parse or shape error: one retry with the error appended.
4. **Outcome cross-check.** Strip quoted strings, then match the fixed outcome words with regexes:
   - decision stems: approv / hold / held / declin;
   - the five reason phrases plus "no fraud reason";
   - freeze: `freez`;
   - stop: "further rules" means stop; "the rest" means continue.
   - Where the regex finds exactly one answer, it overrides the LLM; disagreements are logged.
5. **Failure.** A rule that still fails compiles to `when = {"fact": "UNDEFINED", "op": "eq", "value": 0}` (never matches) with no facts. The other rules stay live.
   - Our call: graded by effect, partial beats reverting.
   - A whole ruleset that fails keeps the previous ruleset (Rule Language §1.8), or no rules after SESSION_START.
6. **Latency.** SESSION_START and RULES_UPDATE answer ACK immediately; compiling runs in the background. Each call has a 6 s timeout, with one retry if the deadline allows.
7. **Should:** self-consistency, i.e. two parallel samples per rule; on disagreement a third call breaks the tie.

## Testing

- **Unit tests (TDD for core logic):** validation, evaluator leaf semantics, each feature kind and the window edges, pipeline steps 1–7, verdicts, capacity, freeze, INTERNAL credits.
- **`tests/replay.py`:** replays `tests/fixtures/night0.json` against a base URL, honouring waves. An `ooo` block's events are sent concurrently in the given order with a ≤100 ms stagger. It diffs status, decision, reason_codes, matched_rules, actions, balance_after and each facts value.
- **Property test:** synthetic nights (built by a generator) with rushes of about 30 same-account debits, duplicates, drops and late copies. Running a night shuffled and concurrent must give responses identical to running it in order. Invariants: balances never go negative; ledger sums match.
- **Compiler eval:** `evals/compiler_cases.jsonl`, 30+ cases of English rule → expected AST. Cases cover every op, nesting depth 3–5, typed values, enums, undefined facts, outcome-first wording and negation. Comparison is canonical, with the children of all/any sorted. The runner reports accuracy and p50/p95 latency per model.

## Optional console (Should, after freeze, 25 min, built with `/unslop:unslop`)

`GET /` is a read-only page polling `GET /api/state`. It shows sessions, the per-seq timeline (decision, reasons, balance) and each rule's English next to its compiled JSON. It is for the explanation video only; it never touches `/decide`'s path.

## Left to the builder

Explanation wording, log format, exact prompt phrasing, and which model wins the eval.

## Calls we made where the spec is silent (disclose in README)

1. Decisions combine as most-severe-wins; reasons in order, deduplicated, NONE dropped.
2. The duplicate fingerprint ignores `received_at`.
3. Never 422: always ACK and compile in the background; a rule that fails compiles to "never matches".
4. The gap timer starts when the pump begins waiting for that seq.
5. `received_at < ts` → INVALID_FIELD.
