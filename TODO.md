# TODO

Ideas and known gaps, roughly in priority order. PRs welcome.

## Next
- [ ] Export the current playlist as `.m3u` (and an RSS/podcast feed of ready items).
- [ ] Per-item retention override when submitting (e.g. "keep this batch for 7 days").
- [ ] Trim/clip: optional start/end time per link.
- [ ] Audio loudness normalization option (EBU R128 via ffmpeg `loudnorm`).
- [ ] iOS/Android share-sheet integration: a documented Shortcut, plus a PWA manifest with `share_target`.
- [ ] Show the yt-dlp version in Settings, with an "Update now" button.

## Later
- [ ] Embed cover art (thumbnail) into MP3/M4A/FLAC tags.
- [ ] Optional speech-to-text transcript (Whisper) alongside the audio.
- [ ] Group history by batch, with a "download this batch" action.
- [ ] Disk-usage indicator and a size cap in addition to the time limit.
- [ ] Webhook / ntfy notification when a large batch finishes.
- [ ] Simple API tokens for scripts, in addition to the browser login.

## Housekeeping
- [ ] Automated tests (URL parsing, expiry, API) in CI.
- [ ] Optional SSRF guard: block private-network URLs unless explicitly allowed.
- [ ] Translate UI strings.
