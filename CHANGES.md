# Changes

All notable changes to Tincture. Format loosely follows [Keep a Changelog](https://keepachangelog.com/);
versions follow [SemVer](https://semver.org/).

## [2.0.0] — 2026-12-03

### Added
- **Profiles.** A “Who's using Tincture?” picker on first visit, with create, switch and rename. Each
  profile remembers its last-used extraction settings.
- **Automatic profiles behind a sign-in proxy:** a username in `X-Auth-User` (configurable with
  `TINCTURE_USER_HEADER`) selects or creates that profile.
- **🔧 Wrench:** make a new file from any video with a different format, bitrate, sample rate, channels,
  bit depth (FLAC/WAV), loudness normalization (EBU R128) or trim. Works from the saved source audio,
  so nothing is downloaded again.
- **↻ Reprocess:** fetch a post again and rebuild all its files with their original settings.
- **History panel** on the main page, visible to everyone. It groups each person with the videos they
  converted and the files they made, with a per-person filter, search, play and download.
- Per-file actions: play, download, remake, delete. Conversion progress per file.
- The extraction options dialog is also available when submitting links (🔧 Options).
- `curl-cffi` is installed so yt-dlp can imitate a browser (needed for TikTok and others).

### Changed
- **Data model:** a video now keeps its downloaded source and can have many output files. Conversions
  run through ffmpeg directly, with progress reporting and cancellation.
- Expiry is counted from the last file made from a video. Expired videos can be brought back by making
  a file or retrying one; the post is fetched again automatically.
- “Your videos” lists the videos you added and the ones you've made files from. Clearing only touches
  your own videos, and only the person who added a video can remove it. Files can be deleted by their
  maker or by the video's owner.
- API: `/api/items` (GET) is replaced by `/api/library`, and audio is served per file at
  `/api/outputs/{id}/audio`. `POST /api/items` takes an `options` object; the v1 `format`/`quality`
  fields still work.
- The LXC installer waits up to 60 s for the service before reporting failure, and uses a C.UTF-8 locale.

### Migration
- 1.x databases are upgraded automatically on first start, with a backup kept as `tincture.db.bak-v1-*`.
  Existing videos and files are kept and given to a profile called “Household”.

## [1.0.0] — 2026-12-03

First release.

### Added
- Web UI to extract audio from social media posts via yt-dlp and ffmpeg.
- Input as a single link, many links, free text with links, an uploaded `.txt`/`.json` file, or a pasted
  JSON blob (any shape; URLs are found recursively). Drag and drop supported.
- Output formats MP3 (VBR V0 default; 320/256/192/128/96 kbps), M4A/AAC, Opus, FLAC, WAV, or the original
  stream without re-encoding. Title/artist metadata embedded.
- History list that doubles as a playlist: in-browser player, *Play all*, prev/next, media-key support,
  filters (Ready / Working / Failed / Expired) and search.
- Automatic expiry: 24 hours by default, configurable in the UI (1 h to forever). Expired entries stay
  in history for `TINCTURE_HISTORY_DAYS` with one-click re-fetch. Items can be pinned to keep forever.
- Download one file, or everything visible as a `.zip`.
- Multi-clip posts (carousels, threads) produce one entry per clip.
- Optional password login (`TINCTURE_PASSWORD`), signed session cookie, `Secure` behind HTTPS proxies.
- cookies.txt upload for private or login-walled posts.
- Background worker pool with progress reporting, cancellation, and resume after restart.
- Proxmox: `create-lxc.sh` (creates a Debian 12 CT) and idempotent `install.sh` with hardened systemd
  service and a daily yt-dlp update timer.
- Docker image (amd64/arm64, published to GHCR weekly and on every push), `docker-compose.yml`, and
  yt-dlp self-update on container start.
- Reverse-proxy examples for Nginx, Caddy, Traefik and Nginx Proxy Manager.
- Light and dark themes, mobile layout.
