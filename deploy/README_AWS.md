# ATLAS — AWS Deployment Runbook (Session 9)

Goal: the whole ATLAS service (`python -m src.main` — API + WebSocket + collectors +
schedulers, one process) running 24/7 on a single EC2 instance under systemd.

ATLAS is **advisory only** — it never executes trades (CLAUDE.md §2). Nothing in this
deployment needs exchange API keys.

---

## 0. Pick the region FIRST — Binance geo-blocks US IPs (hard dependency)

Both `api.binance.com` and the live WebSocket `stream.binance.com:9443` return
**HTTP 451** from US IP ranges — that includes `us-east-1`, `us-east-2`, `us-west-*`.
The REST seed can fall back to the `data-api.binance.vision` mirror, but the **WS
stream has no mirror**: in a US region ATLAS gets no live prices at all and sits
permanently stale/degraded.

Use a non-US region. Good choices (close to Binance infra and to Dhaka):

| Region | Notes |
|---|---|
| `ap-southeast-1` (Singapore) | recommended — low latency to both Binance and Dhaka |
| `ap-northeast-1` (Tokyo) | Binance's own infra region |
| `eu-central-1` (Frankfurt) | fine alternative |

**Verify from the instance before doing anything else** (step 4 below):

```bash
curl -s https://api.binance.com/api/v3/ping     # want: {}   (a 451 page = wrong region)
```

## 1. Launch the instance

- **AMI:** Ubuntu Server 24.04 LTS (ships Python 3.12 — ATLAS needs 3.11+).
- **Type:** `t3.small` recommended (`t3.micro` works; less headroom for pip builds).
- **Storage:** default 8 GB gp3 is plenty (`data/` grows slowly; alert log self-rotates at 5 MB).
- **Security group:**
  - Inbound `22/tcp` — **My IP only**.
  - Inbound `8000/tcp` — **My IP only**, not `0.0.0.0/0`. The API/dashboard has **no
    authentication**; anyone who can reach the port sees your full trading state.
  - Outbound — leave the default *allow all* (Binance WS/REST, 10 RSS feeds,
    faireconomy calendar, Telegram, Discord, Yahoo, FRED are all outbound HTTPS/WSS).
- Leave the host clock/timezone at **UTC** (EC2 default). ATLAS stores UTC internally
  and renders Asia/Dhaka itself (CLAUDE.md §2) — do NOT set the OS timezone to Dhaka.

## 2. Install system packages

```bash
sudo apt update && sudo apt -y upgrade
sudo apt -y install python3-venv python3-pip git
```

## 3. Get the code

The dashboard build (`dashboard/dist/`) is **committed to the repo**, so a plain clone
is fully self-contained — **no Node.js needed on the server**.

```bash
cd ~
git clone <YOUR_REPO_URL> atlas
cd atlas
python3 -m venv venv
venv/bin/pip install -r requirements.txt      # prod pins only — no pytest on the box
```

(No git remote? `scp -r` the project folder — excluding `venv/`, `node_modules/`,
`data/` — to `/home/ubuntu/atlas` instead.)

## 4. Region check + secrets

```bash
curl -s https://api.binance.com/api/v3/ping   # must print {} — if 451, relaunch in a non-US region
nano .env                                     # create it — .env is git-ignored, it never travels via git
```

Copy the contents from your local `.env` (template: `.env.example`):
`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `DISCORD_WEBHOOK_URL`, `FRED_API_KEY`
(optional). Inline `# comments` on value lines are fine — python-dotenv strips them.

## 5. Smoke test (foreground, before systemd)

A foreground process dies with your SSH session — a dropped connection here kills the
smoke test mid-run. Run it inside **tmux** so it survives disconnects (tmux is
preinstalled on Ubuntu AMIs; if not: `sudo apt -y install tmux`):

```bash
tmux new -s atlas                 # open a persistent session named "atlas"
cd ~/atlas
ATLAS_API_HOST=0.0.0.0 venv/bin/python -m src.main
```

Detach (leave it running) with `Ctrl-B` then `D`; reattach any time — even from a
brand-new SSH login — with `tmux attach -t atlas`. See §8 for the fuller tmux
cheat-sheet. This is ONLY for interactive runs: the 24/7 service itself is managed
by systemd (§6), which needs no tmux.

Watch the startup order: collector seeds both symbols → calendar LIVE → news
silent-seed → first AtlasState → serving. Then, from your local machine:

- `http://<EC2_PUBLIC_IP>:8000/` → the dashboard (connection pill should go **LIVE**;
  the WS URL derives from the page location, so no frontend config is needed).
- `http://<EC2_PUBLIC_IP>:8000/api/health` → expect `"ok"` (or `"degraded"` with an
  honest reason listed — see Troubleshooting).

Optional one-off delivery check (proves the bot is `/start`-ed from this box):

```bash
venv/bin/python -m src.outputs.telegram
```

`Ctrl-C` stops it cleanly (lifespan shutdown, no tracebacks).

## 6. Install the systemd service

Run these from the **project root** — the `deploy/` path is relative, so a
`cp: cannot stat 'deploy/atlas.service'` error just means you're still in `~`:

```bash
cd ~/atlas
sudo cp deploy/atlas.service /etc/systemd/system/atlas.service
sudo systemctl daemon-reload
sudo systemctl enable --now atlas          # start now + auto-start on boot
```

If `cd ~/atlas` says no such directory, check the clone's name with `ls ~` — cloning
without the `atlas` argument (`git clone <url>` alone) names the folder after the
repo. Either rename it (`mv ~/<repo-name> ~/atlas`) or edit the paths in the unit
file (`WorkingDirectory=` and `ExecStart=`) to match — the unit assumes
`/home/ubuntu/atlas` with the venv at `/home/ubuntu/atlas/venv`.

The unit sets `ATLAS_API_HOST=0.0.0.0` itself and restarts the service on any crash
(`Restart=always`). Secrets stay in `.env`, loaded by python-dotenv — deliberately
**not** via systemd `EnvironmentFile=`, which does not strip inline comments and would
corrupt `TELEGRAM_CHAT_ID` (CLAUDE.md invariant #8).

## 7. Running the system — there is nothing more to run

Once `enable --now` succeeds, **the system is already running**: systemd started it
and keeps it running 24/7 (auto-restart on crash, auto-start on reboot). You never
run `python -m src.main` yourself on the server — that command is only for the
one-time foreground smoke test (§5) or debugging (§8). Confirm it's up:

```bash
systemctl status atlas          # want: "active (running)"
journalctl -u atlas -f          # live logs — watch the startup sequence:
                                # collector seeds BTC+PAXG → calendar LIVE →
                                # news silent-seed → first AtlasState → serving
```

Then from your own machine (browser):

- `http://<EC2_PUBLIC_IP>:8000/` — the dashboard; the connection pill should go **LIVE**
- `http://<EC2_PUBLIC_IP>:8000/api/health` — expect `"ok"`, or `"degraded"` with the
  reason named

(The public IP is on the EC2 console instance page. Your inbound rule must allow
port 8000 **from your current IP** — a "My IP" rule goes stale when your IP changes.)

**Prove 24/7:** `sudo reboot`, wait a minute, then hit `/api/health` again without
touching SSH — the service must have come back on its own.

The 06:00 Asia/Dhaka morning brief, pre-event warnings, and breaking-news alerts all
run inside this one process — nothing else to schedule on the host (no cron).

## 8. Day-2 operations

| Task | Command |
|---|---|
| Live logs | `journalctl -u atlas -f` |
| Last 100 log lines | `journalctl -u atlas -n 100` |
| Restart | `sudo systemctl restart atlas` |
| Stop / start | `sudo systemctl stop atlas` / `sudo systemctl start atlas` |
| Deploy an update | `cd ~/atlas && git pull && venv/bin/pip install -r requirements.txt && sudo systemctl restart atlas` |
| Manual STANDDOWN kill-switch | `touch ~/atlas/data/force_standdown` (remove the file to clear — live, no restart) |
| Health from your machine | `curl http://<EC2_IP>:8000/api/health` |

**Foreground debugging** — to run manually and watch it live, stop the service first
so port 8000 is free, and restart it when done. Do it inside tmux so a dropped SSH
connection doesn't kill the debug run:

```bash
tmux new -s atlas-debug
sudo systemctl stop atlas
cd ~/atlas
ATLAS_API_HOST=0.0.0.0 venv/bin/python -m src.main    # Ctrl-C to quit
sudo systemctl start atlas
exit                                                  # closes the tmux session
```

**tmux cheat-sheet** (for any long interactive work over SSH — foreground runs,
watching `journalctl -f`, slow `pip install`s; the systemd service itself never
needs tmux):

| Action | Command / keys |
|---|---|
| New named session | `tmux new -s <name>` |
| Detach (keeps everything running) | `Ctrl-B`, then `D` |
| List sessions | `tmux ls` |
| Reattach (works from a fresh SSH login) | `tmux attach -t <name>` |
| Scroll output | `Ctrl-B`, then `[` — arrows/PgUp to scroll, `q` to leave |
| Kill a session you're done with | `exit` inside it, or `tmux kill-session -t <name>` |

If SSH drops while attached, nothing is lost — log back in and `tmux attach -t <name>`
puts you exactly where you were.

## 8b. One checkout only — consolidate a tmux-run box onto systemd

The 2026-07-03 investigation found ATLAS running **in tmux from `~/Bots/ATLAS`** while
`atlas.service` (enabled, inactive) points at **`~/atlas`**. A reboot would silently
start the *other* checkout — different code, a different `.env`, a different `data/`
(alert log, pre-event dedup, kill-switch file). Run this once to keep exactly one:

```bash
# 1. See what is actually running and where.
tmux ls                                   # the manual run, if any
systemctl show atlas -p WorkingDirectory  # where systemd would start it
ls -d ~/atlas ~/Bots/ATLAS 2>/dev/null    # which checkouts exist

# 2. Pick the checkout that has the CURRENT code + your real .env (normally the one
#    tmux was running). Bring it up to date and give it its own venv.
cd ~/Bots/ATLAS                           # ← the one you keep
git pull
python3 -m venv venv && venv/bin/pip install -r requirements.txt

# 3. Stop the manual run so port 8000 is free.
tmux kill-session -t <name>               # name from `tmux ls`

# 4. Point systemd at the kept checkout (edit the three /home/ubuntu/atlas paths:
#    WorkingDirectory=, ExecStart=, and the venv in ExecStart=).
sudo cp deploy/atlas.service /etc/systemd/system/atlas.service
sudo sed -i 's#/home/ubuntu/atlas#/home/ubuntu/Bots/ATLAS#g' /etc/systemd/system/atlas.service
sudo systemctl daemon-reload
sudo systemctl enable --now atlas
systemctl show atlas -p WorkingDirectory  # must print the kept path

# 5. Retire the other checkout (copy data/ across first if it holds the history you want).
mv ~/atlas ~/atlas.retired                # delete later once you're sure
```

Then do the §7 reboot proof. From here on, never start `python -m src.main` by hand
except for the stop-service debugging recipe in §8.

**Hosts the service needs outbound** (EC2 default egress allows all; listed for
locked-down VPCs): `data-api.binance.vision` + `api.binance.com` (REST seed) / `stream.binance.com:9443` (prices, PAXG
bookTicker spread), `fapi.binance.com` (BTC perp funding / OI / long-short — optional, the bias
ignores it when unreachable), `nfs.faireconomy.media` (calendar), the 10 RSS feed hosts,
`api.telegram.org`, `discord.com`, and the OPTIONAL macro sources
`query1.finance.yahoo.com` (DXY + GC=F gold futures for the PAXG peg check), `api.bls.gov` (CPI/NFP actuals at release) and `api.stlouisfed.org` (US10Y — needs a free
`FRED_API_KEY` in `.env`; without it US10Y just shows "—").

## Troubleshooting

- **Port 8000 unreachable** — three usual causes, in order: security-group inbound
  rule missing/wrong source IP; service bound to loopback (must show
  `Uvicorn running on http://0.0.0.0:8000` in `journalctl`, which the unit's
  `ATLAS_API_HOST=0.0.0.0` guarantees); instance firewall (`sudo ufw status` —
  inactive by default on Ubuntu AMIs).
- **HTTP 451 / no prices / both assets stale** — US region. Relaunch the instance in
  a non-US region (§0). No configuration works around the WS geo-block.
- **`/api/health` says `degraded`** — that's the honesty surface, not necessarily an
  outage: it names the cause (a stale price feed, calendar on fallback, an RSS feed
  down, Telegram undeliverable). One dead RSS feed among ten is tolerated by design.
- **Telegram silent** — run `venv/bin/python -m src.outputs.telegram` once; a 403
  means the bot is blocked/not-`/start`-ed for that chat id.
- **Telegram commands (`/long`, `/status`…) don't answer / log shows `409 conflict`**
  — only ONE process may poll a bot. Stop the other ATLAS (e.g. a copy still running
  on your PC or in tmux) or set `TELEGRAM_COMMANDS_ENABLED = False` on one of them.
  Commands are answered only from `TELEGRAM_CHAT_ID`; anything else is ignored.
- **Trade journal** lives in `data/journal/trades.jsonl` (append-only, git-ignored).
  Back it up with the rest of `data/` before moving boxes — it is your trade history.
- **After `git pull` the dashboard looks stale** — hard-refresh the browser; the
  bundle under `/assets/` is content-hashed, the old one may be cached.
