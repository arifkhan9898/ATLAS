# ATLAS Dashboard (Session 8)

The visual cockpit for ATLAS. A dependency-light Vite + React app (React +
ReactDOM + Vite only, inline styles — no Tailwind) that reads the live
`AtlasState` from the FastAPI WebSocket built in Session 7 and renders the real
BTC + PAXG prices, the current session, the stance, the news risk, today's
events, and the alert feed — updating on the ~30s heartbeat.

**ATLAS never executes trades** (CLAUDE.md §2). This is advisory display only.

---

## The four things this dashboard gets right

1. **Connection honesty** — it never shows frozen data as live. Four connection
   states (`connecting` / `live` / `reconnecting` / `disconnected`) plus a **STALE**
   overlay when the socket is open but data stopped flowing. A frozen price is the
   single most dangerous failure for a trading dashboard, so the price + bias areas
   visibly desaturate the moment the feed isn't current.
2. **Auto-reconnect with backoff** — when the socket drops (backend restart,
   network blip) the hook reconnects with capped exponential backoff and recovers
   on its own. No manual refresh after a backend restart.
3. **Honest placeholders** — fields the backend doesn't produce (DXY, US10Y this
   session) show `—`, never a fabricated number. The mock's invented BTC dominance /
   Fear & Greed / funding-rate cells are replaced with real fields (BTC CVD,
   session quality, news risk, connection status).
4. **Per-asset staleness** — if a snapshot reports `is_stale` (the Session 2 guard),
   that specific asset panel badges **STALE** even when the connection itself is live.

---

## Dev flow (hot-reload)

Two terminals from the project root:

```bash
# Terminal 1 — the ATLAS backend (FastAPI + WebSocket on :8000)
python -m src.main

# Terminal 2 — the Vite dev server (:5173, hot-reload)
cd dashboard
npm install        # first time only
npm run dev
```

Open <http://localhost:5173>. The hook connects to `ws://127.0.0.1:8000/ws`
(CORS for :5173 was configured in Session 7). Edits hot-reload instantly.

---

## One-command flow (runs with the system)

Build the dashboard once, then the single backend process serves everything:

```bash
cd dashboard
npm install        # first time only
npm run build      # → dashboard/dist/

cd ..
python -m src.main
```

Open <http://127.0.0.1:8000/>. The same process now serves the **dashboard**, the
**API** (`/api/state`, `/api/health`), and the **WebSocket** (`/ws`). When served
same-origin, the WS URL derives from `window.location`, so it also works from a
phone on the LAN (`http://<your-LAN-ip>:8000/`) with no reconfiguration.

> If `dashboard/dist` doesn't exist, `/` falls back to the JSON API index — dev
> mode (Vite) still works untouched.

---

## Structure (CLAUDE.md §4)

```
dashboard/
├── index.html
├── vite.config.js
├── package.json
└── src/
    ├── main.jsx                 # React entry
    ├── App.jsx                  # composition + the hook + connection chrome
    ├── config.js                # WS_URL (window.location-aware) + reconnect/stale tuning
    ├── theme.js                 # shared colour tokens + placeholder-safe fmt/fmtMin helpers
    ├── hooks/
    │   └── useAtlasState.js     # THE WebSocket hook (reconnect + staleness)
    └── components/
        ├── ConnectionStatus.jsx # the honesty banner
        ├── StanceBar.jsx
        ├── AssetPanel.jsx       # BTC and XAU (via PAXG)
        ├── NewsRiskMeter.jsx
        ├── SessionTimeline.jsx
        ├── EventTimeline.jsx
        ├── AlertFeed.jsx
        └── MacroStrip.jsx
```

### Connection tuning (`src/config.js`)

| Constant | Default | Meaning |
|---|---|---|
| `WS_URL` | `ws://127.0.0.1:8000/ws` (dev) | same-origin when served from FastAPI |
| `RECONNECT_BASE_MS` | `1000` | backoff base |
| `RECONNECT_MAX_MS` | `15000` | backoff ceiling |
| `RECONNECT_MAX_ATTEMPTS` | `6` | failures before status flips to `disconnected` |
| `STALE_THRESHOLD_S` | `65` | ≈ 2× the 30s heartbeat — one missed beat tolerated, two is stale |
