<p align="center">
  <img src="app/static/favicon.svg" width="72" height="72" alt="">
</p>

<h1 align="center">Tincture</h1>

<p align="center"><b>Extract the audio from a social media post.</b> That's it.</p>

<p align="center">
  Self-hosted · runs in a Proxmox LXC or Docker · paste a link, a list, or a JSON blob · get an MP3 (or M4A, Opus, FLAC, WAV)
</p>

![Your videos: each post with the files made from it](docs/screenshots/library.jpg)

Tincture is a small web app for your home lab. Drop in one link, a pile of links, a `.txt` file or a
JSON blob, and it pulls the audio track out of each post (Instagram, TikTok, X/Twitter, YouTube,
Facebook, Reddit, Threads, SoundCloud, Vimeo, Twitch clips, and the
[~1,800 other sites yt-dlp supports](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md)).
Each person has a profile. Every video keeps its source audio, so you can make as many versions as you
like (an MP3 for the phone, a 24-bit WAV for the editor, a trimmed mono clip) without downloading it
again. A shared **History** panel shows who converted what, with every file ready to play or download.
Files are deleted automatically after **24 hours** by default, and you can change that.

## Features

- **One job:** paste a link and get the audio. No tracking, no ads.
- **Profiles:** pick or create one (“Who's using Tincture?”), with no passwords to manage. Behind a sign-in
  proxy (Plex auth, Authelia, Authentik…) the profile is chosen automatically from the signed-in username.
- **🔧 Wrench, for a new file with different settings:** format, bitrate, **sample rate**, **channels**
  (mono/stereo), **bit depth** (FLAC/WAV), **loudness normalization** (EBU R128) and **trim** (start/end).
  It works from the saved source, so it's quick and doesn't download anything again.
- **↻ Reprocess:** fetch the post again from its URL and rebuild all of its files with the same settings.
- **History panel:** on the main page, visible to everyone. It groups people with the videos they converted
  and the files they made, filtered by person and searchable.
- **Bulk input:** a single URL, many URLs (one per line, or mixed into any text), an uploaded `.txt`/`.json`
  file, or a pasted JSON blob. Drag and drop a file anywhere on the page.
- **Formats and bitrates:**

  | Format | Qualities | Good for |
  |---|---|---|
  | **MP3** *(default)* | **VBR V0 (default)**, 320, 256, 192, 128, 96 kbps | Plays on everything |
  | M4A (AAC) | 256, 192, 128, 96 kbps | Apple devices, smaller files |
  | Opus | 160, 128, 96, 64 kbps | Best quality per byte |
  | FLAC | lossless | Editing; avoids another lossy pass |
  | WAV | uncompressed | DAWs and video editors |
  | Original | no re-encode | Exactly what the site served |

- **Playlist:** play in the browser, *Play all* queues your videos, prev/next and media keys work, and
  each entry shows title, uploader, platform, duration, size and time to expiry.
- **Auto-expiry:** files are kept for a set time after the last file was made from a video (default 24 h,
  anywhere from 1 hour to forever). Expired videos stay in history for 30 days; making a file from one
  fetches it again. Pin a video 📌 to keep it forever.
- **Download all as .zip**, filtered by the current tab or search.
- **Carousels and threads:** posts with several clips produce one entry per clip.
- **Optional password**, a cookies.txt upload for login-walled posts, light and dark themes, and a mobile layout.

<table>
  <tr>
    <td><img src="docs/screenshots/history.jpg" alt="History panel: everyone's videos and files, grouped by person"></td>
    <td width="26%" rowspan="2"><img src="docs/screenshots/mobile.jpg" alt="Phone layout"></td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/wrench.jpg" alt="The wrench: sample rate, channels, bit depth, normalization, trim"></td>
  </tr>
  <tr>
    <td colspan="2"><img src="docs/screenshots/profiles.jpg" alt="Profile picker"></td>
  </tr>
</table>

---

## Install

You can run it either of two ways. Both serve plain HTTP on port **8080**. Put your reverse proxy in
front of it for `https://tincture.grio.co` ([see below](#subdomain--reverse-proxy)).

### Option A — Proxmox LXC (Debian 12)

On the Proxmox host (e.g. `pve1`) as root:

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/grioghar/tincture/main/deploy/proxmox/create-lxc.sh)"
```

This creates an unprivileged Debian 12 container (2 cores, 1 GB RAM, 8 GB disk, DHCP on `vmbr0`) and
installs Tincture in it as a systemd service. Override any of the defaults:

```bash
CTID=150 STORAGE=local-zfs BRIDGE=vmbr0 IP=192.168.1.50/24 GW=192.168.1.1 DISK_GB=16 \
  NAMESERVER="192.168.1.53" SEARCHDOMAIN=home.example.com TAGS="media;tincture" \
  bash -c "$(curl -fsSL https://raw.githubusercontent.com/grioghar/tincture/main/deploy/proxmox/create-lxc.sh)"
```

Already have a Debian 12 container? Run the installer inside it instead:

```bash
curl -fsSL https://raw.githubusercontent.com/grioghar/tincture/main/deploy/lxc/install.sh | bash
```

| | |
|---|---|
| App | `/opt/tincture` |
| Config | `/etc/tincture/tincture.env` (then `systemctl restart tincture`) |
| Data | `/var/lib/tincture` |
| Logs | `journalctl -u tincture -f` |
| Upgrade | run `install.sh` again (keeps data and config) |
| yt-dlp | updated daily by `tincture-update.timer` |

### Option B — Docker

```bash
git clone https://github.com/grioghar/tincture.git && cd tincture
cp .env.example .env          # optional: set a password, retention, etc.
docker compose up -d --build
```

Or without cloning, using the prebuilt image (amd64 and arm64):

```bash
docker run -d --name tincture --restart unless-stopped \
  -p 8080:8080 -v tincture-data:/data \
  -e TINCTURE_PASSWORD=change-me \
  ghcr.io/grioghar/tincture:latest
```

The container updates yt-dlp each time it starts, and the image is rebuilt weekly. If downloads
start failing, `docker restart tincture` is usually the fix.

### Local development

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
TINCTURE_DATA_DIR=./data .venv/bin/uvicorn app.main:app --reload --port 8080
```

Needs `ffmpeg` on your `PATH`. Installing [Deno](https://deno.com) helps with YouTube.

---

## Subdomain & reverse proxy

1. **DNS:** point `tincture.grio.co` at your reverse proxy. For LAN-only use, add a local DNS record in
   Pi-hole, AdGuard Home, your router or Unbound. To reach it from outside, use a public A/CNAME
   record and forward 443 to the proxy, or use a tunnel.
2. **Proxy:** forward `tincture.grio.co` to `http://<container-ip>:8080`. Ready-made configs:
   - Nginx: [`deploy/proxy/nginx.conf`](deploy/proxy/nginx.conf)
   - Caddy: [`deploy/proxy/Caddyfile`](deploy/proxy/Caddyfile)
   - Traefik (Docker labels): [`deploy/proxy/traefik-compose.yml`](deploy/proxy/traefik-compose.yml)
   - **Nginx Proxy Manager:** *Add Proxy Host* → domain `tincture.grio.co`, scheme `http`, forward
     host = container IP, port `8080`, enable *Block Common Exploits*. On the SSL tab request a
     certificate and enable *Force SSL*.
3. **If it's reachable from the internet, protect it:** put a sign-in in front (as below), or set
   `TINCTURE_PASSWORD`. Tincture fetches any URL you give it, so don't leave it open to the world.

Tincture honours `X-Forwarded-Proto`, so its cookies are marked `Secure` behind HTTPS.

### Automatic profiles behind a sign-in proxy

When a request arrives with an `X-Auth-User` header (configurable with `TINCTURE_USER_HEADER`),
Tincture uses or creates the profile with that name and skips the picker. With nginx/NPM `auth_request`,
copy the header from the auth response into the request. Use `more_set_input_headers` (OpenResty and NPM
include it), because a server-level `proxy_set_header` is ignored once a `location` sets its own:

```nginx
auth_request /__auth;
auth_request_set $auth_user $upstream_http_x_auth_user;
more_set_input_headers "X-Auth-User: $auth_user";   # also strips any value a client sends
```

Profiles are for convenience, not security: anyone who can reach Tincture can choose any profile.
Access control belongs in the proxy or `TINCTURE_PASSWORD`.

---

## Configuration

Set these in `.env` (Docker) or `/etc/tincture/tincture.env` (LXC). All are optional.
[`.env.example`](.env.example) lists them all.

| Variable | Default | Meaning |
|---|---|---|
| `TINCTURE_PASSWORD` | *(empty)* | Turn on the login screen |
| `TINCTURE_RETENTION_HOURS` | `24` | Initial retention for audio files (`0` = forever). Changing it in **Settings** takes precedence. |
| `TINCTURE_HISTORY_DAYS` | `30` | How long expired/failed entries stay listed |
| `TINCTURE_CONCURRENCY` | `2` | Links processed at once |
| `TINCTURE_MAX_BATCH` | `500` | Most links per submission |
| `TINCTURE_DEFAULT_FORMAT` | `mp3` | Starting format for new profiles: `mp3`, `m4a`, `opus`, `flac`, `wav`, `original` |
| `TINCTURE_DEFAULT_QUALITY` | `0` | See the format table above. After that, each profile remembers its own last-used settings. |
| `TINCTURE_PORT` / `TINCTURE_HOST` | `8080` / `0.0.0.0` | Listen address |
| `TINCTURE_DATA_DIR` | `/data` (Docker), `/var/lib/tincture` (LXC) | Database, audio and cookies |
| `TINCTURE_YTDLP_AUTO_UPDATE` | `true` | Docker only: update yt-dlp on start |
| `TINCTURE_TRUSTED_PROXIES` | `*` | IPs allowed to set `X-Forwarded-*` |
| `TINCTURE_USER_HEADER` | `X-Auth-User` | Header naming the signed-in user (set by your proxy); empty to ignore |

### Input formats

All of these work, whether pasted into the box or uploaded as a file:

```text
https://www.instagram.com/reel/ABC123/
https://www.tiktok.com/@someone/video/123  https://x.com/someone/status/456
Check this out: https://youtu.be/xyz — and this https://soundcloud.com/a/b
```

```json
["https://…", "https://…"]
[{"url": "https://…", "note": "anything"}, {"link": "https://…"}]
{"links": ["https://…"], "more": {"nested": "https://…"}}
```

URLs are found anywhere in the text or JSON, with duplicates removed and order kept.

### Private or login-walled posts

Instagram, X and Facebook often need a signed-in session. In **Settings → Cookies**, upload a
Netscape-format `cookies.txt` exported from a browser that's signed in to the site (for example with the
*Get cookies.txt LOCALLY* extension). Use a throwaway account where possible. The file is stored with
`0600` permissions in the data directory.

---

## API

The UI uses a small JSON API, and you can call it too (for example from iOS Shortcuts). With a password set,
`POST /api/login` first and keep the cookie. Actions that create things need a profile: select one with
`POST /api/users/{id}/select` (which sets a cookie) or send the `X-Auth-User` header.

| Method & path | Body / query | |
|---|---|---|
| `GET /api/library` | | Everything: users, videos, and each video's files |
| `POST /api/users` | `{"name": "Sam"}` | Create a profile and select it |
| `POST /api/users/{id}/select` | | Select a profile |
| `POST /api/items` | `{"text": "...", "urls": [...], "options": {...}}` | Queue links |
| `POST /api/items/upload` | multipart `file`, `options` (JSON) | Queue links from a file |
| `POST /api/items/{id}/outputs` | `{"options": {...}}` | 🔧 Make a new file from a video |
| `POST /api/items/{id}/reprocess` | | ↻ Fetch the post again and rebuild its files |
| `POST /api/items/{id}/pin` | `{"pinned": true}` | Keep forever |
| `DELETE /api/items/{id}` | | Remove a video you added (and its files) |
| `GET /api/outputs/{id}/audio` | `?download=1` | Stream (supports Range) or download a file |
| `POST /api/outputs/{id}/retry` · `DELETE /api/outputs/{id}` | | Remake or delete one file |
| `GET /api/zip` | `?ids=<file ids>` | Zip of ready files |
| `PUT /api/settings` | `{"retention_hours": 24}` | Change retention |
| `GET /healthz` | | Health check |

`options` (every field is optional):

```json
{"format": "mp3", "quality": "0", "sample_rate": "44100", "channels": "1",
 "bit_depth": "", "normalize": true, "trim_start": "0:15", "trim_end": "1:30"}
```

```bash
curl -X POST https://tincture.grio.co/api/items -H 'X-Auth-User: Sam' \
  -H 'content-type: application/json' -d '{"text":"https://www.tiktok.com/@x/video/123"}'
```

---

## Troubleshooting

- **"This post needs a signed-in account"** — add a cookies.txt (see above).
- **Something that worked yesterday fails today** — the site changed. Update yt-dlp: on the LXC run
  `systemctl start tincture-update`; on Docker run `docker restart tincture`.
- **No thumbnails** — some platforms block hot-linking. Only the preview is affected; the audio is fine.
- **Disk filling up** — lower the retention or unpin old videos. Each video lives in `<data>/files/<id>/`,
  with its source audio in `source/` and one folder per file made from it.
- **Upgrading from 1.x** — the database is migrated automatically on first start (a copy is kept as
  `tincture.db.bak-v1-*`). Existing videos and files are moved into a profile called *Household*; rename it
  from the profile menu.

## Legal

Tincture is a tool. Only download content you have the right to download, and respect each
platform's terms of service and the creators' copyright.

## License

[MIT](LICENSE) · see [CREDITS](CREDITS.md), [CHANGES](CHANGES.md) and [TODO](TODO.md).
