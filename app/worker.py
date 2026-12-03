"""Background jobs.

fetch:   download a post's best audio once with yt-dlp and keep it as the item's source.
convert: turn that source into a file with the requested options using ffmpeg.

Keeping the source means the wrench (new settings) never re-downloads, and reprocess
(fresh download) is a fetch followed by the same converts.
"""
from __future__ import annotations

import asyncio
import logging
import re
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yt_dlp
from yt_dlp.utils import DownloadCancelled, DownloadError

from . import config, db
from .formats import AUDIO_EXTS, ffmpeg_args, file_tag

log = logging.getLogger("tincture.worker")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
UNSAFE_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


class _Cancelled(DownloadCancelled):
    pass


def item_dir(item_id: str) -> Path:
    return config.FILES_DIR / item_id


def rel(path: Path) -> str:
    return str(path.relative_to(config.FILES_DIR))


def remove_output_file(output: dict) -> None:
    """Delete an output's file (and its own folder, for files made by v2)."""
    if not output.get("filename"):
        return
    path = config.FILES_DIR / output["filename"]
    if path.parent.name == output["id"]:
        shutil.rmtree(path.parent, ignore_errors=True)
    else:
        path.unlink(missing_ok=True)


class Worker:
    def __init__(self, concurrency: int) -> None:
        self.concurrency = concurrency
        self.executor = ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="job")
        self.queue: asyncio.Queue[tuple[str, str]] = asyncio.Queue()
        self.cancelled: set[str] = set()
        self.procs: dict[str, subprocess.Popen] = {}
        self._procs_lock = threading.Lock()
        self._tasks: list[asyncio.Task] = []
        self._loop: asyncio.AbstractEventLoop | None = None

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        # Anything interrupted by a restart goes back in the queue.
        for item in db.items_by_status("processing"):
            db.update_item(item["id"], status="queued", stage=None, progress=0)
        for out in db.outputs_by_status("processing"):
            db.update_output(out["id"], status="queued", progress=0)
        for item in db.items_by_status("queued"):
            self.fetch(item["id"])
        for out in db.outputs_by_status("queued"):
            item = db.get_item(out["item_id"])
            if item and item["status"] == "done":
                self.convert(out["id"])
        self._tasks = [asyncio.create_task(self._run()) for _ in range(self.concurrency)]

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        with self._procs_lock:
            for p in self.procs.values():
                p.kill()
        self.executor.shutdown(wait=False, cancel_futures=True)

    # Thread-safe: may be called from worker threads.
    def _put(self, job: tuple[str, str]) -> None:
        if self._loop:
            self._loop.call_soon_threadsafe(self.queue.put_nowait, job)
        else:
            self.queue.put_nowait(job)

    def fetch(self, item_id: str) -> None:
        self.cancelled.discard(item_id)
        self._put(("fetch", item_id))

    def convert(self, output_id: str) -> None:
        self.cancelled.discard(output_id)
        self._put(("convert", output_id))

    def cancel(self, job_id: str) -> None:
        self.cancelled.add(job_id)
        with self._procs_lock:
            p = self.procs.get(job_id)
        if p:
            p.kill()

    async def _run(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            kind, job_id = await self.queue.get()
            try:
                fn = self._fetch if kind == "fetch" else self._convert
                await loop.run_in_executor(self.executor, fn, job_id)
            except Exception:
                log.exception("unexpected failure in %s %s", kind, job_id)
            finally:
                self.queue.task_done()

    # ------------------------------------------------------------- fetch
    def _fetch(self, item_id: str) -> None:
        if item_id in self.cancelled or not db.claim_item(item_id):
            return
        item = db.get_item(item_id)
        src_dir = item_dir(item_id) / "source"
        shutil.rmtree(src_dir, ignore_errors=True)
        src_dir.mkdir(parents=True)
        try:
            info = self._download(item, src_dir)
            self._store_sources(item, src_dir, info)
        except _Cancelled:
            shutil.rmtree(src_dir, ignore_errors=True)
        except Exception as exc:
            shutil.rmtree(src_dir, ignore_errors=True)
            if db.get_item(item_id):
                msg = friendly_error(exc)
                db.update_item(item_id, status="error", stage=None, error=msg, finished_at=time.time())
                for out in db.outputs_for(item_id):
                    if out["status"] in ("queued", "processing"):
                        db.update_output(out["id"], status="error", error="The post couldn't be fetched.")
        finally:
            self.cancelled.discard(item_id)

    def _download(self, item: dict, outdir: Path) -> dict:
        item_id = item["id"]
        last = [0.0]

        def check() -> None:
            if item_id in self.cancelled:
                raise _Cancelled("cancelled")

        def on_progress(d: dict) -> None:
            check()
            if d.get("status") == "downloading":
                now = time.monotonic()
                if now - last[0] < 0.75:
                    return
                last[0] = now
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                frac = (d.get("downloaded_bytes") or 0) / total if total else 0
                db.update_item(item_id, stage="Downloading", progress=round(min(frac, 1), 3))

        opts = {
            "format": "bestaudio/best",
            "outtmpl": str(outdir / "%(id)s.%(ext)s"),
            "noplaylist": True,
            "playlistend": 25,  # carousels/threads with several clips, not whole channels
            "quiet": True, "no_warnings": True, "noprogress": True,
            "socket_timeout": 30, "retries": 3,
            "progress_hooks": [on_progress],
            "logger": _QuietLogger(),
        }
        if config.COOKIES_PATH.exists():
            opts["cookiefile"] = str(config.COOKIES_PATH)
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(item["url"], download=True)
            return ydl.sanitize_info(info) if info else {}

    def _store_sources(self, item: dict, src_dir: Path, info: dict) -> None:
        item_id = item["id"]
        files = sorted((p for p in src_dir.iterdir()
                        if p.is_file() and p.suffix.lower() in AUDIO_EXTS and not p.name.endswith(".part")),
                       key=lambda p: p.name)
        if not files:
            raise DownloadError("No audio found in that post.")
        entries = [e for e in (info.get("entries") or []) if e] or [info]
        by_id = {str(e.get("id")): e for e in entries}
        now = time.time()
        pending = [o for o in db.outputs_for(item_id) if o["status"] in ("queued", "processing")]

        for i, path in enumerate(files):
            meta = by_id.get(path.stem) or (info if len(files) == 1 else {})
            fields = dict(
                title=meta.get("title") or info.get("title") or path.stem,
                uploader=meta.get("uploader") or meta.get("channel") or info.get("uploader") or info.get("channel"),
                platform=meta.get("extractor_key") or info.get("extractor_key"),
                duration=meta.get("duration") or (info.get("duration") if len(files) == 1 else None) or probe_duration(path),
                thumbnail=meta.get("thumbnail") or info.get("thumbnail"),
                source_codec=probe_codec(path),
            )
            if i == 0:
                target_id = item_id
            else:
                # Extra clips from the same post become their own items with the same pending files.
                target_id = db.create_item(item["url"], item["user_id"], item.get("batch_id"))
                new_dir = item_dir(target_id) / "source"
                new_dir.mkdir(parents=True, exist_ok=True)
                path = path.rename(new_dir / path.name)
                for o in pending:
                    db.create_output(target_id, o["user_id"], o["options"])
            db.update_item(target_id, status="done", stage=None, progress=1, error=None,
                           source_file=rel(path), finished_at=now, touched_at=now, **fields)
            for o in db.outputs_for(target_id):
                if o["status"] == "queued":
                    self.convert(o["id"])

        if not db.get_item(item_id):  # deleted while we worked
            shutil.rmtree(item_dir(item_id), ignore_errors=True)

    # ----------------------------------------------------------- convert
    def _convert(self, oid: str) -> None:
        out = db.get_output(oid)
        if not out or oid in self.cancelled:
            return
        item = db.get_item(out["item_id"])
        if not item:
            return
        source = config.FILES_DIR / item["source_file"] if item.get("source_file") else None
        if item["status"] != "done" or not source or not source.exists():
            # Source gone (expired or never fetched): fetch again; this output waits in the queue.
            if item["status"] not in ("queued", "processing"):
                db.update_item(item["id"], status="queued", stage=None, progress=0, error=None, source_file=None)
                self.fetch(item["id"])
            return
        if not db.claim_output(oid):
            return

        opts = out["options"]
        args, ext = ffmpeg_args(opts, item.get("source_codec"))
        name = safe_name(item.get("title") or item["id"])
        out_dir = item_dir(item["id"]) / oid
        shutil.rmtree(out_dir, ignore_errors=True)
        out_dir.mkdir(parents=True)
        target = out_dir / f"{name} [{file_tag(opts)}].{ext}"

        cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-loglevel", "error"]
        start, end = opts.get("trim_start"), opts.get("trim_end")
        if start:
            cmd += ["-ss", f"{start:.3f}"]
        cmd += ["-i", str(source), "-vn", "-sn", "-dn", "-map", "0:a:0", "-map_metadata", "-1"]
        if end is not None:
            cmd += ["-t", f"{end - (start or 0):.3f}"]
        tags = {"title": item.get("title"), "artist": item.get("uploader"), "comment": item["url"]}
        for k, v in tags.items():
            if v:
                cmd += ["-metadata", f"{k}={v}"]
        cmd += args + ["-progress", "pipe:1", "-nostats", str(target)]

        total = (end if end is not None else (item.get("duration") or 0)) - (start or 0)
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            with self._procs_lock:
                self.procs[oid] = proc
            last = 0.0
            for line in proc.stdout:
                if line.startswith("out_time_us=") and total > 0:
                    try:
                        frac = int(line.split("=", 1)[1]) / 1e6 / total
                    except ValueError:
                        continue
                    if time.monotonic() - last > 0.75:
                        last = time.monotonic()
                        db.update_output(oid, progress=round(max(0, min(frac, 0.99)), 3))
            stderr = proc.stderr.read()
            code = proc.wait()
        finally:
            with self._procs_lock:
                self.procs.pop(oid, None)

        if oid in self.cancelled or not db.get_output(oid):
            shutil.rmtree(out_dir, ignore_errors=True)
            self.cancelled.discard(oid)
            return
        if code != 0 or not target.exists() or target.stat().st_size == 0:
            shutil.rmtree(out_dir, ignore_errors=True)
            msg = (stderr.strip().splitlines() or ["ffmpeg failed"])[-1][:400]
            db.update_output(oid, status="error", error=f"Conversion failed: {msg}", progress=0)
            return
        now = time.time()
        db.update_output(oid, status="done", progress=1, filename=rel(target), filesize=target.stat().st_size,
                         finished_at=now, error=None)
        db.update_item(item["id"], touched_at=now)


# ------------------------------------------------------------------ helpers
def safe_name(title: str) -> str:
    name = UNSAFE_RE.sub(" ", title).strip(" .")
    name = re.sub(r"\s+", " ", name)
    return (name[:100].rstrip() or "audio")


def _ffprobe(path: Path, entries: str, stream: bool) -> str:
    cmd = ["ffprobe", "-v", "error"]
    if stream:
        cmd += ["-select_streams", "a:0"]
    cmd += ["-show_entries", entries, "-of", "default=nw=1:nk=1", str(path)]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout.strip().splitlines()[0]
    except (IndexError, subprocess.SubprocessError, OSError):
        return ""


def probe_codec(path: Path) -> str | None:
    return _ffprobe(path, "stream=codec_name", True) or None


def probe_duration(path: Path) -> float | None:
    try:
        return float(_ffprobe(path, "format=duration", False))
    except ValueError:
        return None


class _QuietLogger:
    def debug(self, msg: str) -> None:
        pass

    def info(self, msg: str) -> None:
        pass

    def warning(self, msg: str) -> None:
        log.debug("yt-dlp: %s", msg)

    def error(self, msg: str) -> None:
        log.info("yt-dlp: %s", ANSI_RE.sub("", msg))


def friendly_error(exc: Exception) -> str:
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
    if "please report this issue" in low:
        return "The site sent an unexpected response. It may be temporary: try again in a minute."
    return msg[:500] or exc.__class__.__name__

