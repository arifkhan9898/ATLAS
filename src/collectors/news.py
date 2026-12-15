"""ATLAS Module 3 (Session 6) — breaking-news monitor (async fetch + recent-store).

LAYER B of the breaking-news system. It polls the §6 RSS feeds, runs each headline
through the pure scorer (Layer A — src/engine/scorer.py), suppresses noise and
duplicates, and dispatches the few that matter (score >= ALERT_SCORE_MIN) as a §9
Type C alert to BOTH Telegram (primary, reusing Session 4's sender) and Discord
(mirror — src/outputs/discord.py).

THE THREE HARD PROBLEMS — and where each is solved:

  1. SILENT SEEDING (here). On the FIRST poll the store is empty, so EVERY current
     headline looks "new". Dispatching them all would spam dozens of stale items.
     ``poll_once(first_pass=True)`` records everything as seen but dispatches
     NOTHING; only headlines that appear in LATER polls are genuinely new and
     eligible to alert. Same discipline as seeding the price collector before
     streaming (Session 2).

  2. DEDUPLICATION (scorer.is_duplicate, applied here). The same story is reworded
     across feeds — one alert, not three. The recent-store IS the dedup memory: a
     new headline is checked against every norm currently held, and items added
     earlier in the SAME poll are already in the store, so a cross-feed repeat in
     one cycle collapses too.

  3. FALSE POSITIVES (scorer.match_tier_keywords). Word boundaries + exclusion
     phrases — owned by Layer A.

THE RECENT-STORE is an in-memory list with a TTL of NEWS_DEDUP_TTL_MINUTES, pruned
each poll. It serves BOTH dedup AND the dashboard read (get_recent_alerts, a forward
seam for Sessions 7/8). CAVEAT: being in-memory, a process restart can re-alert the
last few items once — persistent dedup is a future enhancement. brain.py stays
untouched this session (no stance-wiring yet).

Run the live monitor demo with:  python -m src.collectors.news
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone, tzinfo

import pytz

from config.settings import (
    ALERT_SCORE_MIN,
    DHAKA_TZ,
    NEWS_DEDUP_TTL_MINUTES,
    NEWS_FEED_BACKOFF_BASE_SECONDS,
    NEWS_FEED_BACKOFF_MAX_SECONDS,
    NEWS_FEEDS,
    NEWS_FETCH_TIMEOUT,
    NEWS_MAX_AGE_MINUTES,
    NEWS_POLL_SECONDS,
)
from src.engine.scorer import (
    infer_news_direction,
    is_duplicate,
    normalize_headline,
    score_headline,
)
from src.outputs.alert_log import record_alert
from src.outputs.discord import send_discord_alert
from src.outputs.telegram import html_escape, send_telegram_message

from src.outputs.news_log import record_headline  # noqa: E402 — accuracy #10

logger = logging.getLogger(__name__)

# Polite UA — some RSS hosts 403 the default httpx agent.
_USER_AGENT = "ATLAS/1.0 (+breaking-news monitor)"

# Telegram Type C display vocab (CLAUDE.md §9 — arrows: bullish 📈/bearish 📉/mixed ➡️).
_DIR_ARROW_WORD: dict[str, str] = {
    "bullish": "📈 Bullish",
    "bearish": "📉 Bearish",
    "mixed": "➡️ Mixed",
}
_DIVIDER = "─" * 16  # Type C section rule (kept short — alerts are scannable)

# ── The recent-store (in-memory; dedup memory AND the dashboard feed) ─────────
# Each item:
#   { norm, headline, link, source, score, tier, matched_keywords, direction,
#     published_dhaka (aware dt), seen_at (aware dt), dispatched (bool) }
_recent_store: list[dict] = []

# ── Per-feed health (Session 7 operational-truth seam for GET /api/health) ─────
# fetch_feed records each feed's last outcome here: "ok" on a 200 it could parse,
# "down" on any failure (network / non-200 / parse). It NEVER changes fetch_feed's
# behavior (still returns [] on failure) — it only exposes which feed is down so the
# health endpoint can report honestly (CLAUDE.md §11). "unknown" until first polled.
_feed_status: dict[str, str] = {name: "unknown" for name, _url, _weight in NEWS_FEEDS}

# ── Per-feed backoff (audit P3) — skip a repeatedly-failing feed for a growing
# cooldown instead of hammering it every poll (429/503 → escalation → IP block).
_feed_cooldown_until: dict[str, datetime] = {}   # name → don't-poll-before time
_feed_fail_streak: dict[str, int] = {}           # name → consecutive failure count


def _mark_feed_down(name: str, now: datetime) -> None:
    """Record a feed failure: set status down + an escalating cooldown (P3)."""
    _feed_status[name] = "down"
    streak = _feed_fail_streak.get(name, 0) + 1
    _feed_fail_streak[name] = streak
    backoff = min(
        NEWS_FEED_BACKOFF_BASE_SECONDS * (2 ** (streak - 1)),
        NEWS_FEED_BACKOFF_MAX_SECONDS,
    )
    _feed_cooldown_until[name] = now + timedelta(seconds=backoff)


def _mark_feed_ok(name: str) -> None:
    """Record a feed success: clear the cooldown + reset the failure streak (P3)."""
    _feed_status[name] = "ok"
    _feed_fail_streak.pop(name, None)
    _feed_cooldown_until.pop(name, None)


def _feed_is_due(name: str, now: datetime) -> bool:
    """True when a feed is not in its P3 cooldown (or has never failed)."""
    until = _feed_cooldown_until.get(name)
    return until is None or until <= now


def _reset_feed_backoff() -> None:
    """Clear all per-feed backoff state (test isolation seam)."""
    _feed_cooldown_until.clear()
    _feed_fail_streak.clear()


# ═════════════════════════════════════════════════════════════════════════════
# Time helpers (Dhaka-aware throughout — CLAUDE.md §2; mirror calendar.py)
# ═════════════════════════════════════════════════════════════════════════════
def _dhaka_tz() -> tzinfo:
    """Return the Asia/Dhaka tzinfo (pytz is bundled — Windows-safe)."""
    return pytz.timezone(DHAKA_TZ)


def _now_dhaka() -> datetime:
    """Current Dhaka-aware time (CLAUDE.md §2 — always tz-aware)."""
    return datetime.now(_dhaka_tz())


def _ensure_aware_dhaka(now: datetime) -> datetime:
    """Coerce ``now`` to an aware datetime in Dhaka time (naive → Dhaka-local)."""
    tz = _dhaka_tz()
    if now.tzinfo is None:
        return tz.localize(now)
    return now.astimezone(tz)


def _entry_published_dhaka(entry, now: datetime) -> datetime:
    """Dhaka-aware publish time of a feed entry; ``now`` when the feed omits one.

    feedparser exposes ``published_parsed`` / ``updated_parsed`` as a UTC
    ``time.struct_time``. We build the UTC datetime from its first six fields and
    convert to Dhaka — no stdlib ``calendar`` import (which would be confusing next
    to our sibling ``calendar.py``) and no local-time ``mktime`` pitfall.
    """
    struct = entry.get("published_parsed") or entry.get("updated_parsed")
    if struct is not None:
        try:
            dt_utc = datetime(*struct[:6], tzinfo=timezone.utc)
            return dt_utc.astimezone(_dhaka_tz())
        except (TypeError, ValueError):
            return now
    return now


# ═════════════════════════════════════════════════════════════════════════════
# Fetch (one feed → normalised entries; never raises)
# ═════════════════════════════════════════════════════════════════════════════
async def fetch_feed(name: str, url: str, weight: float) -> list[dict]:
    """Fetch + parse ONE RSS/Atom feed into normalised entry dicts. Never raises.

    httpx GETs the bytes (so the event loop isn't blocked on the socket), then
    feedparser parses them (robust across RSS/Atom/malformed variants). ANY failure
    — network, non-200, parse error, empty — logs a WARNING and returns [] so one
    dead feed never stops the others (CLAUDE.md §11). Both deps are imported lazily,
    keeping importers (and the test suite) free of a hard feedparser requirement.

    Each entry: ``{ headline, link, published_dhaka, source, source_weight }``.
    """
    now = _now_dhaka()
    try:
        import httpx
        import feedparser

        async with httpx.AsyncClient(
            timeout=NEWS_FETCH_TIMEOUT,
            follow_redirects=True,
            headers={"User-Agent": _USER_AGENT},
        ) as client:
            resp = await client.get(url)
        if resp.status_code != 200:
            logger.warning("news: feed %s returned HTTP %s — skipped", name, resp.status_code)
            _mark_feed_down(name, now)   # P3: status down + escalating cooldown
            return []
        parsed = feedparser.parse(resp.content)
    except Exception as exc:  # noqa: BLE001 — a dead feed must never sink the batch
        # %r so empty-str network exceptions (httpx timeouts stringify to "") still
        # name their type — otherwise this line ends bare at the colon.
        logger.warning("news: feed %s fetch failed: %r", name, exc)
        _mark_feed_down(name, now)       # P3: status down + escalating cooldown
        return []

    _mark_feed_ok(name)  # responded + parsed (0 entries is still a live feed)

    entries: list[dict] = []
    for raw in getattr(parsed, "entries", []) or []:
        try:
            title = raw.get("title")
            if not title:
                continue
            entries.append({
                "headline": str(title).strip(),
                "link": str(raw.get("link", "")),
                "published_dhaka": _entry_published_dhaka(raw, now),
                "source": name,
                "source_weight": weight,
            })
        except Exception as exc:  # noqa: BLE001 — one bad entry never sinks the feed
            logger.warning("news: %s skipped a malformed entry: %s", name, exc)
    return entries


# ═════════════════════════════════════════════════════════════════════════════
# Recent-store helpers
# ═════════════════════════════════════════════════════════════════════════════
def _prune_store(now: datetime) -> None:
    """Drop store items older than the dedup TTL (in place)."""
    cutoff = now - timedelta(minutes=NEWS_DEDUP_TTL_MINUTES)
    _recent_store[:] = [it for it in _recent_store if it["seen_at"] >= cutoff]


def _already_seen(norm: str) -> bool:
    """True if a headline with this exact normalised form is already in the store."""
    return any(it["norm"] == norm for it in _recent_store)


# ═════════════════════════════════════════════════════════════════════════════
# Poll (the heart — silent seed, dedup, age guard, gate, dispatch)
# ═════════════════════════════════════════════════════════════════════════════
async def poll_once(first_pass: bool) -> list[dict]:
    """Fetch every feed concurrently, process oldest→newest, dispatch the eligible.

    Per entry, in publish order:
      • norm = normalize_headline(headline); skip empties.
      • DEDUP: skip if already in the store (exact) or a near-duplicate of any held
        headline. Items added earlier THIS poll are already in the store, so a
        cross-feed repeat collapses to one.
      • score + direction (pure Layer A), then RECORD in the store (dispatched=False).
      • AGE GUARD: published older than NEWS_MAX_AGE_MINUTES → seeded, never alerted.
      • first_pass → leave dispatched=False (SILENT SEED — never alert on poll one).
      • else score >= ALERT_SCORE_MIN → dispatch to both channels, mark dispatched.

    Returns the items dispatched THIS poll (drives the demo / the cycle log).
    """
    now = _now_dhaka()
    _prune_store(now)

    # P3: skip feeds still in their failure cooldown (don't hammer a rate-limited host).
    due = [(name, url, weight) for name, url, weight in NEWS_FEEDS if _feed_is_due(name, now)]
    skipped = len(NEWS_FEEDS) - len(due)
    if skipped:
        logger.info("news: %d feed(s) skipped this cycle (backoff cooldown)", skipped)
    results = await asyncio.gather(
        *[fetch_feed(name, url, weight) for name, url, weight in due],
        return_exceptions=True,
    )
    entries: list[dict] = []
    for res in results:
        if isinstance(res, Exception):
            logger.warning("news: a feed task raised: %s", res)
            continue
        entries.extend(res)

    # Oldest → newest so "first seen wins" is the earliest-published version.
    entries.sort(key=lambda e: e["published_dhaka"])

    dispatched: list[dict] = []
    for entry in entries:
        norm = normalize_headline(entry["headline"])
        if not norm:
            continue
        if _already_seen(norm) or is_duplicate(norm, [it["norm"] for it in _recent_store]):
            continue

        scored = score_headline(entry["headline"], entry["source_weight"])
        direction = infer_news_direction(entry["headline"])
        item = {
            "norm": norm,
            "headline": entry["headline"],
            "link": entry.get("link", ""),
            "source": entry["source"],
            "score": scored["score"],
            "tier": scored["tier"],
            "matched_keywords": scored["matched_keywords"],
            "direction": direction,
            "published_dhaka": entry["published_dhaka"],
            "seen_at": now,
            "alert_eligible": False,   # LC3: passed the gate (DETECTION) — vs...
            "dispatched": False,       # ...actually delivered on a channel (DELIVERY)
        }
        _recent_store.append(item)  # recorded as SEEN regardless of what follows

        age_minutes = (now - entry["published_dhaka"]).total_seconds() / 60.0
        if age_minutes > NEWS_MAX_AGE_MINUTES:
            continue  # stale headline (caught up on history) — seeded, never alerted
        if first_pass:
            continue  # SILENT SEED — poll one alerts on nothing
        # Accuracy #10: log every fresh scored headline (measurement only, never raises).
        record_headline(item)
        # Gate: score >= threshold AND a genuine directional edge on BTC or XAU. An
        # all-Mixed headline carries no tradeable lean → it is generic noise, which
        # §9 forbids ("alerts must be strategy-specific, never generic").
        has_edge = direction["btc"] != "mixed" or direction["xau"] != "mixed"
        if scored["score"] >= ALERT_SCORE_MIN and has_edge:
            # LC3: mark DETECTION separately from DELIVERY. `alert_eligible` says the
            # event cleared the gate (so it belongs on the cockpit feed even if the
            # push failed); `dispatched` records the ACTUAL delivery result (so it is
            # never labelled "delivered" when both channels were down). Without this,
            # a detected exchange-hack that failed to send vanished from EVERY
            # trader-facing surface.
            item["alert_eligible"] = True
            item["dispatched"] = await dispatch_breaking_alert(item)
            dispatched.append(item)

    return dispatched


# ═════════════════════════════════════════════════════════════════════════════
# Dispatch (both channels, each already failure-isolated)
# ═════════════════════════════════════════════════════════════════════════════
async def dispatch_breaking_alert(item: dict) -> bool:
    """Send the §9 Type C alert to Telegram AND Discord concurrently.

    Both senders never raise and are gathered with return_exceptions=True, so one
    channel being down can't stop the other or the monitor. Returns True if AT LEAST
    ONE channel actually delivered — the caller records item["dispatched"] from this,
    so a total send failure (both channels down) is NOT surfaced on the dashboard as a
    delivered alert (it would otherwise read as delivered though nothing was received).
    A WARNING is logged either way (CLAUDE.md §11 — WARNING for alerts).
    """
    text = format_breaking_telegram(item)
    results = await asyncio.gather(
        send_telegram_message(text, label="breaking alert"),
        send_discord_alert(item),
        return_exceptions=True,
    )
    tg_ok, dc_ok = results[0] is True, results[1] is True
    delivered = tg_ok or dc_ok
    # Persistent record (additive, never blocks the alert — record_alert can't raise).
    d = item.get("direction", {})
    record_alert({
        "type": "BREAKING",
        "delivered": delivered,
        "channels": {"telegram": tg_ok, "discord": dc_ok},
        "score": item.get("score"),
        "headline": item.get("headline", ""),
        "source": item.get("source", ""),
        "theme": d.get("theme"),
        "btc": d.get("btc"), "xau": d.get("xau"), "dxy": d.get("dxy"),
    })
    logger.warning(
        "news: BREAKING %s [%d/5] %s",
        "dispatched" if delivered else "SEND FAILED (both channels down)",
        item["score"], item["headline"][:80],
    )
    return delivered


def _is_divergence(direction: dict) -> bool:
    """True when BTC and XAU legs OPPOSE — the exploitable §8 divergence."""
    return {direction.get("btc"), direction.get("xau")} == {"bullish", "bearish"}


def _event_hhmm(item: dict) -> str:
    """Dhaka HH:MM for the alert timestamp (publish time, falling back to seen)."""
    when = item.get("published_dhaka") or item.get("seen_at")
    return when.strftime("%H:%M") if isinstance(when, datetime) else "--:--"


def format_breaking_telegram(item: dict) -> str:
    """Render the §9 Type C breaking alert as a Telegram HTML message.

    Dynamic text (headline, source, theme) is HTML-escaped (reusing Session 4's
    html_escape). The impact bar is █×score + ░×(5-score); a "⚠ divergence" tag is
    appended whenever BTC/XAU oppose, per §8. Closes with the standing rule: wait
    for the 3rd candle, never chase the first spike.
    """
    headline = html_escape(item["headline"])
    score = int(item["score"])
    direction = item.get("direction", {})
    theme = html_escape(direction.get("theme", "general"))
    source = html_escape(str(item.get("source", "?")))
    bar = "█" * score + "░" * (5 - score)

    btc = _DIR_ARROW_WORD.get(direction.get("btc"), _DIR_ARROW_WORD["mixed"])
    xau = _DIR_ARROW_WORD.get(direction.get("xau"), _DIR_ARROW_WORD["mixed"])
    dxy = _DIR_ARROW_WORD.get(direction.get("dxy"), _DIR_ARROW_WORD["mixed"])

    impact = f"Impact: {score}/5  {bar}   ({theme})"
    if _is_divergence(direction):
        impact += "  ⚠ divergence"

    return "\n".join([
        "🚨 <b>ATLAS BREAKING ALERT</b>",
        headline,
        _DIVIDER,
        f"Source: {source} · {_event_hhmm(item)} Dhaka",
        impact,
        f"BTC {btc} · XAU {xau} · DXY {dxy}",
        "⏱ Wait for the 3rd candle — don't chase the first spike.",
    ])


# ═════════════════════════════════════════════════════════════════════════════
# Monitor loop + dashboard read
# ═════════════════════════════════════════════════════════════════════════════
async def run_monitor() -> None:
    """Silent-seed once, then poll forever every NEWS_POLL_SECONDS (prune each cycle).

    The first poll seeds the store WITHOUT alerting (so the current backlog never
    spams), then each subsequent poll alerts only genuinely new, fresh, high-score
    headlines. Resilient: a single poll error is logged and the loop continues.
    """
    await poll_once(first_pass=True)
    logger.info("news: seeded %d headlines (silent)", len(_recent_store))
    while True:
        await asyncio.sleep(NEWS_POLL_SECONDS)
        try:
            fired = await poll_once(first_pass=False)
            if fired:
                logger.warning("news: %d breaking alert(s) dispatched this cycle", len(fired))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 — one bad cycle must not kill the monitor
            logger.warning("news: poll cycle error: %s", exc)


def get_recent_alerts(now: datetime, within_minutes: int) -> list[dict]:
    """Recently-ALERT-ELIGIBLE store items within the window, newest first (SYNC).

    The forward seam for Session 7's API / Session 8's dashboard "ACTIVE ALERTS"
    feed. Returns items that cleared the alert gate (``alert_eligible``) OR actually
    delivered (``dispatched``) — audit LC3: a DETECTED-but-undelivered event (both
    push channels down) must still surface on the cockpit (marked undelivered by the
    api layer), not vanish. Merely-SEEDED sub-threshold items are still excluded (they
    were never alerts). ``dispatched`` is retained as the delivery-truth flag so the
    api layer can distinguish "delivered" from "detected — undelivered". ``now`` is
    coerced Dhaka-aware (naive → Dhaka-local).
    """
    now = _ensure_aware_dhaka(now)
    cutoff = now - timedelta(minutes=within_minutes)
    recent = [
        it for it in _recent_store
        if (it.get("alert_eligible") or it.get("dispatched")) and it["seen_at"] >= cutoff
    ]
    return sorted(recent, key=lambda it: it["seen_at"], reverse=True)


def get_feed_status() -> dict[str, str]:
    """Per-feed last-known health: ``{name: "ok" | "down" | "unknown"}`` (SYNC).

    The Session 7 operational-truth seam consumed by GET /api/health (CLAUDE.md §11
    graceful degradation — a dead Reuters feed shows as "down", not silently). A copy
    so callers can't mutate the live tracker.
    """
    return dict(_feed_status)


# ═════════════════════════════════════════════════════════════════════════════
# Manual live demo:  python -m src.collectors.news
# ═════════════════════════════════════════════════════════════════════════════
def _print_store_table(header: str) -> None:  # pragma: no cover — demo only
    """Print the current store as a scannable table (the verification read-out)."""
    print(f"\n=== {header} ({len(_recent_store)} in store) ===")
    if not _recent_store:
        print("   (empty)")
        return
    print(f"   {'SCORE':5} {'TIER':4} {'DISP':4} {'THEME':14} {'SOURCE':9} HEADLINE")
    for it in sorted(_recent_store, key=lambda x: x["seen_at"]):
        theme = it["direction"].get("theme", "general")
        disp = "YES" if it["dispatched"] else "—"
        would = "←dispatch" if (it["score"] >= ALERT_SCORE_MIN) else ""
        print(
            f"   {it['score']}/5   T{it['tier']}   {disp:4} {theme:14.14} "
            f"{it['source']:9.9} {it['headline'][:70]}  {would}"
        )


async def _demo() -> None:  # pragma: no cover — live network demo, not unit-tested
    """Silent-seed against the REAL feeds, then run a couple of poll cycles.

    Step 1 seeds (first_pass=True) and proves ZERO alerts fired. Steps 2–3 poll
    again; in a live window almost nothing is genuinely new within seconds, so this
    mostly demonstrates dedup/seed holding the line (no re-alert of the backlog).
    To keep the demo from actually messaging Telegram/Discord, dispatch is swapped
    for a print-only stub here — the REAL dual-channel send is exercised separately
    below with one synthetic high-impact item (only if creds are present).
    """
    import src.collectors.news as self_mod

    # Demo-only: count "would dispatch" without messaging anyone.
    fired_log: list[dict] = []

    async def _demo_dispatch(item: dict) -> None:
        fired_log.append(item)
        print(f"   >> WOULD DISPATCH [{item['score']}/5] {item['headline'][:80]}")

    real_dispatch = self_mod.dispatch_breaking_alert
    self_mod.dispatch_breaking_alert = _demo_dispatch  # type: ignore[assignment]
    try:
        print("Seeding against live RSS feeds (first pass — should alert on NOTHING)…")
        seeded = await poll_once(first_pass=True)
        print(f"seed dispatched: {len(seeded)} (expected 0)")
        _print_store_table("after SILENT SEED")

        for cycle in range(1, 3):
            await asyncio.sleep(8)  # short demo gap (real cadence is NEWS_POLL_SECONDS)
            fired = await poll_once(first_pass=False)
            _print_store_table(f"after poll cycle #{cycle}")
            print(f"   cycle #{cycle}: {len(fired)} new dispatch(es)")
    finally:
        self_mod.dispatch_breaking_alert = real_dispatch  # restore

    # Optional REAL send of ONE synthetic item to prove both channels end-to-end.
    print("\n=== synthetic high-impact item → REAL dual-channel send ===")
    synthetic = {
        "headline": "ATLAS TEST: Fed signals surprise rate cut as exchange hack drains funds",
        "source": "ATLAS-Test",
        "published_dhaka": _now_dhaka(),
        "seen_at": _now_dhaka(),
    }
    synthetic["score"] = score_headline(synthetic["headline"], 1.0)["score"]
    synthetic["tier"] = score_headline(synthetic["headline"], 1.0)["tier"]
    synthetic["direction"] = infer_news_direction(synthetic["headline"])
    print("\n--- rendered Telegram (HTML) ---")
    print(format_breaking_telegram(synthetic))
    print("\n--- rendered Discord embed ---")
    import json

    from src.outputs.discord import build_breaking_embed

    print(json.dumps(build_breaking_embed(synthetic), indent=2, ensure_ascii=False))
    print("\n--- sending for real (no-ops without creds) ---")
    await dispatch_breaking_alert(synthetic)
    print("done — check Telegram + Discord if creds are set.")


if __name__ == "__main__":  # pragma: no cover
    import sys

    # Headlines / arrows / box-drawing are UTF-8 — make Windows consoles safe
    # (stderr too, for the WARNING/INFO log lines).
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s - %(message)s",
    )
    # httpx logs each request URL at INFO; the Telegram URL embeds the bot token, so
    # quiet httpx to keep the secret out of logs (mirrors telegram.py / calendar.py).
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        asyncio.run(_demo())
    except KeyboardInterrupt:
        pass
