"""LLM rule compiler: the desk's spoken-English rules -> exact JSON rule trees.

compile_ruleset() never raises. Each enabled rule's text is translated by one LLM
call (in parallel across rules), shape-validated, retried once with the error, and
cross-checked against the fixed outcome words. A rule that cannot be compiled gets a
`when` that never matches, so the other rules stay live.
"""
from __future__ import annotations

import asyncio
import copy
import json
import logging
import os
import random
import re
from collections import Counter

from app.model import DECISIONS, REASONS, CompiledRule, CompiledRuleset, is_int
from app.prompt import SYSTEM_PROMPT

log = logging.getLogger("nightwatch.compiler")

OPS = frozenset({"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"})
NUMERIC_OPS = frozenset({"gt", "gte", "lt", "lte"})
LIST_OPS = frozenset({"in", "not_in", "contains_any"})
NEVER = {"fact": "UNDEFINED", "op": "eq", "value": 0}

BUILTIN_FACTS = frozenset({
    "account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new", "counterparty.first_seen_days", "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
})
FEATURES = frozenset({
    "f.agents_90m", "f.bills_20m", "f.card_30m", "f.card_cnt_5m", "f.card_count_10m",
    "f.card_max_120m", "f.card_max_30m", "f.card_txn_15m", "f.cash_count_60m", "f.cash_max_45m",
    "f.cashouts_10m", "f.cp_senders_30m", "f.cust_amt_60m", "f.dev_big_60m", "f.dev_fail_30m",
    "f.dev_people_60m", "f.devices_60m", "f.failed_25m",
    *(f"f.failed_logins_{n}m" for n in (20, 30, 45, 60)),
    "f.last_memo", "f.last_out_memo", "f.last_reset_method", "f.mins_since_device_change",
    "f.mins_since_fail", "f.mins_since_login", "f.mins_since_out", "f.mins_since_reset",
    "f.mins_since_sim_swap", "f.new_device", "f.out_cnt_60m",
    *(f"f.out_count_{n}m" for n in (10, 15, 20, 25, 30)),
    "f.out_new_sum_90m", "f.out_sum_30m_inc",
    *(f"f.out_sum_{n}m" for n in (15, 30, 60, 90)),
    "f.payers_60m", "f.senders_15m", "f.senders_to_cp_60m", "f.small_card_10m", "f.tr_max_60m",
})
_EVENT_PATH_RE = re.compile(r"^event(\.[A-Za-z_][A-Za-z0-9_]*)+$")


def known_fact(name: str) -> bool:
    return name in BUILTIN_FACTS or name in FEATURES or bool(_EVENT_PATH_RE.match(name))

LLM_TIMEOUT = 6.0      # one call
RULE_BUDGET = 6.5      # whole compile of one rule (samples + retry)
MIN_RETRY_TIME = 1.0   # don't start a retry with less than this left
HEDGE_AFTER = 2.5      # about p95 of one call in the live evals: past it, send a second copy
TRANSIENT_ERRORS = frozenset({"RateLimitError", "APIConnectionError", "APITimeoutError",
                              "InternalServerError"})
# Cost guards (the endpoint is public, so a stranger's traffic must not drain the key):
MAX_LLM_CONCURRENCY = int(os.environ.get("NW_LLM_CONCURRENCY", "16"))
MAX_RULES = 64          # rules compiled per ruleset; the rest never match
MAX_TEXT_CHARS = 4000   # longer rule texts are not sent to the model
NO_HEDGE_AFTER_429_S = 60.0
# Counters for /api/stats, so a failing compiler is visible instead of silent.
COMPILE_STATS = {"compiled": 0, "failed": 0, "rate_limited": 0, "quota_exhausted": 0,
                 "last_error": None, "last_error_at": None}

DEFAULT_MODEL = "gpt-4.1"
_REASONING_PREFIXES = ("gpt-5", "o1", "o3", "o4")

# ---------------------------------------------------------------- LLM call

_client = None
_rejected_params: dict[str, set[str]] = {}
_sems: dict[int, asyncio.Semaphore] = {}
_last_429 = -1e9


def _sem() -> asyncio.Semaphore:
    """One global cap on concurrent LLM calls (per event loop, so tests stay isolated)."""
    loop = asyncio.get_running_loop()
    s = _sems.get(id(loop))
    if s is None:
        _sems.clear()
        s = _sems[id(loop)] = asyncio.Semaphore(MAX_LLM_CONCURRENCY)
    return s


def _note_error(e: BaseException) -> None:
    import time
    global _last_429
    name = type(e).__name__
    msg = str(e)
    if name == "RateLimitError":
        _last_429 = time.monotonic()
        if _is_quota(e):
            COMPILE_STATS["quota_exhausted"] += 1
        else:
            COMPILE_STATS["rate_limited"] += 1
    COMPILE_STATS["last_error"] = f"{name}: {msg}"[:200]
    COMPILE_STATS["last_error_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _is_quota(e: BaseException) -> bool:
    """Out of credits / quota: retrying the same call cannot help."""
    m = str(e).lower()
    return type(e).__name__ == "RateLimitError" and (
        "insufficient_quota" in m or "credits" in m or "quota" in m or "billing" in m)


def _recent_429() -> bool:
    import time
    return time.monotonic() - _last_429 < NO_HEDGE_AFTER_429_S


def _get_client():
    global _client
    if _client is None:
        from openai import AsyncOpenAI
        _client = AsyncOpenAI(max_retries=0, timeout=LLM_TIMEOUT)
    return _client


async def _llm_json(system: str, user: str, model: str) -> dict:
    """One chat completion in JSON mode. `model` may carry a reasoning effort as
    "gpt-5.4-mini@low". Raises on any API or parse error."""
    import openai

    name, _, effort = model.partition("@")
    kwargs: dict = {
        "model": name,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "response_format": {"type": "json_object"},
        "timeout": LLM_TIMEOUT,
    }
    if name.startswith(_REASONING_PREFIXES):
        kwargs["reasoning_effort"] = effort or os.environ.get("NW_REASONING_EFFORT", "none")
    else:
        kwargs["temperature"] = 0
    for p in _rejected_params.get(name, ()):
        kwargs.pop(p, None)
    client = _get_client()
    try:
        async with _sem():
            resp = await client.chat.completions.create(**kwargs)
    except openai.BadRequestError as e:
        # Some models reject temperature / reasoning_effort: drop it once and remember.
        msg = str(e)
        dropped = [p for p in ("temperature", "reasoning_effort") if p in kwargs and p in msg]
        if not dropped:
            raise
        _rejected_params.setdefault(name, set()).update(dropped)
        log.warning("model %s rejected %s; retrying without", name, dropped)
        for p in dropped:
            kwargs.pop(p)
        async with _sem():
            resp = await client.chat.completions.create(**kwargs)
    content = resp.choices[0].message.content or ""
    out = json.loads(content)
    if not isinstance(out, dict):
        raise ValueError("top level is not a JSON object")
    return out


# ---------------------------------------------------------------- outcome words

_QUOTED_RE = re.compile(r'"[^"]*"|“[^”]*”')
_DECISION_RES = {
    "APPROVE": re.compile(r"\bapprov"),
    "HOLD": re.compile(r"\b(?:hold|holds|holding|held)\b"),
    "DECLINE": re.compile(r"\bdeclin"),
}
_FREEZE_RE = re.compile(r"\bfreez(?:e|es|ing)\b")
_REASON_PHRASES = {
    "account takeover": "ACCOUNT_TAKEOVER",
    "mule activity": "MULE_ACTIVITY",
    "social engineering scam": "SOCIAL_ENGINEERING_SCAM",
    "card testing": "CARD_TESTING",
    "dormant reactivation": "DORMANT_REACTIVATION",
    "no fraud reason": "NONE",
}


def outcome_from_text(text: str) -> dict:
    """The outcome said by the fixed outcome words, outside quoted values.
    decision / reason are None unless exactly one kind is found; stop is None unless
    exactly one of "further rules" / "the rest" is found."""
    t = _QUOTED_RE.sub(" ", text or "").lower()
    t = re.sub(r"\s+", " ", t)
    decisions = [d for d, rx in _DECISION_RES.items() if rx.search(t)]
    reasons = {code for phrase, code in _REASON_PHRASES.items() if phrase in t}
    stop_true = "further rules" in t
    stop_false = "the rest" in t
    return {
        "decision": decisions[0] if len(decisions) == 1 else None,
        "reason": next(iter(reasons)) if len(reasons) == 1 else None,
        "freeze": bool(_FREEZE_RE.search(t)),
        "stop": stop_true if stop_true != stop_false else None,
    }


# ---------------------------------------------------------------- validation

def _norm_scalar(v):
    if isinstance(v, float):
        if v.is_integer():
            return int(v)
        raise ValueError(f"non-integer number {v!r}")
    if v is None or isinstance(v, (str, bool, int)):
        return v
    raise ValueError(f"bad value {v!r}")


def validate_condition(c, depth: int = 1) -> dict:
    """Return a normalized copy of condition c, or raise ValueError."""
    if depth > 12:
        raise ValueError("condition nested too deeply")
    if not isinstance(c, dict):
        raise ValueError(f"condition must be an object, got {type(c).__name__}")
    keys = set(c)
    if keys in ({"all"}, {"any"}):
        k = next(iter(keys))
        kids = c[k]
        if not isinstance(kids, list):
            raise ValueError(f'"{k}" must be a list of conditions')
        return {k: [validate_condition(x, depth + 1) for x in kids]}
    if keys == {"not"}:
        return {"not": validate_condition(c["not"], depth + 1)}
    if not {"fact", "op"} <= keys or keys - {"fact", "op", "value"}:
        raise ValueError(f"bad condition keys {sorted(keys)}: a leaf is exactly fact, op, value")
    fact, op = c["fact"], c["op"]
    if not isinstance(fact, str) or not fact:
        raise ValueError("fact must be a non-empty string")
    if op not in OPS:
        raise ValueError(f"unknown op {op!r}; allowed: {sorted(OPS)}")
    if fact != "UNDEFINED" and not known_fact(fact):
        # Not a keyword of the table (e.g. an invented f.failed_logins_50m): it reads as
        # missing either way; name it UNDEFINED so it is never reported as a fact.
        log.info("fact %r is not in the keyword table; using UNDEFINED", fact)
        fact = "UNDEFINED"
    if op == "is_missing":
        return {"fact": fact, "op": op, "value": None}
    if "value" not in keys:
        raise ValueError(f"leaf {fact} {op} has no value")
    v = c["value"]
    if op in LIST_OPS:
        if not isinstance(v, list):
            raise ValueError(f"{op} needs a list value")
        v = [_norm_scalar(x) for x in v]
        if op == "contains_any" and not all(isinstance(x, str) for x in v):
            raise ValueError("contains_any needs a list of strings")
    else:
        v = _norm_scalar(v)
        if op in NUMERIC_OPS and not is_int(v):
            raise ValueError(f"{op} needs an integer value, got {v!r}")
    return {"fact": fact, "op": op, "value": v}


def validate_output(raw) -> dict:
    """Normalize the LLM's object to {when, decision, reason, freeze, stop}."""
    if not isinstance(raw, dict):
        raise ValueError("output must be a JSON object")
    raw = dict(raw)
    then = raw.pop("then", None)
    if isinstance(then, dict):
        for k in ("decision", "reason", "freeze"):
            raw.setdefault(k, then.get(k))
    if "when" not in raw:
        raise ValueError('missing "when"')
    when = validate_condition(raw["when"])
    decision = str(raw.get("decision") or "").strip().upper()
    if decision not in DECISIONS:
        raise ValueError(f"decision must be one of {sorted(DECISIONS)}")
    reason = str(raw.get("reason") or "").strip().upper()
    if reason not in REASONS:
        raise ValueError(f"reason must be one of {sorted(REASONS)}")
    freeze = raw.get("freeze", False)
    stop = raw.get("stop")
    if not isinstance(freeze, bool):
        raise ValueError("freeze must be a boolean")
    if not isinstance(stop, bool):
        raise ValueError("stop must be a boolean")
    return {"when": when, "decision": decision, "reason": reason, "freeze": freeze, "stop": stop}


def canonical(c):
    """Condition with the children of all/any sorted, for comparing trees."""
    if isinstance(c, dict):
        if "all" in c or "any" in c:
            k = "all" if "all" in c else "any"
            kids = [canonical(x) for x in c[k]]
            return {k: sorted(kids, key=lambda x: json.dumps(x, sort_keys=True, ensure_ascii=False))}
        if "not" in c:
            return {"not": canonical(c["not"])}
    return c


def canonical_key(res: dict) -> str:
    return json.dumps({**res, "when": canonical(res["when"])}, sort_keys=True, ensure_ascii=False)


# ---------------------------------------------------------------- per-rule compile

_cache: dict[str, dict] = {}
_inflight: dict[str, asyncio.Future] = {}
SEED_PATH = os.path.join(os.path.dirname(__file__), "seed_cache.json")


def load_seed(path: str = SEED_PATH) -> int:
    """Pre-fill the cache with known-good compilations (tools/build_seed_cache.py), so
    known rule texts need no LLM call: instant, and immune to an outage or a restart."""
    try:
        with open(path, encoding="utf-8") as f:
            seed = json.load(f)
    except FileNotFoundError:
        return 0
    except Exception:
        log.exception("seed cache unreadable; continuing without it")
        return 0
    n = 0
    for text, out in seed.items():
        try:
            _cache.setdefault(text, validate_output(out))
            n += 1
        except Exception:
            log.warning("seed entry rejected for %r", text[:80])
    return n


if os.environ.get("NW_SEED_CACHE", "1") != "0":
    log.info("seed cache: %d rules", load_seed())


def _model() -> str:
    return os.environ.get("NW_MODEL") or DEFAULT_MODEL


def _samples() -> int:
    try:
        return max(1, int(os.environ.get("NW_SAMPLES", "1")))
    except ValueError:
        return 1


def _user_message(text: str) -> str:
    return f"Rule text:\n{text}"


async def _hedged_call(msg: str, model: str, timeout: float) -> dict:
    """One LLM call with a hedge against tail latency ("The Tail at Scale"): if it
    has not answered within HEDGE_AFTER, send an identical second call and take
    whichever succeeds first. Raises the last error, or TimeoutError."""
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    tasks = [asyncio.ensure_future(_llm_json(SYSTEM_PROMPT, msg, model))]
    hedged = False
    last_exc: BaseException | None = None
    try:
        while tasks:
            wait = end - loop.time()
            if not hedged:
                wait = min(wait, HEDGE_AFTER)
            if wait <= 0:
                raise asyncio.TimeoutError
            done, _ = await asyncio.wait(tasks, timeout=wait, return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                tasks.remove(t)
                if t.exception() is None:
                    return t.result()
                last_exc = t.exception()
            if not done:
                if hedged:
                    raise asyncio.TimeoutError
                hedged = True
                if _recent_429():  # rate-limited lately: a duplicate call only adds load
                    continue
                log.info("compile call slow; sending a hedge")
                tasks.append(asyncio.ensure_future(_llm_json(SYSTEM_PROMPT, msg, model)))
        raise last_exc if last_exc else asyncio.TimeoutError()
    finally:
        for t in tasks:
            t.cancel()


async def _one_sample(text: str, model: str, deadline: float) -> dict | None:
    """One translation. Invalid output is retried once with the error; a transient
    API error (rate limit, connection, 5xx) is retried with backoff and the original
    message. Never past the deadline. None on failure."""
    loop = asyncio.get_running_loop()
    user = _user_message(text)
    msg = user
    corrected = False
    for attempt in range(3):
        remaining = deadline - loop.time()
        if remaining <= 0 or (attempt > 0 and remaining < MIN_RETRY_TIME):
            break
        raw = None
        try:
            raw = await _hedged_call(msg, model, min(remaining, LLM_TIMEOUT + 0.5))
            return validate_output(raw)
        except asyncio.TimeoutError:
            log.warning("compile timed out (attempt %d) for %r", attempt + 1, text[:80])
            break
        except Exception as e:  # API error, bad JSON, bad shape
            _note_error(e)
            if _is_quota(e):
                log.error("LLM quota exhausted: %s", str(e)[:200])
                break
            if type(e).__name__ in TRANSIENT_ERRORS:
                pause = min(0.25 * 2 ** attempt + random.uniform(0, 0.25),
                            max(0.0, deadline - loop.time() - MIN_RETRY_TIME))
                log.warning("compile attempt %d hit %s; retrying in %.2f s",
                            attempt + 1, type(e).__name__, pause)
                msg = user
                await asyncio.sleep(pause)
                continue
            if corrected:
                break
            corrected = True
            err = f"{type(e).__name__}: {e}"[:500]
            log.warning("compile attempt %d failed: %s", attempt + 1, err)
            prev = json.dumps(raw, ensure_ascii=False)[:3000] if raw is not None else "(none)"
            msg = (f"{user}\n\nYour previous output was invalid.\nPrevious output: {prev}\n"
                   f"Error: {err}\nReturn the corrected JSON object only.")
    return None


async def _translate(text: str, model: str, samples: int) -> dict | None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + RULE_BUDGET
    if samples <= 1:
        return await _one_sample(text, model, deadline)
    outs = await asyncio.gather(*(_one_sample(text, model, deadline) for _ in range(samples)))
    valid = [o for o in outs if o is not None]
    if not valid:
        return None
    keys = [canonical_key(o) for o in valid]
    if len(set(keys)) == 1:
        return valid[0]
    log.info("samples disagree for %r; asking once more", text[:80])
    extra = await _one_sample(text, model, deadline)
    if extra is not None:
        valid.append(extra)
        keys.append(canonical_key(extra))
    best, n = Counter(keys).most_common(1)[0]
    return valid[keys.index(best)] if n >= 2 else valid[0]


_LITERAL_RE = re.compile(r'"([^"]*)"|“([^”]*)”')


def _fold(v: str) -> str:
    return re.sub(r"\s+", "", v).casefold()


def restore_literals(text: str, when):
    """Rule Language §1.7: quoted values are exact (case, spacing, Bangla kept). If
    the model changed one ("grocery" -> "GROCERY", "60 +" -> "60+"), put the quoted
    literal back: a string value that is not a literal but folds to exactly one."""
    lits = {a if a or not b else b for a, b in _LITERAL_RE.findall(text or "")}
    if not lits:
        return when
    by_fold: dict[str, set[str]] = {}
    for lit in lits:
        by_fold.setdefault(_fold(lit), set()).add(lit)

    def fix(v):
        if isinstance(v, str) and v not in lits:
            cands = by_fold.get(_fold(v), set())
            if len(cands) == 1:
                return next(iter(cands))
        return v

    def walk(c):
        if not isinstance(c, dict):
            return c
        if "all" in c or "any" in c:
            k = "all" if "all" in c else "any"
            return {k: [walk(x) for x in c[k]]}
        if "not" in c:
            return {"not": walk(c["not"])}
        c = dict(c)
        if isinstance(c.get("value"), list):
            c["value"] = [fix(x) for x in c["value"]]
        else:
            c["value"] = fix(c.get("value"))
        return c
    return walk(when)


def _apply_outcome(text: str, res: dict) -> dict:
    o = outcome_from_text(text)
    res = dict(res)
    fixed = restore_literals(text, res["when"])
    if fixed != res["when"]:
        log.warning("restored quoted literal(s) for %r", text[:80])
        res["when"] = fixed
    for k in ("decision", "reason", "stop"):
        if o[k] is not None and o[k] != res[k]:
            log.warning("outcome %s: llm=%r text=%r for %r", k, res[k], o[k], text[:80])
            res[k] = o[k]
    if o["freeze"] != res["freeze"]:
        log.warning("outcome freeze: llm=%r text=%r for %r", res["freeze"], o["freeze"], text[:80])
        res["freeze"] = o["freeze"]
    return res


def _fallback(text: str) -> dict:
    o = outcome_from_text(text)
    return {"when": dict(NEVER), "decision": o["decision"] or "APPROVE", "reason": o["reason"] or "NONE",
            "freeze": o["freeze"], "stop": bool(o["stop"])}


async def compile_rule_text(text: str, model: str | None = None, samples: int | None = None,
                            use_cache: bool = True) -> tuple[dict, bool]:
    """Compile one rule text -> ({when, decision, reason, freeze, stop}, ok).
    ok False means the never-match fallback. Successes are cached by exact text and
    concurrent compiles of the same text share one call."""
    if not use_cache:
        return await _compile_uncached(text, model or _model(), samples or _samples())
    if text in _cache:
        return copy.deepcopy(_cache[text]), True
    fut = _inflight.get(text)
    if fut is None:
        fut = asyncio.ensure_future(_compile_uncached(text, model or _model(), samples or _samples()))
        _inflight[text] = fut

        def _done(f, text=text):
            _inflight.pop(text, None)
            if not f.cancelled() and f.exception() is None:
                res, ok = f.result()
                if ok:
                    _cache[text] = res
        fut.add_done_callback(_done)
    res, ok = await asyncio.shield(fut)
    return copy.deepcopy(res), ok


async def _compile_uncached(text: str, model: str, samples: int) -> tuple[dict, bool]:
    if len(text) > MAX_TEXT_CHARS:
        log.error("rule text is %d chars (cap %d); it will never match", len(text), MAX_TEXT_CHARS)
        COMPILE_STATS["failed"] += 1
        return _fallback(text), False
    try:
        res = await _translate(text, model, samples)
    except Exception:
        log.exception("compile crashed for %r", text[:80])
        res = None
    if res is None:
        COMPILE_STATS["failed"] += 1
        log.error("rule could not be compiled; it will never match: %r", text[:120])
        return _fallback(text), False
    COMPILE_STATS["compiled"] += 1
    return _apply_outcome(text, res), True


# ---------------------------------------------------------------- ruleset

async def compile_ruleset(ruleset: dict) -> CompiledRuleset:
    """Compile a whole ruleset. Never raises."""
    version, dd, dr = "", "APPROVE", "NONE"
    try:
        version = str(ruleset.get("version", ""))
        default = ruleset.get("default") or {}
        dd = default.get("decision") or dd
        dr = default.get("reason") or dr
        rules = [r for r in (ruleset.get("rules") or []) if isinstance(r, dict)]
        live = [r for r in rules if r.get("enabled") is not False and isinstance(r.get("text"), str)]
        if len(live) > MAX_RULES:
            log.error("ruleset has %d enabled rules; compiling the first %d", len(live), MAX_RULES)
        sent = live[:MAX_RULES]
        results = await asyncio.gather(*(compile_rule_text(r["text"]) for r in sent),
                                       return_exceptions=True)
        by_id = {}
        failed = 0
        for r, out in zip(sent, results):
            if isinstance(out, BaseException):
                log.error("compile failed for rule %s: %r", r.get("id"), out)
                by_id[id(r)] = _fallback(r["text"])
                failed += 1
            else:
                by_id[id(r)] = out[0]
                failed += 0 if out[1] else 1
        for r in live[MAX_RULES:]:
            by_id[id(r)] = _fallback(r["text"])
        compiled = []
        for r in rules:
            if id(r) in by_id:
                res, enabled = by_id[id(r)], True
            else:
                res, enabled = _fallback(r.get("text") or ""), False
            compiled.append(CompiledRule(
                id=str(r.get("id", "")),
                priority=r.get("priority", 0) if is_int(r.get("priority", 0)) else 0,
                enabled=enabled,
                when=res["when"] if enabled else dict(NEVER),
                decision=res["decision"],
                reason=res["reason"],
                freeze=bool(res["freeze"]),
                stop=bool(res["stop"]),
            ))
        return CompiledRuleset(version=version, default_decision=dd, default_reason=dr,
                               rules=tuple(compiled), failed=failed)
    except Exception:
        log.exception("compile_ruleset crashed")
        return CompiledRuleset(version=version, default_decision=dd, default_reason=dr, rules=())
