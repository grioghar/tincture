"""Output formats offered in the UI and how they map to yt-dlp/ffmpeg."""
from __future__ import annotations

# quality values are passed to yt-dlp's FFmpegExtractAudio `preferredquality`:
# numbers < 10 are VBR levels (0 = best), larger numbers are kbps.
FORMATS: dict[str, dict] = {
    "mp3": {
        "label": "MP3",
        "hint": "Plays everywhere. The safe choice.",
        "codec": "mp3",
        "qualities": [
            ("0", "VBR best (V0, ~245 kbps)"),
            ("320", "320 kbps CBR"),
            ("256", "256 kbps CBR"),
            ("192", "192 kbps CBR"),
            ("128", "128 kbps CBR"),
            ("96", "96 kbps CBR (voice)"),
        ],
        "default": "0",
    },
    "m4a": {
        "label": "M4A (AAC)",
        "hint": "Smaller than MP3 at the same quality; Apple-friendly.",
        "codec": "m4a",
        "qualities": [("256", "256 kbps"), ("192", "192 kbps"), ("128", "128 kbps"), ("96", "96 kbps")],
        "default": "192",
    },
    "opus": {
        "label": "Opus",
        "hint": "Best quality per byte. Less universal.",
        "codec": "opus",
        "qualities": [("160", "160 kbps"), ("128", "128 kbps"), ("96", "96 kbps"), ("64", "64 kbps (voice)")],
        "default": "128",
    },
    "flac": {
        "label": "FLAC (lossless)",
        "hint": "Lossless container for editing. Large.",
        "codec": "flac",
        "qualities": [],
        "default": "",
    },
    "wav": {
        "label": "WAV (uncompressed)",
        "hint": "For DAWs and editors. Very large.",
        "codec": "wav",
        "qualities": [],
        "default": "",
    },
    "original": {
        "label": "Original (no re-encode)",
        "hint": "Exactly what the site served, usually M4A or Opus.",
        "codec": "best",
        "qualities": [],
        "default": "",
    },
}

AUDIO_EXTS = {".mp3", ".m4a", ".opus", ".ogg", ".flac", ".wav", ".aac", ".webm", ".mka", ".mp4", ".m4b"}


def normalize(fmt: str | None, quality: str | None) -> tuple[str, str]:
    fmt = fmt if fmt in FORMATS else "mp3"
    allowed = [q for q, _ in FORMATS[fmt]["qualities"]]
    if not allowed:
        return fmt, ""
    return fmt, (quality if quality in allowed else FORMATS[fmt]["default"])


def describe(fmt: str, quality: str) -> str:
    spec = FORMATS.get(fmt)
    if not spec:
        return fmt
    for q, label in spec["qualities"]:
        if q == quality:
            return f"{spec['label']} · {label.split(' (')[0]}"
    return spec["label"]


def public() -> list[dict]:
    return [
        {
            "id": k,
            "label": v["label"],
            "hint": v["hint"],
            "default": v["default"],
            "qualities": [{"id": q, "label": l} for q, l in v["qualities"]],
        }
        for k, v in FORMATS.items()
    ]
