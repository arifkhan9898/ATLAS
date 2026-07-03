# ATLAS — Installation, Run & Operation Guide

ATLAS is a personal **trading intelligence layer** for manual, discretionary
trading. It does **not** place trades and never auto-executes — it tells you
**when** to trade, **what bias** to hold on BTC and XAUUSD (via PAXG), and **when
to stand down** around high-impact news. The output is one unified market state,
surfaced as a **local dashboard** and **Telegram + Discord alerts**.

> **Advisory only.** Every number on the screen is reference for *your* decision.
> ATLAS places no orders. (See `CLAUDE.md` for the full project spec.)

All times are **Asia/Dhaka (UTC+6)**.

---

## Table of contents

1. [Prerequisites](#1-prerequisites)
2. [Installation](#2-installation)
3. [Configuration (.env)](#3-configuration-env)
4. [Running ATLAS](#4-running-atlas)
5. [Operating the dashboard](#5-operating-the-dashboard)
6. [Alerts (Telegram / Discord)](#6-alerts-telegram--discord)
7. [Daily operation checklist](#7-daily-operation-checklist)
8. [HTTP / WebSocket endpoints](#8-http--websocket-endpoints)
9. [Troubleshooting](#9-troubleshooting)
10. [Stopping the system](#10-stopping-the-system)
11. [Running the tests](#11-running-the-tests)

---

## 1. Prerequisites

| Need | Version | Notes |
|---|---|---|
| **Python** | 3.11+ | 3.13 works. `python --version` |
| **Node.js + npm** | Node 18+ / npm 9+ | only to build the dashboard. `node --version` |
| **OS** | Windows / macOS / Linux | developed on Windows 11 |
| **Internet** | required | Binance market data, economic calendar, RSS news |

No paid APIs are required. No MT5. Gold (XAUUSD) is tracked via **PAXGUSDT** on
Binance.

---

## 2. Installation

From the project root (`...\ATLAS`).

### 2a. Python backend

```bash
# (recommended) create an isolated environment
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS/Linux:
# source .venv/bin/activate

# install the pinned dependencies
pip install -r requirements.txt
or
python -m pip install -r requirements.txt
```

### 2b. Dashboard (React)

```bash
cd dashboard
npm install        # first time only — pulls react, react-dom, vite
npm run build      # produces dashboard/dist/  (needed for one-command serving)
cd ..
```

> `npm run build` is what lets the single backend process serve the dashboard at
> `/`. Skip it only if you intend to run the Vite dev server separately (see
> [§4 Dev mode](#4b-dev-mode-hot-reload)).

That's the whole install. The dashboard uses inline styles — no Tailwind/CSS build
step beyond Vite.

---

## 3. Configuration (.env)

The core system (live prices, the dashboard, the stance/bias engine) runs **with
no `.env` at all**. You only need it to deliver **alerts**.

```bash
# copy the template, then fill in real values
cp .env.example .env        # Windows: copy .env.example .env
```

| Variable | Required for | How to get it |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | Telegram alerts | message **@BotFather** → `/newbot` |
| `TELEGRAM_CHAT_ID` | Telegram alerts | your numeric chat/channel id |
| `DISCORD_WEBHOOK_URL` | Discord alerts | channel → Integrations → Webhooks |
| `FRED_API_KEY` | *optional* US10Y enrichment | <https://fred.stlouisfed.org/docs/api/api_key.html> |

- **Never commit `.env`** — it is git-ignored. Commit `.env.example` only.
- Missing secrets degrade gracefully: the system logs a warning and keeps running;
  alert sends become no-ops instead of crashing.
- For Telegram to deliver, you must **start a chat with your bot** (send it
  `/start`) at least once, or it returns `403 bot blocked`.

---

## 4. Running ATLAS

### 4a. One command (recommended)

After `npm run build`, one process serves the **dashboard + API + WebSocket**:

```bash
python -m src.main
```

Then open **<http://127.0.0.1:8000/>**.

Startup takes ~20s (it seeds 24h of BTC + PAXG candles over REST, refreshes the
calendar, and silently seeds the news store) before it serves the first state — so
the dashboard never shows an empty or fake first reading. The console logs the
ordered startup:

```
Price collector ready=True (BTC + PAXG seeded/live)
Calendar refreshed at startup — source=LIVE
News store silent-seeded (0 alerts on the backlog).
First AtlasState built — server ready to serve.
Scheduler started — calendar refresh + 06:00 morning brief armed.
Dashboard static mount active — serving .../dashboard/dist at /
Application startup complete.
```

The state then **rebuilds and broadcasts every 30 seconds** (the heartbeat).

### 4b. Dev mode (hot-reload)

For editing the dashboard with instant reload, run two terminals:

```bash
# Terminal 1 — backend (API + WebSocket on :8000)
python -m src.main

# Terminal 2 — Vite dev server (:5173, hot-reload)
cd dashboard
npm run dev
```

Open **<http://localhost:5173>**. The dashboard auto-detects the dev port and
connects to `ws://127.0.0.1:8000/ws` (CORS for :5173 is already allowed).

### 4c. From your phone / another device on the LAN

With the one-command server running, find the host machine's LAN IP and open
`http://<that-ip>:8000/` on your phone. The dashboard derives the WebSocket URL
from the address bar, so it connects without any change.
*(The server binds `127.0.0.1` by default; to expose it on the LAN, set
`API_HOST = "0.0.0.0"` in `config/settings.py` and allow the port through the
firewall.)*

---

## 5. Operating the dashboard

The dashboard is read-only. Top to bottom:

### Connection status pill (top header) — read this first

This is the honesty signal. **Never trust prices unless it is green LIVE.**

| Pill | Meaning | What to do |
|---|---|---|
| 🟢 **LIVE · updated Ns ago** | socket open, fresh data flowing | normal |
| 🟠 **STALE · no update in Ns** | socket open but data stopped (>65s) | **don't trust the prices** — they're last-known |
| 🟠 **RECONNECTING…** | socket dropped, retrying with backoff | wait — it recovers on its own |
| 🔴 **DISCONNECTED · backend unreachable** | gave up after 6 tries (still retrying) | start/restart the ATLAS service |
| ⚪ **Connecting to ATLAS…** | first connection not made yet | wait a few seconds |

When the feed is not LIVE (or stale), the **price + bias panels visibly
desaturate** so a frozen price is never mistaken for a current one. If a single
asset's own feed goes quiet, that panel shows a **STALE** badge even while the
connection is green.

### Macro strip

`DXY · US10Y · BTC CVD · SESSION · NEWS RISK · CONNECTION`. Every cell shows a
**real value or “—”** — DXY/US10Y read “—” this version (optional enrichment not
wired). BTC CVD is real (negative = net selling pressure).

### Stance bar — the single most important readout

One of three stances, with the binding reason and the next high-impact event:

| Stance | Meaning |
|---|---|
| 🟢 **AGGRESSIVE** | clean GREEN session + a strong, confirmed bias — conditions favourable |
| 🟠 **CAUTIOUS** | tradeable but no strong edge, news approaching, volatility spike, or stale data — reduce size |
| 🔴 **STAND DOWN** | Tier-1 news imminent (≤30 min) or a dead/RED session — do not enter |

### Asset panels — BTC and XAU (via PAXG)

Price, 1h/24h change, sparkline, **bias** (BULLISH/BEARISH/NEUTRAL + 0–100
strength), the plain-English reason, and VWAP / ATR% / VWAP-position stats. “XAU /
USD · via PAXG” is labelled honestly — gold is tracked through PAXGUSDT.

### News risk meter

Gauge position maps the **news risk level** (LOW → CRITICAL); the centre shows
**minutes to the next Tier-1 event**. The standdown rows light up as that event
crosses **90 min** (reduce size) and **30 min** (stand down). “No Tier 1 event
scheduled” + LOW when nothing is ahead.

### Session timeline

All 10 Dhaka windows, colour = quality (GREEN/YELLOW/RED), the current one badged
**NOW**, finished ones dimmed. Auto-advances every cycle.

### Event timeline (today)

Today's economic events with time, tier (T1/T2/T3 colour), and the §8 BTC/XAU
direction-if-hot arrows. The next event is highlighted; released ones are dimmed.
“No events scheduled today.” when empty.

### Alert feed

Live contextual alerts (from the engine) **plus** breaking-news alerts, colour +
icon by type (⛔ DANGER / ⚠ WARNING / ◆ SUCCESS / ◈ INFO). “No active alerts.”
when quiet.

> **Key divergence to watch:** a hot CPI/PCE print pushes **BTC down while XAU up
> simultaneously**. Alerts flag this explicitly. Never trade the first 1–2 candles
> after a release — the 3rd candle shows direction.

---

## 6. Alerts (Telegram / Discord)

Once `.env` is configured, ATLAS sends three alert types (Telegram primary,
Discord mirrors via webhook):

| Type | When | Contents |
|---|---|---|
| **A — Morning Brief** | 06:00 Dhaka daily | today's events + times, session windows w/ blackouts, BTC & XAU bias, overall stance |
| **B — Pre-Event Warning** | 45 min before a Tier-1 event | event, minutes-until, expected BTC/XAU direction, CPI/PCE divergence note, standdown time |
| **C — Breaking News** | real-time, impact score ≥ 4/5 | headline, source, score, BTC/XAU direction, suggested action |

No `.env`? These become safe no-ops (logged, never crash). The dashboard works
regardless.

---

## 7. Daily operation checklist

1. Start the service: `python -m src.main` (or confirm it's already running).
2. Open <http://127.0.0.1:8000/>; confirm the pill is **🟢 LIVE**.
3. Read the **stance** — it's your headline (AGGRESSIVE / CAUTIOUS / STAND DOWN).
4. Check the **next Tier-1 event** countdown; respect the 90-min / 30-min rows.
5. Use the **bias** panels for direction, the **session timeline** for *when*.
6. If the pill turns 🟠/🔴, treat the prices as not-current until it's green again.

---

## 8. HTTP / WebSocket endpoints

Base URL `http://127.0.0.1:8000` (the same process that serves the dashboard).

| Endpoint | Purpose |
|---|---|
| `GET /` | the dashboard (when built), else a JSON index |
| `GET /api/state` | the full current market-state JSON |
| `GET /api/health` | operational truth (status, uptime, prices, calendar source, feed health) |
| `WS /ws` | live state on connect, then every 30s heartbeat |

`/api/health` returns **`"degraded"`** (not an error) whenever a price is stale,
the calendar is on its hardcoded fallback, or any news feed is down — this is
honest reporting, not a crash.

---

## 9. Troubleshooting

| Symptom | Cause / Fix |
|---|---|
| Dashboard shows **DISCONNECTED** | backend isn't running → `python -m src.main`. It auto-reconnects once the backend is back — no page refresh needed. |
| `/` returns **JSON**, not the dashboard | you haven't built it → `cd dashboard && npm run build`, then reload. |
| **STALE** pill but backend is up | the data feed paused; usually self-heals on the next heartbeat. If it persists, restart the backend (likely a dropped Binance socket — it re-seeds on reconnect). |
| Health is **degraded**, "Reuters: down" | known: the Reuters RSS returns 404. The other feeds (CoinDesk, ForexLive) keep working — not a real problem. |
| Calendar source = **fallback** | the live economic-calendar feed was unreachable/thin; ATLAS uses the built-in 2026 calendar. It retries every 30 min. |
| Prices read **0 / “—”** at startup | the collector hasn't seeded yet (~20s) or has no internet. Wait, or check connectivity. |
| Telegram alert not delivered | `.env` missing token/chat id, **or** you never sent the bot `/start` (→ `403 blocked`). |
| `Address already in use` on :8000 | another ATLAS instance is running, or the port is taken. Stop it, or change `API_PORT` in `config/settings.py`. |
| `npm run build` fails | ensure Node 18+ (`node --version`); delete `dashboard/node_modules` and re-run `npm install`. |
| Em-dashes look odd in the **console** | cosmetic Windows console encoding only; the dashboard and JSON render correctly. |

---

## 10. Stopping the system

Press **Ctrl-C** in the terminal running `python -m src.main`. Shutdown is clean —
it cancels every background task, stops the scheduler, and closes the price socket
(no traceback spew).

---

## 11. Running the tests

```bash
python -m pytest -q
```

The full backend suite (254 tests) covers the session clock, price math, the
stance/bias engine, calendar, news scoring, alerts, the API, and the dashboard
enrichment. It runs fully offline — no network, no live sockets.

---

*ATLAS v1.0 — for manual trading reference only. It never executes trades.*
