# TODO

Ideas and known gaps, roughly in priority order. PRs welcome.

## Next
- [ ] Export the current playlist as `.m3u` (and an RSS/podcast feed of ready items).
- [ ] Per-item retention override when submitting (e.g. "keep this batch for 7 days").
- [ ] Profile avatars (upload an image or pick an emoji) and colour picker in the profile menu.
- [ ] Delete a profile (and reassign or remove its videos).
- [ ] "Download this person's files" zip from the History panel.
- [ ] Two-pass loudness normalization (more accurate than the current single pass).
- [ ] iOS/Android share-sheet integration: a documented Shortcut, plus a PWA manifest with `share_target`.
- [ ] Show the yt-dlp version in Settings, with an "Update now" button.

## Later
- [ ] Embed cover art (thumbnail) into MP3/M4A/FLAC tags.
- [ ] Optional speech-to-text transcript (Whisper) alongside the audio.
- [ ] Group history by batch, with a "download this batch" action.
- [ ] Disk-usage indicator and a size cap in addition to the time limit.
- [ ] Webhook / ntfy notification when a large batch finishes.
- [ ] Simple API tokens for scripts, in addition to the browser login.

## Done in 2.0
- [x] Trim (start/end) per file.
- [x] Loudness normalization (EBU R128).
- [x] Sample rate, channels and bit-depth options.
- [x] Profiles and a shared history.

## Housekeeping
- [ ] Automated tests (URL parsing, expiry, API) in CI.
- [ ] Optional SSRF guard: block private-network URLs unless explicitly allowed.
- [ ] Translate UI strings.
