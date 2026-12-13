# Pi Radio + Podcasts

A headless web radio and podcast player for a Raspberry Pi. The Pi does the
playing and drives a DAC HAT; a tablet, phone or laptop on the same network is
the only control surface. No desktop, no browser on the Pi, no local music
library.

![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![License](https://img.shields.io/badge/license-MIT-green)

![Pi Radio + Podcasts web interface](docs/screenshot.png)

## What it does

- **Internet radio** with search across the [radio-browser.info](https://www.radio-browser.info/)
  directory (tens of thousands of stations) and a curated starter list.
- **Podcasts** searched through the iTunes directory, played from their RSS
  feeds, with per-episode resume and adjustable playback speed.
- **Favorites** for stations and shows, stored in SQLite on the Pi.
- **Now playing** with live ICY track titles, album art for the current radio
  song, transport controls and a seek bar for podcasts.
- **Volume** through the DAC's ALSA mixer.
- **Safe shutdown / reboot** buttons, guarded by a polkit rule so the web app
  itself stays unprivileged.
- **Home-screen shortcut** on the tablet (PWA manifest + icons).
- One `bash scripts/install.sh` install, two systemd services, no build step and
  no CDN assets.

## Hardware

- Raspberry Pi 3B+ (a Pi 4 or 5 works too)
- A DAC HAT. The instructions below use the official **Raspberry Pi DAC Pro**
  (`rpi-dacpro`); HiFiBerry and other PCM512x/PCM524x boards work with their own
  overlay.
- A microSD card, a 5 V power supply, and speakers or an amplifier.
- A tablet or phone with a browser on the same network.

Software: **Raspberry Pi OS Lite (64-bit, Bookworm)**. The 64-bit image is
recommended even on a 3B+; the 32-bit image can need a Rust toolchain for some
Python wheels.

## Install

### 1. Flash Raspberry Pi OS Lite

Use Raspberry Pi Imager and open the advanced settings before writing:

- hostname: `radio`
- username: `pi` (any name works, but the examples use `pi`)
- enable SSH and configure Wi-Fi/LAN

Boot the Pi and connect over SSH:

```bash
ssh pi@radio.local
```

If `radio.local` does not resolve, find the Pi's address in your router and use
that instead.

### 2. Enable the DAC

Edit the boot configuration:

```bash
sudo nano /boot/firmware/config.txt
```

Add these lines under `[all]` (disable the Pi's built-in audio and load the DAC
overlay):

```ini
dtparam=audio=off
dtoverlay=rpi-dacpro
```

For a HiFiBerry DAC+ Pro use `dtoverlay=hifiberry-dacplus`; check your board's
documentation for the correct overlay. Reboot and verify the card is detected:

```bash
sudo reboot
# after reconnecting:
aplay -l
```

You should see a card named like `DAC Pro` / `sndrpihifiberry`. If the Pi's
onboard audio is still card 0, `dtparam=audio=off` did not take effect.

If you have more than one sound card, point ALSA's default at the DAC in
`/etc/asound.conf` (replace `0` with the DAC's card number):

```conf
pcm.!default {
    type hw
    card 0
}
ctl.!default {
    type hw
    card 0
}
```

Then unmute and test:

```bash
amixer -D default scontrols
speaker-test -t sine -f 440 -c 2 -l 1
```

### 3. Get the project and install
!!!!!! had to sudo with git clone
```bash
sudo apt-get update
sudo apt-get install -y git
git clone https://github.com/cflanag/pi-radio-podcast.git
cd pi-radio-podcast
bash scripts/install.sh
```

Run the installer as your normal user, **not** with `sudo`. It installs `mpv`,
`alsa-utils`, Python and the virtualenv dependencies, writes the two systemd
units and a polkit rule, enables the services, and waits for the web UI to come
up.

When it finishes, open:

```
http://radio.local:8080/
```

The installer prints the Pi's IP address as a fallback. The curated starter
stations and podcasts are seeded on first start only; use **Settings → Restore
starter stations** if you want them back later.

### 4. Add a home-screen shortcut

- **iPad/iPhone (Safari):** Share → Add to Home Screen.
- **Android (Chrome):** menu → Add to Home screen / Install app.

Over plain HTTP, Android may offer a shortcut rather than a full PWA install.
That is expected; the shortcut still opens full-screen.

## Using it

- **Radio** — search by name, genre or country, or leave the box empty and
  press Search for popular stations. Tap a card to play, tap the star to save.
- **Podcasts** — search for a show, tap it to see the latest episodes, then tap
  an episode to play. Speed is remembered for all podcasts.
- **Favorites** — your saved stations and shows.
- **Player bar** — play/pause, previous/next within the list you started,
  stop, podcast seek bar, volume, and speed. For radio, the artwork area shows
  the current song's cover when one can be found, and falls back to the station
  logo otherwise.
- **Settings** — restore starter stations, reboot or shut down the Pi.

Podcast progress is saved every 10 seconds and whenever you pause, stop or
switch. Starting an episode again resumes where you left off (positions under
5 seconds and the last 10 seconds are ignored). Each episode URL tracks its own
position.

For radio, the player bar looks up the current song's cover art when the
station sends an ICY title. Results are cached on the Pi, so each song is looked
up once. If no cover is found, the station logo (or its initials) stays in
place. WWOZ does not put song data in its stream, so the app reads WWOZ's public
playlist feed instead. WALM stations append their name to the stream title, so
the app cleans that up and reads WALM's own now-playing API for the exact album
cover. Set `PRP_ALBUM_ART=0` to disable iTunes lookups (WALM and WWOZ metadata
still work).

You can also add a stream or RSS feed directly:

- **Add a stream by URL** accepts any `http(s)` MP3/AAC/OGG stream.
- **Add a podcast RSS feed** accepts any `http(s)` RSS/Atom feed.

## Configuration

Defaults live in code; overrides go in `/etc/pi-radio-podcast.env`, which the
web service reads via `EnvironmentFile=`. After editing it:

```bash
sudo systemctl restart pi-radio-web
```

| Variable | Default | Purpose |
| --- | --- | --- |
| `PRP_DATA_DIR` | `~/.local/share/pi-radio-podcast` | Directory for the SQLite database |
| `PRP_DB` | `$PRP_DATA_DIR/radio.db` | Full path to the database |
| `PRP_MPV_SOCKET` | `/run/pi-radio-podcast/mpv.sock` | mpv JSON IPC socket |
| `PRP_ALSA_DEVICE` | `default` | ALSA device passed to `amixer -D` |
| `PRP_ALSA_CONTROL` | auto-detect | Mixer control name, e.g. `Digital` |
| `PRP_SEED_STARTERS` | `1` | Seed the curated lists on first start |
| `PRP_ALLOW_POWER` | `0` (`1` in the unit) | Enable shutdown/reboot endpoints |
| `PRP_ALBUM_ART` | `1` | Look up radio album art on the iTunes Search API (WALM's own artwork is always used) |
| `PRP_RADIO_API` | built-in mirrors | Single radio-browser.info base URL |
| `PRP_USER_AGENT` | project UA | User agent for directory/feed requests |
| `PRP_DEBUG` | `0` | Debug logging and `/api/docs` |

The web unit sets `PRP_ALLOW_POWER=1` and the installer grants the service user
permission to power off/reboot through polkit. Set it to `0` to hide the
buttons. If you run the app by hand, power actions are disabled unless you set
the variable yourself.

## How it works

```
tablet browser ──HTTP──> FastAPI (uvicorn)
                             │
                             ├── SQLite (favorites, progress, speed, feed cache)
                             ├── radio-browser.info / iTunes / RSS feeds
                             │
                             └── JSON IPC over Unix socket ──> mpv ──ALSA──> DAC
```

- `pi-radio-player.service` runs `mpv --idle=yes` with an IPC socket and ALSA
  output as the service user.
- `pi-radio-web.service` runs the FastAPI app, owns the SQLite database, and
  talks to mpv over the socket. It does not run as root.
- The front end is plain HTML/CSS/JavaScript with no bundler. It loads no
  external scripts or styles, so the controls work on the LAN even when the
  internet radio directory is unreachable (favorites still play). Album covers
  are the only optional external images, fetched from Apple's CDN or WALM's
  site when available.

### API sketch

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | Liveness and mpv connection |
| `GET` | `/api/status` | Now playing, position, volume, speed |
| `GET` | `/api/stations/search?q=&limit=` | Station search / popular |
| `GET` | `/api/podcasts/search?q=` | iTunes podcast search |
| `GET` | `/api/podcasts/feed?url=&force=` | Parsed RSS feed |
| `GET/POST` | `/api/favorites/stations` | List / add station |
| `DELETE` | `/api/favorites/stations/{id}` | Remove station |
| `GET/POST` | `/api/favorites/podcasts` | List / add show |
| `DELETE` | `/api/favorites/podcasts/{id}` | Remove show |
| `POST` | `/api/favorites/restore-starters` | Re-add curated stations |
| `POST` | `/api/play`, `/api/pause`, `/api/resume`, `/api/stop` | Transport |
| `POST` | `/api/seek` | Seek podcast (seconds) |
| `POST` | `/api/speed` | Set podcast speed |
| `GET/POST` | `/api/system/audio`, `/api/system/volume` | Volume |
| `POST` | `/api/system/power/{shutdown,reboot}` | Power (guarded) |

Set `PRP_DEBUG=1` to expose interactive docs at `/api/docs`.

## Updating and removing

```bash
cd ~/pi-radio-podcast
bash scripts/update.sh              # git pull, pip install, restart services
bash scripts/uninstall.sh           # stop and remove units, keep the project
bash scripts/uninstall.sh --purge   # also remove venv, mpv home and database
```

## Troubleshooting

**No sound**

```bash
aplay -l                                   # is the DAC a card?
speaker-test -t sine -f 440 -c 2 -l 1      # test ALSA directly
amixer -D default scontrols                # is there a mixer control?
journalctl -u pi-radio-player -e           # mpv errors
```

- No card: recheck `config.txt`, then reboot.
- Card present but silence: run `alsamixer`, unmute and raise the control.
- mpv uses `--audio-device=alsa/default`; make sure `/etc/asound.conf` points
  `default` at the DAC if you have multiple cards.

**The volume slider is disabled** — no ALSA mixer control was found. Check
`amixer -D default scontrols` and set `PRP_ALSA_CONTROL` to the right name.
Some DACs expose only a digital control; that is fine.

**`radio.local` does not resolve** — mDNS depends on Avahi and your network.
Use the Pi's IP address, or add a DNS/hosts entry.

**Station search fails** — radio-browser.info mirrors can be briefly
unavailable. The app tries several; set `PRP_RADIO_API=https://de1.api.radio-browser.info`
to force one, and check the Pi's internet access. Favorites still play without
the directory.

**A podcast will not play** — some shows use expiring or restricted episode
URLs. Try refreshing the feed (`/api/podcasts/feed?url=...&force=true`) or
another show.

**Web page does not load** — `systemctl status pi-radio-web`,
`journalctl -u pi-radio-web -e`, and check that nothing else uses port 8080.
A firewall must allow TCP 8080 from the LAN.

**Power buttons are hidden** — check `PRP_ALLOW_POWER=1` in
`/etc/pi-radio-podcast.env` and that
`/etc/polkit-1/rules.d/50-pi-radio-podcast.rules` exists for your user.

**Installer complains about the architecture** — it expects ARM. On a dev
machine, answer the confirmation prompt or run the app manually.

## Security

This is a LAN appliance, not an internet service:

- There is **no authentication**. Anyone who can reach port 8080 can control
  playback, change favorites and (if enabled) shut the Pi down.
- Keep it on a trusted network. Do not port-forward it to the internet.
- Use a firewall or VLAN if your LAN is shared with untrusted devices.
- The web app runs unprivileged. Shutdown/reboot is the only privileged
  action, delegated to the service user by a narrow polkit rule; you can turn
  it off with `PRP_ALLOW_POWER=0`.
- HTTP only. Put it behind a reverse proxy with TLS if you need remote access.

## Development

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt -r requirements-dev.txt
.venv/bin/pytest -q
.venv/bin/ruff check .
```

Run locally against a checkout (mpv optional; without it the UI reports the
player offline):

```bash
PRP_DATA_DIR=/tmp/prp-data .venv/bin/uvicorn app.main:app --reload --port 8080
```

The tests use a fake mpv JSON IPC server, so they do not need `mpv`, a DAC or a
Raspberry Pi. CI runs lint and tests on Python 3.12.

Layout:

```
app/            FastAPI app, SQLite, mpv IPC, radio/podcast/system clients
data/           curated starter stations and podcasts
static/         vanilla HTML/CSS/JS, manifest and icons
systemd/        service unit templates and env example
scripts/        install / update / uninstall
tests/          pytest suite (fake mpv, respx HTTP mocks)
```

## Credits

- Station data: [radio-browser.info](https://www.radio-browser.info/), a
  volunteer-run community directory.
- Podcast search and radio album art: the
  [iTunes Search API](https://performance-partners.apple.com/search-api); feeds
  are parsed locally with [feedparser](https://feedparser.readthedocs.io/).
- WALM now-playing and artwork: [walmradio.com](https://walmradio.com/).
- Playback: [mpv](https://mpv.io/), driven over its JSON IPC interface.
- Web: [FastAPI](https://fastapi.tiangolo.com/) and
  [uvicorn](https://www.uvicorn.org/).

## License

MIT — see [LICENSE](LICENSE).
