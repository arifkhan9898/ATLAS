"""ATLAS — hardcoded fallback economic calendar for 2027 (CLAUDE.md §6).

Extends ``config/events_2026.py`` so the always-on safety net does not lapse when
2026 ends (AUDIT_REPORT.md M4 / C2). calendar.py seeds its cache with BOTH lists.

Unlike the 2026 file (pattern-based), every date below comes from the OFFICIAL
published schedules (build date 2026-12-15):
  • FOMC   — Federal Reserve 2027 calendar as REVISED 2026-11-12 (Dec 7-8 meeting
             moved to Nov 16-17). The Oct 26-27 meeting is a strategy-only session
             with NO policy decision, so it is deliberately NOT listed.
  • CPI / NFP — BLS 2027 release schedules (Employment Situation, CPI).
  • PCE / GDP Advance — BEA 2027 schedule; Personal Income & Outlays now releases
             the SAME day and time as GDP (BEA, effective Feb 2026).
  • PPI    — omitted: the 2027 PPI dates could not be confirmed against BLS at build
             time, and a guessed Tier-2 date is worse than none (the live feed still
             carries PPI each week).
Dates are tentative per the agencies and may be revised — the live faireconomy feed
owns the current week, so a revision is only a risk when the feed is down.

────────────────────────────────────────────────────────────────────────────
Dhaka time conversion — US Daylight Saving 2027 runs Mar 14 – Nov 7:
  • 8:30 AM ET release : EST → 19:30 Dhaka, EDT → 18:30 Dhaka (same calendar day)
  • 2:00 PM ET FOMC    : EST → 01:00 Dhaka, EDT → 00:00 Dhaka (NEXT calendar day)
────────────────────────────────────────────────────────────────────────────
"""
from __future__ import annotations

from config.events_2026 import _event

# Directions follow the same §8 table as events_2026.py.
EVENTS_2027: list[dict] = [
    # ── January (EST) ──
    _event("NFP", "US Non-Farm Payrolls (Dec)", "2027-01-08T19:30:00+06:00", 1, "bearish", "mixed"),
    _event("CPI", "US CPI Inflation Data (Dec)", "2027-01-13T19:30:00+06:00", 1, "bearish", "bullish"),
    _event("FOMC", "FOMC Rate Decision (Jan 26-27 meeting)", "2027-01-28T01:00:00+06:00", 1, "bearish", "bearish"),
    _event("GDP", "US GDP Advance (Q4)", "2027-01-28T19:30:00+06:00", 1, "bullish", "bearish"),
    _event("PCE", "US Core PCE Price Index (Dec)", "2027-01-28T19:30:00+06:00", 1, "bearish", "bullish"),

    # ── February (EST; no FOMC) ──
    _event("NFP", "US Non-Farm Payrolls (Jan)", "2027-02-05T19:30:00+06:00", 1, "bearish", "mixed"),
    _event("CPI", "US CPI Inflation Data (Jan)", "2027-02-11T19:30:00+06:00", 1, "bearish", "bullish"),
    _event("PCE", "US Core PCE Price Index (Jan)", "2027-02-25T19:30:00+06:00", 1, "bearish", "bullish"),

    # ── March (EST until Mar 14, EDT after) ──
    _event("NFP", "US Non-Farm Payrolls (Feb)", "2027-03-05T19:30:00+06:00", 1, "bearish", "mixed"),
    _event("CPI", "US CPI Inflation Data (Feb)", "2027-03-10T19:30:00+06:00", 1, "bearish", "bullish"),
    _event("FOMC", "FOMC Rate Decision (Mar 16-17 meeting)", "2027-03-18T00:00:00+06:00", 1, "bearish", "bearish"),
    _event("PCE", "US Core PCE Price Index (Feb)", "2027-03-31T18:30:00+06:00", 1, "bearish", "bullish"),

    # ── April (EDT) ──
    _event("NFP", "US Non-Farm Payrolls (Mar)", "2027-04-02T18:30:00+06:00", 1, "bearish", "mixed"),
    _event("CPI", "US CPI Inflation Data (Mar)", "2027-04-13T18:30:00+06:00", 1, "bearish", "bullish"),
    _event("FOMC", "FOMC Rate Decision (Apr 27-28 meeting)", "2027-04-29T00:00:00+06:00", 1, "bearish", "bearish"),
    _event("GDP", "US GDP Advance (Q1)", "2027-04-29T18:30:00+06:00", 1, "bullish", "bearish"),
    _event("PCE", "US Core PCE Price Index (Mar)", "2027-04-29T18:30:00+06:00", 1, "bearish", "bullish"),

    # ── May (EDT; no FOMC) ──
    _event("NFP", "US Non-Farm Payrolls (Apr)", "2027-05-07T18:30:00+06:00", 1, "bearish", "mixed"),
    _event("CPI", "US CPI Inflation Data (Apr)", "2027-05-12T18:30:00+06:00", 1, "bearish", "bullish"),
    _event("PCE", "US Core PCE Price Index (Apr)", "2027-05-27T18:30:00+06:00", 1, "bearish", "bullish"),

    # ── June (EDT) ──
    _event("NFP", "US Non-Farm Payrolls (May)", "2027-06-04T18:30:00+06:00", 1, "bearish", "mixed"),
    _event("CPI", "US CPI Inflation Data (May)", "2027-06-10T18:30:00+06:00", 1, "bearish", "bullish"),
    _event("FOMC", "FOMC Rate Decision (Jun 8-9 meeting)", "2027-06-10T00:00:00+06:00", 1, "bearish", "bearish"),
    _event("PCE", "US Core PCE Price Index (May)", "2027-06-25T18:30:00+06:00", 1, "bearish", "bullish"),

    # ── July (EDT) ──
    _event("NFP", "US Non-Farm Payrolls (Jun)", "2027-07-02T18:30:00+06:00", 1, "bearish", "mixed"),
    _event("CPI", "US CPI Inflation Data (Jun)", "2027-07-14T18:30:00+06:00", 1, "bearish", "bullish"),
    _event("FOMC", "FOMC Rate Decision (Jul 27-28 meeting)", "2027-07-29T00:00:00+06:00", 1, "bearish", "bearish"),
    _event("GDP", "US GDP Advance (Q2)", "2027-07-29T18:30:00+06:00", 1, "bullish", "bearish"),
    _event("PCE", "US Core PCE Price Index (Jun)", "2027-07-29T18:30:00+06:00", 1, "bearish", "bullish"),

    # ── August (EDT; no FOMC) ──
    _event("NFP", "US Non-Farm Payrolls (Jul)", "2027-08-06T18:30:00+06:00", 1, "bearish", "mixed"),
    _event("CPI", "US CPI Inflation Data (Jul)", "2027-08-11T18:30:00+06:00", 1, "bearish", "bullish"),
    _event("PCE", "US Core PCE Price Index (Jul)", "2027-08-25T18:30:00+06:00", 1, "bearish", "bullish"),

    # ── September (EDT) ──
    _event("NFP", "US Non-Farm Payrolls (Aug)", "2027-09-03T18:30:00+06:00", 1, "bearish", "mixed"),
    _event("CPI", "US CPI Inflation Data (Aug)", "2027-09-14T18:30:00+06:00", 1, "bearish", "bullish"),
    _event("FOMC", "FOMC Rate Decision (Sep 14-15 meeting)", "2027-09-16T00:00:00+06:00", 1, "bearish", "bearish"),
    _event("PCE", "US Core PCE Price Index (Aug)", "2027-09-30T18:30:00+06:00", 1, "bearish", "bullish"),

    # ── October (EDT; Oct 26-27 FOMC = strategy-only, no decision → not listed) ──
    _event("NFP", "US Non-Farm Payrolls (Sep)", "2027-10-08T18:30:00+06:00", 1, "bearish", "mixed"),
    _event("CPI", "US CPI Inflation Data (Sep)", "2027-10-14T18:30:00+06:00", 1, "bearish", "bullish"),
    _event("GDP", "US GDP Advance (Q3)", "2027-10-28T18:30:00+06:00", 1, "bullish", "bearish"),
    _event("PCE", "US Core PCE Price Index (Sep)", "2027-10-28T18:30:00+06:00", 1, "bearish", "bullish"),

    # ── November (EDT until Nov 7, EST after) ──
    _event("NFP", "US Non-Farm Payrolls (Oct)", "2027-11-05T18:30:00+06:00", 1, "bearish", "mixed"),
    _event("CPI", "US CPI Inflation Data (Oct)", "2027-11-10T19:30:00+06:00", 1, "bearish", "bullish"),
    _event("FOMC", "FOMC Rate Decision (Nov 16-17 meeting)", "2027-11-18T01:00:00+06:00", 1, "bearish", "bearish"),
    _event("PCE", "US Core PCE Price Index (Oct)", "2027-11-24T19:30:00+06:00", 1, "bearish", "bullish"),

    # ── December (EST; no FOMC — moved to Nov) ──
    _event("NFP", "US Non-Farm Payrolls (Nov)", "2027-12-03T19:30:00+06:00", 1, "bearish", "mixed"),
    _event("CPI", "US CPI Inflation Data (Nov)", "2027-12-10T19:30:00+06:00", 1, "bearish", "bullish"),
    _event("PCE", "US Core PCE Price Index (Nov)", "2027-12-22T19:30:00+06:00", 1, "bearish", "bullish"),
]
