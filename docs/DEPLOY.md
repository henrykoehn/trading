# Running qqqbot on the M1 Mac mini (Phase 6: paper trading)

The bot runs as one small Docker container that **trades every trading day by
itself**. It sleeps until 09:00 ET, trades the session, sleeps again. It skips
weekends, holidays and half days on its own.

**Disk use:** the image is ~400 MB unpacked (~130 MB download). Bot data is a few
KB per day (`events.csv`, `state.json`), and Docker's own logs are capped at 10 MB.

## 1. Prepare the Mac mini (once)
1. **Use ONE Docker runtime** that starts at boot. On 8 GB RAM, don't run two.
   - **Already running Colima** (e.g. for a media stack)? Use it: `docker context use colima`, check `docker context ls` shows `* colima`, and quit any idle OrbStack/Docker Desktop (turn off its *Start at login*). The bot needs only ~0.25 GB of headroom in the Colima VM (`colima list`).
   - Starting fresh? **OrbStack** (light on Apple Silicon, enable *Start at login*) or Docker Desktop (*Start when you sign in*, Memory ≈ 2 GB).
   - Check the VM clock matches the Mac's: `date; docker run --rm alpine date` (the container shows UTC). If it drifted, `colima restart`.
2. **Keep the Mac awake and able to recover**, or it will miss trading days:
   - System Settings → Energy: turn on *Prevent automatic sleeping when the display is off* and *Start up automatically after a power failure*.
   - Or in Terminal: `sudo pmset -a sleep 0 disksleep 0 autorestart 1`
   - System Settings → Users & Groups → *Automatically log in as* your user, so Docker starts again after a reboot.
3. **Allow the Mac to pull your private image.** On GitHub: Settings → Developer settings → Personal access tokens → *Tokens (classic)* → new token with **only `read:packages`**. Then on the Mac:
   ```bash
   docker login ghcr.io -u henrykoehn    # at "Password:" paste the TOKEN, not your Mac password
   ```
   Over SSH, if it says `error saving credentials ... User interaction is not allowed`, the token was accepted but the macOS Keychain is locked. Run `security unlock-keychain ~/Library/Keychains/login.keychain-db` (this one *does* want your Mac password) and log in again. Later `docker compose pull`s over SSH may need the same unlock first.

## 2. Create the bot folder (once)
```bash
mkdir -p ~/qqqbot/data && cd ~/qqqbot
# copy these from the repo:
#   deploy/compose.yaml  -> ~/qqqbot/compose.yaml
#   config.toml          -> ~/qqqbot/data/config.toml
nano .env        # ALPACA_API_KEY=PK...   ALPACA_SECRET_KEY=...   (PAPER keys)
chmod 600 .env
```
Layout:
```
~/qqqbot/
├── compose.yaml
├── .env                 # secrets, never in the image or git
└── data/
    ├── config.toml      # contracts, kill_switch
    └── logs/            # created by the bot: events.csv, state.json
```

## 3. Start it
```bash
cd ~/qqqbot
docker compose pull
docker compose up -d
docker compose logs -f          # Ctrl+C stops watching, not the bot
```
You should see `qqqbot daemon started (paper)`, then each trading morning `YYYY-MM-DD: running (paper)`.

Optional check that the account and data work:
```bash
docker compose run --rm qqqbot paper-check --config /data/config.toml
```

## Everyday
| Want to… | Do this |
|---|---|
| See what it did | `cat ~/qqqbot/data/logs/events.csv` (or open it in Numbers/Excel), plus the Alpaca paper dashboard |
| Stop new trades | set `kill_switch = true` in `data/config.toml` (takes effect within a minute, no restart) |
| Change contracts | edit `contracts` in `data/config.toml` |
| Update to a new version | `docker compose pull && docker compose up -d && docker image prune -f` |
| Stop the bot | `docker compose down` (if a position is open, close it in the Alpaca dashboard, or start the bot again and it will resume managing it) |

## If something goes wrong
- **`permission denied` writing `data/logs`**: run `chmod 777 ~/qqqbot/data` (the container runs as a non-root user).
- **`Missing ALPACA_API_KEY`**: check `.env` is next to `compose.yaml`.
- **`unauthorized` / `denied` pulling the image**: redo the `docker login ghcr.io` step (token expired? make a new one).
- **`User interaction is not allowed` over SSH**: `security unlock-keychain ~/Library/Keychains/login.keychain-db`, then retry.
- **Mac was asleep or off during the day**: nothing breaks. The bot resumes the next trading day, and any position left open is sold on the first minute.
