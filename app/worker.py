"""Background extraction: a small pool of threads running yt-dlp + ffmpeg."""
from __future__ import annotations

import asyncio
import logging
import re
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yt_dlp
from yt_dlp.utils import DownloadCancelled, DownloadError

from . import config, db
from .formats import AUDIO_EXTS, FORMATS

log = logging.getLogger("tincture.worker")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


class _Cancelled(DownloadCancelled):
    pass


class Worker:
    def __init__(self, concurrency: int) -> None:
        self.concurrency = concurrency
        self.executor = ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="extract")
        self.queue: asyncio.Queue[str] = asyncio.Queue()
        self.cancelled: set[str] = set()
        self._tasks: list[asyncio.Task] = []

    async def start(self) -> None:
        # Anything interrupted by a restart goes back in the queue.
        for item in db.by_status("processing"):
            db.update(item["id"], status="queued", stage=None, progress=0)
        for item in db.by_status("queued"):
            self.queue.put_nowait(item["id"])
        self._tasks = [asyncio.create_task(self._loop()) for _ in range(self.concurrency)]

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        self.executor.shutdown(wait=False, cancel_futures=True)

    def enqueue(self, item_id: str) -> None:
        self.cancelled.discard(item_id)
        self.queue.put_nowait(item_id)

    def cancel(self, item_id: str) -> None:
        self.cancelled.add(item_id)

    async def _loop(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            item_id = await self.queue.get()
            try:
                await loop.run_in_executor(self.executor, self.process, item_id)
            except Exception:  # never let one job kill the loop
                log.exception("unexpected failure processing %s", item_id)
            finally:
                self.queue.task_done()

    # ------------------------------------------------------------------ job
    def process(self, item_id: str) -> None:
        item = db.get(item_id)
        if not item or item["status"] != "queued" or item_id in self.cancelled:
            return
        outdir = config.FILES_DIR / item_id
        shutil.rmtree(outdir, ignore_errors=True)
        outdir.mkdir(parents=True)
        db.update(item_id, status="processing", stage="Fetching", progress=0, error=None)

        try:
            info = self._download(item, outdir)
            self._finish(item, outdir, info)
        except _Cancelled:
            shutil.rmtree(outdir, ignore_errors=True)
        except Exception as exc:  # DownloadError and anything else
            shutil.rmtree(outdir, ignore_errors=True)
            if db.get(item_id):
                db.update(item_id, status="error", stage=None, error=_friendly_error(exc), finished_at=time.time())
        finally:
            self.cancelled.discard(item_id)

    def _download(self, item: dict, outdir: Path) -> dict:
        item_id = item["id"]
        spec = FORMATS.get(item["format"], FORMATS["mp3"])
        last_write = [0.0]

        def check_cancel() -> None:
            if item_id in self.cancelled:
                raise _Cancelled("cancelled")

        def on_progress(d: dict) -> None:
            check_cancel()
            if d.get("status") == "downloading":
                now = time.monotonic()
                if now - last_write[0] < 0.75:
                    return
                last_write[0] = now
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                done = d.get("downloaded_bytes") or 0
                frac = (done / total) if total else 0
                db.update(item_id, stage="Downloading", progress=round(min(frac, 1) * 0.85, 3))
            elif d.get("status") == "finished":
                db.update(item_id, stage="Converting", progress=0.9)

        def on_postprocess(d: dict) -> None:
            check_cancel()
            if d.get("status") == "started":
                db.update(item_id, stage="Converting", progress=0.92)

        postprocessors = [{
            "key": "FFmpegExtractAudio",
            "preferredcodec": spec["codec"],
            **({"preferredquality": item["quality"]} if item["quality"] else {}),
        }, {"key": "FFmpegMetadata", "add_metadata": True}]

        opts = {
            "format": "bestaudio/best",
            "outtmpl": str(outdir / "%(title).120B [%(id)s].%(ext)s"),
            "windowsfilenames": True,
            "noplaylist": True,
            "playlistend": 25,  # carousels/threads with several clips, but not whole channels
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "socket_timeout": 30,
            "retries": 3,
            "postprocessors": postprocessors,
            "progress_hooks": [on_progress],
            "postprocessor_hooks": [on_postprocess],
            "logger": _QuietLogger(),
        }
        if config.COOKIES_PATH.exists():
            opts["cookiefile"] = str(config.COOKIES_PATH)

        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(item["url"], download=True)
            return ydl.sanitize_info(info) if info else {}

    def _finish(self, item: dict, outdir: Path, info: dict) -> None:
        item_id = item["id"]
        files = sorted(
            (p for p in outdir.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_EXTS),
            key=lambda p: p.name,
        )
        if not files:
            raise DownloadError("No audio found in that post.")

        entries = [e for e in (info.get("entries") or []) if e] or [info]
        by_id = {str(e.get("id")): e for e in entries}

        def meta_for(path: Path) -> dict:
            m = re.search(r"\[([^\]]+)\]$", path.stem)
            return by_id.get(m.group(1), {}) if m else {}

        now = time.time()
        for i, path in enumerate(files):
            meta = meta_for(path) or (info if len(files) == 1 else {})
            title = meta.get("title") or info.get("title") or path.stem
            fields = dict(
                title=title,
                uploader=meta.get("uploader") or meta.get("channel") or info.get("uploader") or info.get("channel"),
                platform=meta.get("extractor_key") or info.get("extractor_key"),
                duration=meta.get("duration") or (info.get("duration") if len(files) == 1 else None),
                thumbnail=meta.get("thumbnail") or info.get("thumbnail"),
            )
            if i == 0:
                target_id, target_dir = item_id, outdir
            else:
                # Extra clips from the same post get their own history entries.
                target_id = db.create_item(item["url"], item["format"], item["quality"], item.get("batch_id"))
                target_dir = config.FILES_DIR / target_id
                target_dir.mkdir(parents=True, exist_ok=True)
                path = path.rename(target_dir / path.name)
            db.update(
                target_id, status="done", stage=None, progress=1, error=None,
                filename=path.name, filesize=path.stat().st_size, finished_at=now, **fields,
            )
        if not db.get(item_id):  # deleted while finishing
            shutil.rmtree(outdir, ignore_errors=True)


class _QuietLogger:
    def debug(self, msg: str) -> None:
        pass

    def info(self, msg: str) -> None:
        pass

    def warning(self, msg: str) -> None:
        log.debug("yt-dlp: %s", msg)

    def error(self, msg: str) -> None:
        log.info("yt-dlp: %s", ANSI_RE.sub("", msg))


def _friendly_error(exc: Exception) -> str:
    msg = ANSI_RE.sub("", str(exc)).strip()
    msg = re.sub(r"^ERROR:\s*", "", msg)
    msg = re.sub(r"^\[[\w:]+\]\s*[\w-]+:\s*", "", msg)
    msg = re.sub(r"\s*\(caused by .*\)$", "", msg)
    low = msg.lower()
    if "unsupported url" in low:
        return "That site or link isn't supported."
    if any(s in low for s in ("logged-in", "login", "log in", "sign in", "cookies", "rate-limit", "private")):
        return "This post needs a signed-in account (private, age-gated or rate-limited). Add a cookies.txt in Settings and retry."
    if "no video formats" in low or "no audio" in low:
        return "No audio found in that post."
    return msg[:500] or exc.__class__.__name__
