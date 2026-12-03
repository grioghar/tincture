# Changes

All notable changes to Tincture. Format loosely follows [Keep a Changelog](https://keepachangelog.com/);
versions follow [SemVer](https://semver.org/).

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
