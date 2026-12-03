"""Output formats, conversion options, and how they map to ffmpeg."""
from __future__ import annotations

import re

COMMON_RATES = [48000, 44100, 32000, 24000, 22050, 16000]

# quality: "0" for MP3 means VBR V0; other values are kbps.
FORMATS: dict[str, dict] = {
    "mp3": {
        "label": "MP3", "ext": "mp3",
        "hint": "Plays everywhere. The safe choice.",
        "qualities": [
            ("0", "VBR best (V0, ~245 kbps)"), ("320", "320 kbps CBR"), ("256", "256 kbps CBR"),
            ("192", "192 kbps CBR"), ("128", "128 kbps CBR"), ("96", "96 kbps CBR (voice)"),
        ],
        "default": "0", "sample_rates": COMMON_RATES, "bit_depths": [],
    },
    "m4a": {
        "label": "M4A (AAC)", "ext": "m4a",
        "hint": "Smaller than MP3 at the same quality; Apple-friendly.",
        "qualities": [("256", "256 kbps"), ("192", "192 kbps"), ("128", "128 kbps"), ("96", "96 kbps")],
        "default": "192", "sample_rates": COMMON_RATES, "bit_depths": [],
    },
    "opus": {
        "label": "Opus", "ext": "opus",
        "hint": "Best quality per byte. Less universal.",
        "qualities": [("160", "160 kbps"), ("128", "128 kbps"), ("96", "96 kbps"), ("64", "64 kbps (voice)")],
        "default": "128", "sample_rates": [48000, 24000, 16000], "bit_depths": [],
    },
    "flac": {
        "label": "FLAC (lossless)", "ext": "flac",
        "hint": "Lossless, for editing. Large.",
        "qualities": [], "default": "",
        "sample_rates": [96000, 48000, 44100, 32000, 22050, 16000], "bit_depths": ["16", "24"],
    },
    "wav": {
        "label": "WAV (uncompressed)", "ext": "wav",
        "hint": "For DAWs and editors. Very large.",
        "qualities": [], "default": "",
        "sample_rates": [96000, 48000, 44100, 32000, 22050, 16000], "bit_depths": ["16", "24", "32f"],
    },
    "original": {
        "label": "Original (no re-encode)", "ext": None,
        "hint": "Exactly what the site served, usually M4A or Opus. Only trimming applies.",
        "qualities": [], "default": "", "sample_rates": [], "bit_depths": [],
    },
}

BIT_DEPTH_LABEL = {"16": "16-bit", "24": "24-bit", "32f": "32-bit float"}
CHANNELS = {"": "Keep original", "2": "Stereo", "1": "Mono"}

AUDIO_EXTS = {".mp3", ".m4a", ".opus", ".ogg", ".flac", ".wav", ".aac", ".webm", ".mka", ".mp4", ".m4b",
              ".mov", ".mkv", ".flv", ".3gp", ".oga", ".weba"}

DEFAULT_OPTIONS = {
    "format": "mp3", "quality": "0", "sample_rate": "", "channels": "", "bit_depth": "",
    "normalize": False, "trim_start": None, "trim_end": None,
}

_TIME_RE = re.compile(r"^(?:(\d+):)?(?:(\d+):)?(\d+(?:\.\d+)?)$")


def parse_time(value) -> float | None:
    """'90', '1:30', '0:01:30.5' -> seconds. Empty -> None."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value) if value >= 0 else None
    m = _TIME_RE.match(str(value).strip())
    if not m:
        raise ValueError(f"Can't read the time '{value}'. Use seconds or mm:ss.")
    a, b, c = m.groups()
    parts = [p for p in (a, b) if p is not None]
    seconds = float(c)
    if len(parts) == 2:
        seconds += int(parts[0]) * 3600 + int(parts[1]) * 60
    elif len(parts) == 1:
        seconds += int(parts[0]) * 60
    return seconds


def normalize(raw: dict | None, fallback: dict | None = None) -> dict:
    """Validate and fill in a conversion-options dict. Unknown values fall back to defaults."""
    base = {**DEFAULT_OPTIONS, **(fallback or {})}
    raw = {**base, **{k: v for k, v in (raw or {}).items() if v is not None or k.startswith("trim")}}
    fmt = raw.get("format") if raw.get("format") in FORMATS else "mp3"
    spec = FORMATS[fmt]
    quality = str(raw.get("quality") or "")
    allowed_q = [q for q, _ in spec["qualities"]]
    quality = quality if quality in allowed_q else spec["default"]
    try:
        rate = int(raw.get("sample_rate") or 0)
    except (TypeError, ValueError):
        rate = 0
    rate = str(rate) if rate in spec["sample_rates"] else ""
    channels = str(raw.get("channels") or "")
    channels = channels if channels in CHANNELS and fmt != "original" else ""
    depth = str(raw.get("bit_depth") or "")
    depth = depth if depth in spec["bit_depths"] else (spec["bit_depths"][0] if spec["bit_depths"] else "")
    normalize_ = bool(raw.get("normalize")) and fmt != "original"
    start = parse_time(raw.get("trim_start"))
    end = parse_time(raw.get("trim_end"))
    if start is not None and end is not None and end <= start:
        raise ValueError("The trim end must be after the start.")
    if start == 0:
        start = None
    return {
        "format": fmt, "quality": quality, "sample_rate": rate, "channels": channels,
        "bit_depth": depth, "normalize": normalize_, "trim_start": start, "trim_end": end,
    }


def _fmt_time(t: float) -> str:
    t = int(round(t))
    h, m, s = t // 3600, (t % 3600) // 60, t % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _rate_label(rate: str) -> str:
    r = int(rate)
    return f"{r / 1000:g} kHz"


def describe(o: dict) -> str:
    """Human label, e.g. 'MP3 · VBR V0 · 44.1 kHz · mono · normalized · 0:10–1:20'."""
    spec = FORMATS.get(o.get("format"), FORMATS["mp3"])
    parts = [spec["label"].split(" (")[0] if o.get("format") in ("flac", "wav", "original") else spec["label"]]
    if o.get("format") == "original":
        parts = ["Original"]
    for q, label in spec["qualities"]:
        if q == o.get("quality"):
            parts.append("VBR V0" if q == "0" and o.get("format") == "mp3" else f"{q} kbps")
    if o.get("bit_depth"):
        parts.append(BIT_DEPTH_LABEL.get(o["bit_depth"], o["bit_depth"]))
    if o.get("sample_rate"):
        parts.append(_rate_label(o["sample_rate"]))
    if o.get("channels") == "1":
        parts.append("mono")
    elif o.get("channels") == "2":
        parts.append("stereo")
    if o.get("normalize"):
        parts.append("normalized")
    if o.get("trim_start") is not None or o.get("trim_end") is not None:
        a = _fmt_time(o.get("trim_start") or 0)
        b = _fmt_time(o["trim_end"]) if o.get("trim_end") is not None else "end"
        parts.append(f"{a}–{b}")
    return " · ".join(parts)


def file_tag(o: dict) -> str:
    """Short tag for filenames, e.g. 'MP3 V0' or 'FLAC 24-bit 48kHz mono'."""
    return describe(o).replace(" · ", " ").replace(" kbps", "k").replace(" kHz", "kHz").replace("–", "-").replace(":", ".")


ORIGINAL_EXT = {"opus": "opus", "aac": "m4a", "mp3": "mp3", "vorbis": "ogg", "flac": "flac",
                "alac": "m4a", "pcm_s16le": "wav", "pcm_s24le": "wav"}


def ffmpeg_args(o: dict, source_codec: str | None) -> tuple[list[str], str]:
    """Output-side ffmpeg arguments and file extension for these options."""
    fmt = o["format"]
    if fmt == "original":
        ext = ORIGINAL_EXT.get(source_codec or "", "mka")
        args = ["-c:a", "copy"]
        if ext == "m4a":
            args += ["-movflags", "+faststart"]
        return args, ext

    args: list[str] = []
    filters = []
    if o.get("normalize"):
        filters.append("loudnorm=I=-16:TP=-1.5:LRA=11")
    if filters:
        args += ["-af", ",".join(filters)]
    if o.get("sample_rate"):
        args += ["-ar", o["sample_rate"]]
    if o.get("channels"):
        args += ["-ac", o["channels"]]
    q = o.get("quality")
    if fmt == "mp3":
        args += ["-c:a", "libmp3lame"] + (["-q:a", "0"] if q == "0" else ["-b:a", f"{q}k"])
    elif fmt == "m4a":
        args += ["-c:a", "aac", "-b:a", f"{q}k", "-movflags", "+faststart"]
    elif fmt == "opus":
        args += ["-c:a", "libopus", "-b:a", f"{q}k"]
    elif fmt == "flac":
        args += ["-c:a", "flac"] + (["-sample_fmt", "s32", "-bits_per_raw_sample", "24"]
                                    if o.get("bit_depth") == "24" else ["-sample_fmt", "s16"])
    elif fmt == "wav":
        codec = {"16": "pcm_s16le", "24": "pcm_s24le", "32f": "pcm_f32le"}.get(o.get("bit_depth"), "pcm_s16le")
        args += ["-c:a", codec]
    return args, FORMATS[fmt]["ext"]


def public() -> dict:
    return {
        "formats": [
            {
                "id": k, "label": v["label"], "hint": v["hint"], "default": v["default"],
                "qualities": [{"id": q, "label": l} for q, l in v["qualities"]],
                "sample_rates": [{"id": str(r), "label": _rate_label(str(r))} for r in v["sample_rates"]],
                "bit_depths": [{"id": b, "label": BIT_DEPTH_LABEL[b]} for b in v["bit_depths"]],
            }
            for k, v in FORMATS.items()
        ],
        "channels": [{"id": k, "label": v} for k, v in CHANNELS.items()],
        "defaults": DEFAULT_OPTIONS,
    }
