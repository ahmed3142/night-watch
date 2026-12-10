# HACKATHON.md

> Shared state for the `/hackathon` skill. Commit it so every teammate and every Claude session sees the same picture. Keep it short. Unknowns are marked `TBD`.

## Event
- **Name / portal:** BYTE CITY AI Hackathon, RUET CSE Fest 2K27. Mission 01 (online preliminary): "Night Watch". Portal: csefest.ruet.ac.bd/events/hackathon (submission form link TBD (Q1))
- **Timezone:** Bangladesh Standard Time, UTC+06:00
- **Start → Deadline:** Thu 10 Dec 2026 18:00 → 22:00 BST (4h). Submissions lock at 22:00: no commits or redeploys after that.
- **After the deadline:** 48h automated evaluation (until 12 Dec 22:00). **The service must stay up the whole time.** Top 40 announced 14 Dec. Onsite final 1–2 Jan 2027.
- **Pre-event rules:** n/a (problem released at start). Any language, framework, DB, and "a hand-written parser, a local model or an AI API" are allowed. Participant Guidelines PDF (conduct + submission form) is **not in the zip**: TBD (Q1)
- **Required for submission:** (1) public HTTPS base URL with `GET /health` + `POST /decide` · (2) GitHub repo, public or shared with the organizer account · (3) explanation video (tie-break only; length/platform TBD (Q1)). **No frontend is judged.**

## Milestones (tick when done)
- [x] 10% approach and scope locked (due 18:24; done 18:30)
- [x] 25% walking skeleton live at a public HTTPS URL: `/health` ok, `/decide` ACKs (due 19:00; done 18:39)
- [ ] 50% draft submission saved (URL + repo) + engine passes Night 0 locally and live (due 20:00). Engine part done 18:57: Night 0 7/7 live with the real compiler. Waiting: user saves the draft in the portal
- [x] 70% feature freeze (from 20:48): bug fixes, tests, video prep only
- [ ] 85% explanation video uploaded (due 21:24). Rendered 20:44 (demo-video/out/night-watch.mp4, 1:57, PR #16); waiting: user uploads it
- [ ] Final submission confirmed (target 21:36, deadline 22:00)
- **Stuck budget** (5% of event time): 12 min

## Judging criteria (automated; 100 marks, check-by-check against expected responses)
- Facts & features 18 · Rule engine 14 · Concurrency 12 · Out-of-order handling 12 · Consequences (Taka) 12 · Ledger 10 · Idempotency 9 · Validation 7 · Isolation 6
- Dimension marks = marks × checks passed / checks in dimension. Graded against our own night (one mistake isn't re-counted downstream).
- Taka score per fraud night = Saved_us / Saved_correct, clamped 0–1. Applying the official rules exactly scores 1.
- Ranking: total score → total Taka saved → explanation video.
- Hard limits: `/health` 200 within 90 s; each `/decide` answered within 8 s; uptime 48 h; any non-200/400/409/422 or non-JSON fails all checks on that event.

## Tracks and sponsor prizes targeted
- Single problem, no tracks. Presented by Pubali Bank PLC; partners Poridhi.io, GOTMYHOST (hosting credits? TBD (Q1)).

## Team
| Name | Strengths | Owns | Sleep window |
|---|---|---|---|
| (solo) + Claude | all | everything; subagents in parallel | n/a (4h event) |

## Idea
- **One-liner:** For Byte City Bank's risk desk, who rewrite fraud rules in spoken English mid-night, Night Watch is a real-time rule engine that compiles each rule with an LLM into the exact rule language and enforces it with a deterministic, ordered, idempotent ledger. Unlike a pure LLM judge, the LLM only translates; every decision is computed exactly.
- **The demo flow** (what the grader exercises; the video walks the same path):
  1. `SESSION_START` → ACK; ruleset compiled in the background
  2. Out-of-order / duplicate / late events → reordered by seq, gap-timeout give-up, duplicates replayed, late copies get `409 STALE_SEQ`
  3. `RULES_UPDATE` mid-night → new rules read features over the whole night's history
  4. Money-out event → pipeline (frozen → funds → rules → hold capacity → freeze → apply) → exact decision, facts, balance
  5. `ANALYST_VERDICT` → hold released or captured; payee marked as confirmed fraud
- **"Wow" moment:** a paraphrased English rule the engine has never seen is compiled correctly and decides the next transfer within the 8 s budget.
- **Seed data:** `Night_Watch_Night_0.json` (night P-03) as the golden replay; our own synthetic nights for the rest.

## Scope
- **Must (scored):** the full `/decide` contract. Priority by marks and dependency: rule compiler + evaluator + facts/features → ordered per-session processing with gap timeout → ledger/holds/capacity/freeze/verdicts → idempotency + stale/mismatch → strict validation.
- **Should (only when ahead):** compiler self-check (second compile, compare); read-only "night console" page for the video (UI goes through `/unslop:unslop`).
- **Won't:** persistence across restarts, multi-worker scaling, auth, any frontend beyond the optional console, any fraud check of our own (spec says it makes answers wrong).

## Stack
- Service: Python 3.12 + FastAPI + uvicorn, **single worker**, all state in memory, asyncio per-session locks
- AI: OpenAI (user's key, in `.env` + Railway vars only). Model picked by our compiler eval; default `gpt-4.1`. JSON output, cached by rule text
- Hosting: Railway (always on), Singapore region. CLI + MCP already signed in

## Status
- **Phase:** Build complete → Test & harden (ahead of the clock)
- **Clock:** ~44% elapsed at 19:45. All Musts and both Shoulds are built, merged (PRs #1–#11) and deployed. 391 tests pass. Night 0 7/7 live; the demo night behaves as designed.
- **Next action (21:01):** user adds OpenAI credits (the key is out of credit), makes the repo public or shares it, uploads the video, and submits the URL, repo and video before 22:00. No more deploys after the audit-round-3 deploy (21:00).

## Links
- Repo: https://github.com/ahmed3142/night-watch (private until submission)
- Live URL: https://night-watch-production-3aad1bb7.up.railway.app (console at `/`)
- Explanation video: TBD
- Submission page: TBD (Q1)

## Decisions log
- [18:20] Provider = OpenAI (user key). Solo build in this session with parallel subagents. Console kept as a Should. Video: no limit found in our docs (Guidelines PDF not provided).
- [18:30] Design: `docs/superpowers/specs/2026-12-10-night-watch-design.md`. Plan: `docs/superpowers/plans/2026-12-10-night-watch.md`.
- [18:10] No grilling/idea phase: the problem is fixed. The riskiest part is English → rule compilation, so it's the spine of the plan.
- [18:10] Always answer ACK for SESSION_START / RULES_UPDATE and compile asynchronously; later events wait on the compile. Reason: the expected answer is always ACK (Rule Language §1.8), and this keeps compile time out of the 8 s budget of the update itself.
- [18:10] OPEN: the spec doesn't say how to combine several matched non-stop rules. Proposed: most severe decision wins (DECLINE > HOLD > APPROVE); reason_codes = reasons of matched rules in evaluation order, NONE dropped, deduped; ["NONE"] if empty. Behind one config switch. Ask the organizers if there's a Q&A channel.
- [19:45] Hardening round (user asked for an industry-level re-audit): 3 independent audits (HTTP contract, pipeline, 48 h reliability) → PRs #13–#14. Fixed: huge-seq stall (found by fuzz), deadline propagation, late copies while busy, compile on arrival, fingerprint per §7.2, crash-proof facts, ASCII responses; added hedged LLM calls, transient retries, 6.2 s budget, stats/slow logs, eviction, pinned deps. Fuzz + load tests added; live 15 nights 0 wrong.
- [21:10] Audit round 4 (scoring edge): OpenAI credits restored by the user; fresh uncached rule compiles live (HOLD in 2.35 s). Recompile retries now run all night (PR #19, deployed 21:09). Infra checked: sleep off, restart ON_FAILURE x10, /health check, hobby plan. A deterministic fallback compiler and restart persistence were rejected: too risky to build before 22:00.
- [21:00] Audit round 3 (external audit.zip) → PR #17, deployed. The OpenAI key ran out of credits (C1). Fixes: background recompile of failed rules, a seed cache (49 eval + 188 live compiles) so known texts need no LLM, a global LLM concurrency cap, fail-fast on exhausted quota, no hedging after a 429, rule/text/body caps, gap jitter slack, a 3.25 s late-copy margin, a hard 7.2 s answer cap, compiler stats, nested-field fingerprint, optional console token. 424 tests plus the auditor's 99 pass; Night 0 7/7 live with zero LLM calls.
- [19:40] User's Mac ran low on RAM: stopped local test servers and Docker Desktop (maltashop containers stopped, not removed). Heavy checks run against the live service from now on.
- [18:55] Compiler model = gpt-4.1, NW_SAMPLES=1: 49/49 golden cases in every live run, p50 1.1 s (evals/results.md). gpt-5.4 also 49/49 but slower; mini models 46–48/49.
- [18:55] Spec-conformance review fixes merged (PR #9): event.* whitelist per event type (§7.2/§7.3), all missing seqs give up together, compiler failure never 500s.
- [18:10] UI is not judged. Only an optional console for the video, built with `/unslop:unslop` after the freeze, time-boxed to 25 min.

## Mocks and known issues (disclose in the submission)
- In-memory state: a restart during the 48 h window loses nights in flight.
