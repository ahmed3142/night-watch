# Explanation video script (about 2.5 min)

Record with QuickTime (File → New Screen Recording), 1440×900 browser window, voice over. It's used only to break ties, so be clear rather than polished.

**Before recording:**
- Run `python tests/replay.py --base-url https://night-watch-production-3aad1bb7.up.railway.app`, so the live console has Night 0 in it.
- Run `python tests/demo_night.py`, so the console also has a busier night.
- Open `https://night-watch-production-3aad1bb7.up.railway.app/` in one tab and the GitHub repo in another.

## 1. The problem (0:00–0:20). Show: the console, top of the page.
"Night Watch is Byte City Bank's real-time rule engine. The risk desk speaks its fraud rules in plain English and changes them in the middle of the night. Every event of the night goes through our API, and we must return the one correct decision, keep every balance right, and cope with events that arrive late, twice, out of order, or never."

## 2. The rules: as spoken and as enforced (0:20–1:00). Show: scroll to "Live rules, as spoken and as enforced".
"On the left is the rule exactly as the desk said it. On the right is what our compiler turned it into: the exact condition tree from the rule language, with the decision, the fraud reason, the freeze and whether to stop. The LLM only translates. It never sees an event or makes a decision. We check every fact name against the keyword table, and the outcome words are cross-checked with plain pattern matching. On 49 test rules, Banglish and Bangla included, it compiled every one exactly, in about a second each. Rulesets are acknowledged at once and compile in the background, so a rules update never risks the 8-second limit."

## 3. The night (1:00–1:40). Show: the night tape, then the ledger.
"This is one night. Each tick is an event: grey approved, amber held for the analysts, red declined. The line is the account's available balance. Holds reserve money until an analyst's verdict releases or captures it. Analyst capacity is limited per clock hour. A decline rule with a freeze locks the account for the rest of the night. In the ledger, every row shows the rules that matched and the balance after."

## 4. Messy delivery (1:40–2:10). Show: a terminal running `python tests/replay.py --base-url <live>`, then `pytest -q`.
"Events reach us out of order, so a sequencer per night puts them back in order. It waits at most the night's gap timeout for a missing one, and a late copy after that gets 409 STALE_SEQ. Duplicates get exactly the first answer, even after the rules have changed. Our property test plays generated nights shuffled, concurrently and with duplicates, and checks that every answer matches the in-order run. Here's the organizer's practice night against the live service: 7 of 7."

## 5. Close (2:10–2:30). Show: the README section "Where the spec is silent".
"Where the spec is silent we made explicit, documented choices, listed in the README. The code is on GitHub. Thank you."
