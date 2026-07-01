# ATLAS — Historical Replay Sanity Report

**Date:** 2026-07-01
**Author:** audit test-extension (Claude)
**Companion tests:** [`tests/test_historical_replay.py`](tests/test_historical_replay.py)
**Method:** ATLAS is *not* a backtestable trading strategy (it places no trades and
has no P&L), so it cannot be scored on returns. Instead I replayed **known past-day
shapes** through the real synthesizer (`brain.build_atlas_state` + `engine.scorer`,
network-free, fixed `now`) and asked one question per scenario:

> *Does the stance / alert ATLAS would have produced match what a reasonable
> discretionary trader would judge for that day?*

Every number below is asserted in the companion test, so this report is
**test-backed** — if the engine drifts, the test fails and this report is stale by
construction. This document is **for human review**; it is not a pass/fail gate.

Scope note: the intraday **price bias** (BULLISH/BEARISH strength) depends on live
tick data we cannot replay deterministically, so the replay holds a fixed synthetic
"strong BTC / flat XAU" tape and focuses on the parts that *are* deterministic and
decision-critical: the **session × news × staleness → stance** ladder and the
**news scoring / direction** framework (§5, §8).

---

## Scenario 1 — QUIET DAY (Fri 2026-05-22, no Tier-1 catalysts)

| Dhaka time | Window | ATLAS quality | ATLAS stance | News risk |
|---|---|---|---|---|
| 02:00 | Dead Zone | 🔴 RED | **STANDDOWN** | LOW |
| 07:00 | Asia Open | 🟡 YELLOW | **CAUTIOUS** | LOW |
| 18:00 | London Core | 🟢 GREEN | **AGGRESSIVE** | LOW |
| Sat 18:00 | London Core (weekend) | 🟡 YELLOW | **CAUTIOUS** | LOW |

**Trader judgment:** ✅ **Matches.** On an empty-calendar day you sit out the dead
overnight zone, treat the Asian session as second-tier, and take your cleanest setups
in the London green windows. The weekend cap (thin crypto liquidity → no AGGRESSIVE
even in a green window) is exactly the right instinct. Nothing to flag.

---

## Scenario 2 — FOMC DAY (Wed 2026-06-17, Tier-1 rate decision)

Replayed at London Core (18:00 Dhaka) as the decision approaches:

| Time to print | ATLAS quality | ATLAS stance | News risk | Reason (binding rule) |
|---|---|---|---|---|
| T‑240m (~4h) | 🟢 GREEN | **AGGRESSIVE** | MEDIUM | clean window, no headwind yet |
| T‑90m | 🟢 GREEN | **CAUTIOUS** | HIGH | Tier-1 ≤ 90m → reduce size |
| T‑45m | 🔴 RED | **STANDDOWN** | HIGH | Tier-1 ≤ 45m forces session RED |
| T‑20m | 🔴 RED | **STANDDOWN** | CRITICAL | Tier-1 ≤ 30m → hard standdown |

**Trader judgment:** ✅ **Matches, and the escalation curve is the standout.** A
disciplined trader trades the morning normally, trims size an hour or two out, and is
**flat and standing down through the print** — which is precisely the AGGRESSIVE →
CAUTIOUS → STANDDOWN progression ATLAS walks, with the news-risk label climbing
MEDIUM → HIGH → CRITICAL in lockstep. The 45-minute session-RED floor (STANDDOWN
kicks in a full 15 min before the strict 30-min news window) gives a sensible buffer.

**Caveat (documented, not a defect):** ATLAS's Type-B pre-event warning and the
stance ladder both key off the *scheduled* event time. The §8 "two reversal points"
nuance (2:00 PM statement **and** 2:30 PM press conference) is captured in alert
copy, not in a second timed standdown — worth remembering when trading the presser.

---

## Scenario 3 — NFP DAY (Fri 2026-06-05, Tier-1 jobs print)

Replayed at London Open (15:00 Dhaka):

| Time to print | ATLAS stance |
|---|---|
| T‑120m | **AGGRESSIVE** |
| T‑60m | **CAUTIOUS** |
| T‑15m | **STANDDOWN** |

**Trader judgment:** ✅ **Matches** — same disciplined "trade early, flatten into the
number" shape as FOMC. Good.

### The exploitable divergence (§8)
- `"US CPI comes in hotter than expected"` → score **≥4** (alerts), direction
  **BTC bearish / XAU bullish** → the single most exploitable pattern (hot inflation
  drives BTC down while gold bids as an inflation hedge) is flagged correctly. ✅

---

## Scenario 4 — BREAKING-NEWS SHOCK day

### What works (a reasonable trader would want each of these)

| Headline | Score | Direction | Verdict |
|---|---|---|---|
| "War escalates in the region…" | 4 | XAU **bullish** (safe haven) | ✅ |
| "Iran invades neighbor overnight" | 4 | XAU **bullish** | ✅ |
| "Missile attacks reported…" | 4 | XAU **bullish** | ✅ |
| "Fed cuts rates by 50bps…" | 4 | BTC **bullish** / XAU **bullish** | ✅ |
| "Bitcoin ETF approved by SEC" | 4 | BTC **bullish** | ✅ |

The geopolitical safe-haven bid to gold, the dual-bullish rate-cut read, and a
well-phrased ETF approval all score alert-worthy and point the right way. ✅

### ⚠️ Gaps the replay surfaced (3) — recommend review

These are cases where **a reasonable trader would expect an alert / a direction, but
the current keyword/direction coverage misses it.** Each is pinned as a **strict
`xfail`** in the companion test, so the day someone widens coverage the test flips to
`xpass` and the gap closes visibly. None of these change the stance ladder — they are
in the breaking-news scorer.

| # | Input | Expected (trader) | ATLAS today | Root cause |
|---|---|---|---|---|
| **GAP‑1** | "Israel launches **airstrikes** on Iran" | Tier-1 shock, alert | score **1**, no alert | `"airstrikes"` (plural) absent from `TIER_1_KEYWORDS`; only singular `"airstrike"` is listed, and matching is on word boundaries |
| **GAP‑2** | "SEC **approves spot Bitcoin ETF**" | Tier-1, alert | score **1**, no alert | keyword `"approves etf"` requires adjacency; the words aren't adjacent here. "ETF approved" phrasing *does* work |
| **GAP‑3** | "Major crypto **exchange hacked**, \$1.5B stolen" | BTC ↓ / XAU ↑ (flight to safety, §8) | score 4 but direction **Mixed / Mixed** | `infer_news_direction` has no "hack" theme; §8's hack→BTC-down/XAU-up divergence isn't encoded |

**Severity:** LOW–MEDIUM. All three are *coverage* misses, not silent-corruption bugs
(nothing false-positives; a real event just fails to fire or lands directionless).
GAP-1 and GAP-2 are one-line additions to `config/settings.py` `TIER_1_KEYWORDS`
(add `"airstrikes"`, and an `"approves"`+`"etf"` / `"spot etf"` form). GAP-3 is a new
theme in `scorer.infer_news_direction`. Per the audit protocol I did **not** fix
these — reporting only. Note GAP-3 interacts with the Part-1 directional-edge gate
(all-Mixed alerts can be suppressed), so an exchange hack may not just be
directionless — it may not alert at all. **Recommend verifying GAP-3 against the
live dispatch path before the next incident.**

---

## Overall verdict

The **decision core is sound.** Across a quiet day, a scheduled-catalyst day (FOMC +
NFP), and a shock day, the stance ATLAS produces is what a disciplined discretionary
trader would independently choose: stand down in dead/illiquid windows and into Tier-1
prints, cut size on approach, press only clean green windows with a real edge, and
respect the weekend liquidity cap. The §8 CPI divergence — the system's headline
edge — fires correctly.

The weak spot is **breaking-news keyword/direction coverage** (the 3 gaps), which is
where real-world phrasing outruns the keyword list. That is a known class (the
Progress Log's "Bug-hunt sweep" already widened it once); the replay simply found
three more inflections. Recommend folding GAP‑1/2/3 into the next scorer pass.
