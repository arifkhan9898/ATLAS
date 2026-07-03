# ATLAS — VPS & tmux Quick Reference

Companion to [`deploy/README_AWS.md`](README_AWS.md) (the full first-time deployment
runbook — read that one first if the service isn't installed yet). This doc is a fast
lookup for the two things you'll do most often afterward: **connecting to the box**
and **running things inside tmux** so they survive a dropped SSH session.

ATLAS-only. If other bots share this VPS, their setup lives in their own docs — not
here.

---

## 1. Connect to the VPS

From PowerShell, go to the folder holding your PEM key and SSH in:

```powershell
cd "E:\MegaSync\t4g.micro"
ssh -i .\bananaleafs-sg.pem ubuntu@13.213.33.207
```

Equivalent one-liner from anywhere (full path to the key, no `cd` needed):

```powershell
ssh -i "E:\MegaSync\t4g.micro\bananaleafs-sg.pem" ubuntu@13.213.33.207
```

## 2. Fix "Permission denied (publickey)" — one-time

Windows PEM files often inherit ACLs that OpenSSH rejects outright. Open **PowerShell
as Administrator** and run once:

```powershell
icacls "E:\MegaSync\t4g.micro\bananaleafs-sg.pem" /inheritance:r
icacls "E:\MegaSync\t4g.micro\bananaleafs-sg.pem" /remove "Authenticated Users"
icacls "E:\MegaSync\t4g.micro\bananaleafs-sg.pem" /grant:r "$($env:USERNAME):(R)"
```

Then reconnect using either command from §1.

## 3. Disconnect

```bash
exit
```

## 4. Initial server setup — one time only

Already done if you followed `deploy/README_AWS.md` §2. Reference only:

```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y python3-pip python3-venv git tmux unzip htop tree
python3 --version
uname -m
```

## 5. ATLAS project directory + environment

`deploy/README_AWS.md` §3 clones to `~/atlas`, and `deploy/atlas.service`'s
`WorkingDirectory=` / `ExecStart=` are pinned to `/home/ubuntu/atlas`. **If your actual
clone lives somewhere else (e.g. under `~/Bots/ATLAS`), the unit file must be edited to
match or the systemd service will fail to start.** Confirm the real path any time with:

```bash
systemctl show atlas -p WorkingDirectory
```

Environment setup (path below is `~/atlas` — swap in your real path if different):

```bash
cd ~/atlas
ls -la
python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

## 6. Run ATLAS as a systemd service

Full install steps: `deploy/README_AWS.md` §6. Quick reference:

```bash
cd ~/atlas                                          # project root — deploy/ path is relative
sudo cp deploy/atlas.service /etc/systemd/system/atlas.service
sudo systemctl daemon-reload
sudo systemctl enable --now atlas                   # start now + auto-start on boot
```

This is the **only** way the 24/7 service should run. Don't launch
`python -m src.main` by hand and expect it to survive a reboot or crash — that's what
systemd's `Restart=always` is for.

## 7. Run ATLAS manually (smoke test / debugging only)

Only for the one-time smoke test (`deploy/README_AWS.md` §5) or interactive debugging
(§8 there) — never as a substitute for the systemd service. Always run it inside tmux
(§8 below) so a dropped SSH session doesn't kill it:

```bash
ATLAS_API_HOST=0.0.0.0 venv/bin/python -m src.main
```

Health check from your local machine:

```bash
curl -s http://13.213.33.207:8000/api/health | python3 -m json.tool
```

(Watch for a doubled `http://http://` if you're pasting from an old note — the URL
above is the corrected form.)

---

## 8. tmux — keep things running after SSH disconnects

tmux is already installed if you followed §4 (`sudo apt install tmux -y`). Confirm:

```bash
tmux -V
```

### Create a session

```bash
tmux new -s atlas
```

You're now inside the session. Move to the project and activate the venv:

```bash
cd ~/atlas
source venv/bin/activate
```

### Start a foreground process (e.g. the smoke test)

```bash
python -m src.main
```

### Detach — leave it running in the background

Press `Ctrl+B`, release both keys, then press `D`:

```
[detached (from session atlas)]
```

The process keeps running after you disconnect.

### Reconnect later

```powershell
ssh -i .\bananaleafs-sg.pem ubuntu@13.213.33.207
```

```bash
tmux ls                     # list sessions, e.g.:  atlas: 1 windows
tmux attach -t atlas        # reattach — NOT "tmux new -t atlas", that creates a duplicate
tmux attach -d -t atlas     # force-attach if it's already attached elsewhere
```

### Stop the running process

Inside the tmux session: `Ctrl+C`.

### Exit the tmux shell / kill the session

```bash
exit                        # or Ctrl+D — ends the session if it's the only pane
tmux kill-session -t atlas  # kill it explicitly, from inside or outside
tmux kill-server            # nuke every tmux session on the box
```

### Verify the process is still running

```bash
tmux ls
ps -ef | grep python
```

---

## tmux cheat sheet

| Action | Command / keys |
|---|---|
| Create session | `tmux new -s atlas` |
| List sessions | `tmux ls` |
| Attach (reconnect) | `tmux attach -t atlas` |
| Force attach (already attached elsewhere) | `tmux attach -d -t atlas` |
| Detach (keeps process running) | `Ctrl+B`, then `D` |
| Scroll output | `Ctrl+B`, then `[` — arrows/PgUp to scroll, `q` to leave |
| Stop the running process | `Ctrl+C` |
| Exit shell / end session | `exit` or `Ctrl+D` |
| Kill session | `tmux kill-session -t atlas` |
| Kill all sessions | `tmux kill-server` |

If SSH drops while attached, nothing is lost — log back in and `tmux attach -t atlas`
puts you exactly where you were.
