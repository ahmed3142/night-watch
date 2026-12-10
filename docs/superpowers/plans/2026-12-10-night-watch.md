# Night Watch Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A deployed HTTPS service (`GET /health`, `POST /decide`) that enforces Byte City Bank's spoken fraud rules exactly, in order, idempotently, with a correct ledger.

**Architecture:**
- An LLM (OpenAI) compiles each English rule into the Rule Language JSON tree; deterministic Python evaluates it.
- One uvicorn worker holds all state in memory.
- A per-session sequencer serializes events by `seq`, handling gap timeouts, duplicates, stale copies and mismatches.
- The engine runs the §10.2 pipeline.

**Tech Stack:** Python 3.12, FastAPI, uvicorn, openai (async), pytest + pytest-asyncio, httpx. Railway (Singapore).

**Spec:** `docs/superpowers/specs/2026-12-10-night-watch-design.md`. Organizer text: `hackathon_materials/problem_statement.txt`, `hackathon_materials/rule_language.txt`. Golden night: `tests/fixtures/night0.json`.

## Global Constraints

- One process, one worker (`--workers 1`). Never add a second worker: state is in memory.
- Every `/decide` answer is within 8 s. The internal deadline per event is arrival + 7.2 s.
- Non-money ACK body is exactly `{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}`.
- Error body is `{"error": CODE}`:
  - 400: MALFORMED_JSON, MISSING_FIELD, INVALID_FIELD, UNKNOWN_TYPE, UNKNOWN_SESSION, UNKNOWN_ACCOUNT;
  - 409: PAYLOAD_MISMATCH, STALE_SEQ.
  - Never 422.
- Enums are upper case with underscores, exactly. Integers may exceed 32 bits. `bool` is never an int.
- Secrets only via the `OPENAI_API_KEY` env var. Model via `NW_MODEL` (default `gpt-4.1`). `.env` is gitignored.
- No fraud logic of our own. Rules decide; the spec's pipeline decides.
- Tests: `.venv/bin/pytest -q`. LLM calls are stubbed in unit tests.

## Review Focus

1. **A duplicate that arrives while the original is still buffered** must get the original's answer, not 409. Test: Task 7 `test_duplicate_while_pending_shares_answer`.
2. **The OpenAI call is slow or down when a money event needs the rules.** The event must still be answered before its deadline, using the previous ruleset or the default. Test: Task 6 `test_slow_compile_falls_back_before_deadline`.
3. **A rush of ~30 same-account debits arriving concurrently and shuffled.** Answers must equal the in-order run and no balance may go negative. Test: Task 8 `test_shuffled_equals_in_order`.
4. **Booleans where ints are expected** (`amount: true`, `seq: true`) and floats (`5.0`) are INVALID_FIELD. Test: Task 2 `test_bool_and_float_not_int`.
5. **A late copy of a given-up seq** gets 409 STALE_SEQ and leaves no history. A verdict naming it has no effect. Tests: Task 7 `test_gap_timeout_then_stale`; Task 6 `test_verdict_on_unknown_seq_no_effect`.

## Schedule (BST) and parallelism

| Time | Work |
|---|---|
| 18:30–18:55 | Task 1 (me). Deploy by 19:00. |
| 18:55–19:50 | Subagents in parallel: Tasks 2, 3, 4, 5 (separate files). Me: Tasks 6 and 7 against the interfaces below. |
| 19:50–20:15 | Task 8: integrate, Night 0 green, deploy, live replay. **Draft submission saved by 20:00–20:15.** |
| 20:15–20:48 | Task 9 (compiler eval and model pick, self-consistency), plus fixes from the property test. |
| 20:48 | **Feature freeze.** |
| 20:48–21:15 | Task 10 (console, `/unslop:unslop`, hard stop 21:15). Task 11 README. |
| 21:15–21:36 | Video recorded (user) and final submission. Monitor `/health` until 22:00. |

---

### Task 1: Walking skeleton, deployed (TDD-exempt: scaffold)

**Files:**
- Create: `requirements.txt` (fastapi, uvicorn[standard], openai, httpx, pytest, pytest-asyncio)
- Create: `.python-version` (`3.12`), `.env.example` (`OPENAI_API_KEY=`, `NW_MODEL=gpt-4.1`)
- Create: `railway.json`. Start command `uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`; healthcheck `/health`.
- Create: `app/__init__.py`, `app/main.py`
- Test: `tests/test_main.py`

**Interfaces:**
- Produces: `app.main:app` (FastAPI).
  - `GET /health` → `{"status":"ok"}`.
  - `POST /decide` → 400 `MALFORMED_JSON` for a non-JSON body or a non-object; otherwise the ACK body (temporary).

- [ ] **Step 1:** `uv venv --python 3.12 .venv && uv pip install --python .venv -r requirements.txt`
- [ ] **Step 2: Tests**:
  - `test_health` asserts 200 and `{"status":"ok"}`.
  - `test_malformed_json` checks that a `b"{bad"` body and a `b"[1]"` body both get 400 `{"error":"MALFORMED_JSON"}`.
  - Use `httpx.AsyncClient(transport=ASGITransport(app))`.
- [ ] **Step 3:** Implement. Read the raw body with `await request.body()` and parse it with `json.loads`, so FastAPI's own validation never answers. Reject `NaN` and `Infinity` (`parse_constant` raises), returning MALFORMED_JSON.
- [ ] **Step 4:** `.venv/bin/pytest -q` → pass.
- [ ] **Step 5: Deploy (`use-railway` skill).**
  - Create a Railway project and service; region Singapore.
  - Set `OPENAI_API_KEY` and `NW_MODEL` as variables.
  - `railway up`, then generate a domain.
  - `curl https://<domain>/health` → `{"status":"ok"}`.
  - Record the URL in `HACKATHON.md`.
- [ ] **Step 6:** Create the GitHub repo `night-watch`, private until submission. Commit and push.

### Task 2: Constants and validation (TDD)

**Files:**
- Create: `app/model.py`, `app/validate.py`
- Test: `tests/test_validate.py`

**Interfaces:**
- Produces in `app/model.py`:
  - `EVENT_TYPES: frozenset[str]` (the 15 types of §7.3);
  - `MONEY_IN = frozenset({"SALARY_CREDIT","REMITTANCE_IN"})`;
  - `MONEY_OUT = frozenset({"TRANSFER","MFS_CASHOUT","CARD_TXN","BILL_PAY"})`;
  - `ack_body() -> dict`;
  - `is_int(x) -> bool` (an int and not a bool);
  - `parse_ts(s: str) -> int` (epoch seconds; `ValueError` if not `^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$` or not a real date-time);
  - `@dataclass(frozen=True) CompiledRule(id: str, priority: int, enabled: bool, when: dict, decision: str, reason: str, freeze: bool, stop: bool)`;
  - `@dataclass(frozen=True) CompiledRuleset(version: str, default_decision: str, default_reason: str, rules: tuple[CompiledRule, ...])`;
  - `@dataclass(frozen=True) HistEvent(t: int, ev: dict)`.
- Produces in `app/validate.py`: `validate_event(obj: dict) -> str | None`. It returns `"MISSING_FIELD" | "INVALID_FIELD" | "UNKNOWN_TYPE"` or `None`. It does no session or account checks.

- [ ] **Step 1: Failing tests.** Fixture `tx()` returns a deep copy of `night0.json` delivery seq 6's event.
  - `test_night0_events_valid`: every delivery event in the fixture → `None`.
  - `test_missing_and_null`: `del amount` → `"MISSING_FIELD"`; `geo=None` → `"MISSING_FIELD"`; `customer.segment` absent → `"MISSING_FIELD"`.
  - `test_memo_optional`: `memo` absent → `None`; `memo=None` → `None`.
  - `test_first_seen_key_required`: key deleted → `"MISSING_FIELD"`; `None` → `None`; `"2026-13-01"` → `"INVALID_FIELD"`.
  - `test_bool_and_float_not_int`: `amount=True`, `amount=5.0`, `amount=0`, `amount=-1` and `seq=True` → each `"INVALID_FIELD"`.
  - `test_enums`: `rail="SWIFT"`, `customer.age_band="60"` and an ANALYST_VERDICT with `verdict="MAYBE"` → `"INVALID_FIELD"`.
  - `test_timestamps`: `ts="2026-12-10 23:20:00"`, `ts="2026-02-30T10:00:00+06:00"`, `ts="2026-12-10T17:20:00Z"` → `"INVALID_FIELD"`; `received_at` earlier than `ts` → `"INVALID_FIELD"`.
  - `test_unknown_type`: `type="WIRE"` → `"UNKNOWN_TYPE"`; `type` absent → `"MISSING_FIELD"`.
  - `test_session_start_config`: night0 seq 1 with `config.gap_timeout_ms` deleted → `"MISSING_FIELD"`; with `config.accounts[0].balance="x"` → `"INVALID_FIELD"`.
  - `test_extra_fields_ignored`: `tx()` plus `{"foo": 1}` → `None`.
- [ ] **Step 2:** Run `.venv/bin/pytest tests/test_validate.py -q` → FAIL (import error).
- [ ] **Step 3:** Implement as a per-type table of `(field, checker)`. Field lists are in spec §Validation details. Checkers: `str`, `int≥0`, `int>0`, `bool`, `ts`, enum set, date-or-null, nested block.
- [ ] **Step 4:** Run the tests → PASS.
- [ ] **Step 5:** Commit: `feat: event validation`.

### Task 3: Condition evaluator and rule runner (TDD)

**Files:**
- Create: `app/evaluator.py`
- Test: `tests/test_evaluator.py`

**Interfaces:**
- Consumes: `CompiledRule`, `CompiledRuleset` (Task 2).
- Produces:
  - `eval_condition(cond: dict, resolve: Callable[[str], Any]) -> bool`. `resolve` returns `None` for missing.
  - `leaf_facts(cond: dict) -> list[str]`: leaf fact names, first-seen order, deduplicated.
  - `@dataclass RuleResult(decision: str, reason_codes: list[str], matched_rules: list[str], freeze: bool)`.
  - `run_rules(rs: CompiledRuleset, resolve) -> RuleResult`.
  - Module constant `COMBINE_MODE = "SEVERITY"`. `freeze` is true iff the decision is DECLINE and some matched DECLINE rule has `freeze`.

- [ ] **Step 1: Failing tests.** Helper `R = lambda d: d.get`.
  - `test_type_strict_eq`: `{"fact":"counterparty.is_new","op":"eq","value":1}` with `{"counterparty.is_new": True}` → False.
  - `test_missing`: `neq` on a missing fact → False; `{"not": that}` → True; `is_missing` → True; `is_missing` on `0` → False.
  - `test_numeric`: `gte 50000` with 50000 → True; `gt 50000` → False; `gte 1` with fact `True` → False; `lt 5` with fact `"3"` → False.
  - `test_in_not_in`: `in []` → False; `not_in []` → True; fact `"1"` with `in [1]` → False and `not_in [1]` → True.
  - `test_contains_any`: fact `"Invest BONUS"` with `["bonus"]` → True; NFC: fact `"café"` with `["café"]` → True; `[]` → False; `[""]` with fact `""` → True; fact `5` → False.
  - `test_groups`: `{"all":[]}` → True; `{"any":[]}` → False.
  - `test_order_and_stop`: rules (prio 10 id "B" HOLD, prio 10 id "A" DECLINE stop) → `matched_rules == ["A"]`.
  - `test_severity_combine`: HOLD/ACCOUNT_TAKEOVER (continue), then DECLINE/MULE_ACTIVITY, then APPROVE/NONE, all match → decision `"DECLINE"`, reasons `["ACCOUNT_TAKEOVER","MULE_ACTIVITY"]`, matched in order.
  - `test_default`: nothing matches, default HOLD/CARD_TESTING → `("HOLD", ["CARD_TESTING"], [])`.
  - `test_disabled_skipped`; `test_freeze_only_on_final_decline`.
  - `test_leaf_facts`: the night0 R-ATO-02 tree (Rule Language §1.7) → `["f.mins_since_sim_swap","counterparty.is_new","event.amount","f.out_count_10m"]`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement per spec §Rules. Use `type(x) is bool` and `is_int`. For `contains_any`, apply `unicodedata.normalize("NFC", s).lower()`.
- [ ] **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit: `feat: rule evaluator`.

### Task 4: Built-in facts and features (TDD)

**Files:**
- Create: `app/facts.py`
- Test: `tests/test_facts.py`

**Interfaces:**
- Consumes: `HistEvent`, `parse_ts`, `is_int` (Task 2).
- Produces:
  - `@dataclass FactContext(available_before: int, confirmed_fraud: set[str])`.
  - `is_graded_fact(name: str) -> bool`: true for built-ins and table features only. Parameterized windows are allowed only for N ∈ {20,30,45,60} (failed_logins), {10,15,20,25,30} (out_count) and {15,30,60,90} (out_sum).
  - `make_resolver(ev: dict, t: int, history: list[HistEvent], ctx: FactContext) -> Callable[[str], Any]`. It resolves `event.<path>`, built-ins and features, and returns `None` for missing or undefined. It memoizes.

- [ ] **Step 1: Failing tests.** Helper `H(events)` builds `[HistEvent(parse_ts(e["ts"]), e)]`.
  - `test_night0_seq6`: history = fixture events seq 1–5 in seq order; current = seq 6; ctx available 80000. Assert `f.mins_since_sim_swap` 15, `counterparty.is_new` True, `f.out_count_10m` 0, `f.failed_logins_45m` 2.
  - `test_window_edges`: a failed login exactly 45:00 before counts; one at 45:01 before does not.
  - `test_current_counts_flags`: on a TRANSFER with empty history, `f.senders_15m` == 1, `f.senders_to_cp_60m` == 1, `f.cp_senders_30m` == 1, `f.payers_60m` == 0. `f.out_sum_30m_inc` equals the current amount.
  - `test_key_missing`: `f.card_30m` on a TRANSFER → None. `f.dev_big_60m` on an MFS_CASHOUT → None. A prior MFS_CASHOUT never counts for a TRANSFER's `f.dev_big_60m`.
  - `test_empty_values`: with no history, `f.tr_max_60m` → None, `f.out_count_10m` → 0, `f.mins_since_out` → None.
  - `test_cust_amt_skips_logins`: two logins plus a TRANSFER of 700 → 700.
  - `test_thresholds`: dev_big counts 10000 and not 9999; small_card counts 100 and not 101.
  - `test_last_memo`: the latest transfer has no memo → None, even when an older one has a memo.
  - `test_mins_floor`: an event 59 s earlier → `f.mins_since_out` == 0; 61 s → 1.
  - `test_builtins`:
    - `txn.hour` for 23:20 → 23;
    - `txn.geo_is_home` → None on a CARD_TXN;
    - pct: amount 15000 with avg 30000 → 50; avg 0 → amount×100;
    - `first_seen_days`: `"2026-12-01"` at 2026-12-10T00:30 → 9;
    - `confirmed_fraud` → False, and True when the payee is in ctx;
    - `counterparty.mins_since_beneficiary_add` → 12 for an add 12 min earlier, and None when the add was for another account.
  - `test_is_graded_fact`: `f.failed_logins_45m` True; `f.failed_logins_50m` False; `event.amount` False; `UNDEFINED` False; `account.balance` True.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement one `FeatureSpec` table (spec §Facts) and one generic `_feature(spec, ev, t, history)`. Distinct sets use `(type(v).__name__, v)` so values of different types differ.
- [ ] **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit: `feat: facts and features`.

### Task 5: LLM rule compiler and eval set (TDD for deterministic parts)

**Files:**
- Create: `app/prompt.py`, `app/compiler.py`
- Create: `evals/compiler_cases.jsonl`, `evals/run_compiler_eval.py`
- Test: `tests/test_compiler.py`

**Interfaces:**
- Consumes: `CompiledRule`, `CompiledRuleset` (Task 2).
- Produces:
  - `SYSTEM_PROMPT: str`.
  - `outcome_from_text(text: str) -> dict`, with keys `decision | None`, `reason | None`, `freeze: bool`, `stop: bool | None`.
  - `async compile_ruleset(ruleset: dict) -> CompiledRuleset`, which never raises.
  - Module-level `async def _llm_json(system: str, user: str, model: str) -> dict`; tests monkeypatch it.

- [ ] **Step 1: Failing tests:**
  - `test_outcome_regex_night0`: R-1's R-ATO-02 text → `DECLINE`, `ACCOUNT_TAKEOVER`, freeze True, stop True. R-2's R-ATO-02 → same. R-ATO-03 → `HOLD`, `ACCOUNT_TAKEOVER`, freeze False, stop False.
  - `test_outcome_ignores_quoted`: a memo condition `contains any of these, ignoring case: "decline it"` must not set the decision from the quoted text.
  - `test_compile_uses_llm_tree_and_regex_outcome`: stub returns a correct tree with `decision:"APPROVE"`; the regex finds DECLINE → the compiled rule's decision is `"DECLINE"`.
  - `test_garbage_never_matches`: stub returns `{}` twice → the rule's `when` evaluates False for any resolver, and the rule set still has the other rules.
  - `test_cache`: the same text compiled twice → stub called once.
  - `test_disabled_not_compiled`: stub not called for `enabled: false`.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement:
  - The prompt: Rule Language §1.3–1.7 and §2 verbatim from `hackathon_materials/rule_language.txt`, the Night 0 example and its answer, and the guidance list in spec §Compiler.
  - The output schema: `{"when": condition, "decision", "reason", "freeze", "stop"}`.
  - `_llm_json`: OpenAI chat completions with `response_format={"type":"json_object"}`, temperature 0, 6 s timeout, `AsyncOpenAI()` created once. Check the current SDK call shape with context7.
  - Per-text cache: a dict of text → task.
  - Shape validation, one retry with the error, then the never-match fallback.
- [ ] **Step 4:** Run → PASS.
- [ ] **Step 5: Eval set.** Write ≥30 lines `{"text", "expected": {"when","decision","reason","freeze","stop"}, "tags"}`, authoring each AST first and then its English strictly by §1.7. Coverage:
  - every op;
  - nesting of 3–5 levels;
  - typed values ("the number 1", "the string \"7000\"");
  - enums in plain words (RTGS, elderly, "aged 60 or more");
  - quoted Bangla and Banglish memo text;
  - undefined things (a risk score; failed logins in the 50 minutes before);
  - outcome-first and two-sentence wording;
  - "it is not the case that";
  - empty-list phrasing;
  - the 3 Night 0 texts.
- [ ] **Step 6:** `evals/run_compiler_eval.py --model gpt-4.1 [--model ...]` compiles each case live. It compares canonical trees (the children of all/any sorted by `json.dumps(sort_keys=True)`) and prints accuracy, failures and p50/p95 latency.
- [ ] **Step 7:** Commit: `feat: LLM rule compiler + eval set`.

### Task 6: Engine and decision pipeline (TDD)

**Files:**
- Create: `app/engine.py`
- Test: `tests/test_engine.py`

**Interfaces:**
- Consumes: Tasks 2–5. `compile_ruleset` is injected as `Session(..., compile_fn=compile_ruleset)` so tests can stub it.
- Produces:
  - `class Session(start_event: dict, compile_fn)`, with attributes `session_id` and `gap_timeout_ms`.
  - `async process(ev: dict, deadline: float) -> tuple[int, dict]`. `deadline` is `loop.time()`-based.
  - `snapshot() -> dict`, for the console.
  - `has_account(account_id) -> bool`.

- [ ] **Step 1: Failing tests.** Stub `compile_fn` maps texts to fixed `CompiledRuleset`s.
  - `test_night0_in_order`: the stub returns the §1.7 trees. Process fixture events 1–7 in seq order; every body equals the expected body on decision, reason_codes, matched_rules, actions, balance_after and facts.
  - `test_money_in_credits_frozen_account`.
  - `test_insufficient_funds_and_frozen_precede_rules`: `facts == {}`, `matched_rules == []`.
  - `test_hold_capacity`: capacity 1 and two HOLD-matching transfers in hour 23 → the 2nd is `APPROVE ["HOLD_CAPACITY_EXCEEDED"]` with matched_rules kept. A HOLD at 00:05 is a HOLD.
  - `test_verdicts`: HOLD 15000 (balance 65000):
    - FRAUD → 80000, and the payee is confirmed fraud for the next transfer;
    - LEGIT on another hold → stays debited, and an INTERNAL receiver is credited;
    - a repeated verdict → no change.
  - `test_verdict_on_unknown_seq_no_effect`.
  - `test_freeze_action_and_later_declines`: `actions == [{"type":"FREEZE","account_id":"A-113"}]`; the next debit is `ACCOUNT_FROZEN`; the next credit is APPROVE.
  - `test_internal_approve_credits_receiver`.
  - `test_slow_compile_falls_back_before_deadline`: the stub sleeps 10 s; `process` returns before `deadline` using the default.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement per spec §Pipeline. Facts output is `{name: resolve(name) for name in ordered union of leaf_facts over enabled rules if is_graded_fact(name)}`. The explanation looks like `"HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); facts: ..."`.
- [ ] **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit: `feat: decision pipeline and ledger`.

### Task 7: Sequencer and full `/decide` wiring (TDD)

**Files:**
- Create: `app/sequencer.py`
- Modify: `app/main.py`
- Test: `tests/test_sequencer.py`, `tests/test_main.py`

**Interfaces:**
- Consumes: `Session` (Task 6), `validate_event` (Task 2).
- Produces:
  - `class Sequencer(session: Session)`, with `async submit(ev: dict) -> tuple[int, dict]`;
  - `fingerprint(ev) -> str`;
  - in `main.py`, a module-level `SESSIONS: dict[str, Sequencer]`.

- [ ] **Step 1: Failing tests.** Sessions use `gap_timeout_ms` = 200 and a stub compile.
  - `test_ooo_reorders`: submit seq 4, then seq 3 after 50 ms, concurrently → seq 3 is processed first (check `history` order).
  - `test_duplicate_done_replays`: same seq and payload, with a different `received_at` → identical body.
  - `test_duplicate_while_pending_shares_answer`.
  - `test_payload_mismatch`: same seq with a different amount → `(409, {"error":"PAYLOAD_MISMATCH"})`.
  - `test_gap_timeout_then_stale`: seq 2 missing; seq 3 answers after ≈200 ms; seq 2 arriving later → `(409, {"error":"STALE_SEQ"})`.
  - main (httpx):
    - `test_unknown_session` → 400 `UNKNOWN_SESSION`;
    - `test_unknown_account`: a money event, and an INTERNAL counterparty → 400 `UNKNOWN_ACCOUNT`;
    - `test_invalid_does_not_take_turn`: an invalid seq 2 gets 400, then a valid seq 2 is processed normally.
- [ ] **Step 2:** Run → FAIL.
- [ ] **Step 3:** Implement the pump from spec §Ordering. Use an `asyncio.Lock` per session and an `asyncio.Event` that is set on every arrival. The gap wait is `wait_for(event.wait(), remaining)` in a loop until `next_seq` is in pending or the time runs out. In `main.py` the order is: parse → validate → SESSION_START creates the session (if new) → UNKNOWN_SESSION → UNKNOWN_ACCOUNT → `submit`.
- [ ] **Step 4:** Run the whole suite → PASS.
- [ ] **Step 5:** Commit: `feat: sequencer + /decide wiring`.

### Task 8: Night 0 replay, property test, deploy (verification)

**Files:**
- Create: `tests/replay.py` (CLI: `--base-url`, `--file`)
- Create: `tests/gen_night.py`, `tests/test_property.py`

- [ ] **Step 1: `tests/replay.py`.**
  - Fresh session id per run (suffix `-<uuid4 hex[:6]>`).
  - `seq` deliveries are sent one at a time.
  - The deliveries of an `ooo` block are sent concurrently, in file order, 50 ms apart.
  - Diff status and the graded fields; exit 1 on any diff.
- [ ] **Step 2:** `uvicorn` locally, then `python tests/replay.py --base-url http://127.0.0.1:8000 --file tests/fixtures/night0.json` → `7/7 deliveries match`. This calls the real LLM.
- [ ] **Step 3: `test_shuffled_equals_in_order`.**
  - Generator: 2 accounts, about 40 events. Include a rush of 30 transfers of 4000 from an account of 50000 (12 fit), a SIM swap, failed logins, a HOLD rule, a verdict, 3 duplicates and 1 mismatch.
  - Run once in order and once shuffled within blocks of 5 with concurrent submits. Assert equal bodies per seq, and that no `balance_after` is ever < 0.
- [ ] **Step 4:** Deploy with `railway up`, then run replay against `https://<domain>` → 7/7.
- [ ] **Step 5:** Commit, push. **Tell the user to save the draft submission** (URL + repo; the repo goes public at submission).

### Task 9: Compiler model pick and self-consistency (Should; stop at 20:48)

- [ ] **Step 1:** `run_compiler_eval.py --model gpt-4.1 --model gpt-5.4-mini --model gpt-5.5` (reasoning effort low where supported). Pick the best accuracy with p95 < 3 s and set `NW_MODEL` on Railway.
- [ ] **Step 2:** Fix the prompt for each failure class. Rerun the **whole** set, never only the failing case.
- [ ] **Step 3:** Self-consistency: `NW_SAMPLES=2`. On disagreement between canonical trees, make one more call and take the majority.
- [ ] **Step 4:** Commit. Record the eval numbers in `evals/results.md`.

### Task 10: Night console (Should; `/unslop:unslop`; hard stop 21:15)

**Files:**
- Create: `app/static/index.html`, plus `GET /` and `GET /api/state` in `main.py`

- [ ] **Step 1:** `GET /api/state` returns each `Session.snapshot()`. The snapshot holds sessions, the per-seq type, decision, reasons, balance_after, and the rules as English beside the compiled JSON.
- [ ] **Step 2:** Invoke `/unslop:unslop` for the direction; the product is a bank's overnight risk console. Build one static page with no framework that polls every 2 s.
- [ ] **Step 3:** Confirm `/decide` latency is unchanged (replay still passes). Commit.

### Task 11: README, disclosure, video, submission

- [ ] **Step 1:** README: architecture, how the rules are compiled, how to run and test, eval numbers, and the five "calls we made" from the spec, disclosed.
- [ ] **Step 2:** Video script, 2–3 min: the problem, the architecture, a Night 0 replay on the console, the compiler eval table. The user records with QuickTime.
- [ ] **Step 3:** Pre-submit checks:
  - `gitleaks` or `git log -p | grep -n "sk-"` → no key in history;
  - the repo made public;
  - `/health` 200;
  - replay green on the live URL.
- [ ] **Step 4:** The user submits the URL, the repo and the video by 21:36. **No commits or deploys after 22:00.**
