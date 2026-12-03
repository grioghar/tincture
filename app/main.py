"""Tincture: extract the audio from a social media post."""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import logging
import shutil
import tempfile
import time
import zipfile
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.background import BackgroundTask

from . import __version__, config, db, formats
from .inputs import extract_urls
from .worker import Worker

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("tincture")

STATIC_DIR = Path(__file__).parent / "static"
COOKIE = "tincture_session"
CLEANUP_EVERY = 300

worker = Worker(config.CONCURRENCY)


# ---------------------------------------------------------------- lifecycle
@contextlib.asynccontextmanager
async def lifespan(_: FastAPI):
    db.init()
    if db.get_setting("retention_hours") is None:
        db.set_setting("retention_hours", str(config.RETENTION_HOURS))
    await worker.start()
    task = asyncio.create_task(_cleanup_loop())
    log.info("Tincture %s: data in %s, %d worker(s)", __version__, config.DATA_DIR, config.CONCURRENCY)
    yield
    task.cancel()
    await worker.stop()


app = FastAPI(title="Tincture", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None)


def retention_hours() -> float:
    try:
        return max(0.0, float(db.get_setting("retention_hours", str(config.RETENTION_HOURS))))
    except (TypeError, ValueError):
        return float(config.RETENTION_HOURS)


def expires_at(item: dict) -> float | None:
    hours = retention_hours()
    if item["status"] != "done" or item["pinned"] or not hours or not item["finished_at"]:
        return None
    return item["finished_at"] + hours * 3600


def cleanup_once() -> dict:
    now = time.time()
    expired = purged = 0
    for item in db.by_status("done"):
        exp = expires_at(item)
        if exp and exp <= now:
            shutil.rmtree(config.FILES_DIR / item["id"], ignore_errors=True)
            db.update(item["id"], status="expired", filename=None, filesize=None)
            expired += 1
    cutoff = now - config.HISTORY_DAYS * 86400
    for item in db.by_status("expired", "error"):
        if (item["finished_at"] or item["created_at"]) < cutoff:
            db.delete(item["id"])
            purged += 1
    # Remove folders that no longer belong to a live item.
    live = {i["id"] for i in db.by_status("queued", "processing", "done")}
    for d in config.FILES_DIR.iterdir():
        if d.is_dir() and d.name not in live:
            shutil.rmtree(d, ignore_errors=True)
    return {"expired": expired, "purged": purged}


async def _cleanup_loop() -> None:
    while True:
        try:
            result = await asyncio.to_thread(cleanup_once)
            if any(result.values()):
                log.info("cleanup: %s", result)
        except Exception:
            log.exception("cleanup failed")
        await asyncio.sleep(CLEANUP_EVERY)


# --------------------------------------------------------------------- auth
def _session_token() -> str:
    pw = hashlib.sha256(config.APP_PASSWORD.encode()).digest()
    return hmac.new(config.secret_key(), b"session-v1:" + pw, hashlib.sha256).hexdigest()


def _authed(request: Request) -> bool:
    if not config.APP_PASSWORD:
        return True
    return hmac.compare_digest(request.cookies.get(COOKIE, ""), _session_token())


OPEN_PATHS = {"/api/config", "/api/login", "/api/logout", "/healthz"}


@app.middleware("http")
async def auth_guard(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/") and path not in OPEN_PATHS and not _authed(request):
        return JSONResponse({"detail": "Login required"}, status_code=401)
    return await call_next(request)


class LoginBody(BaseModel):
    password: str


@app.post("/api/login")
async def login(body: LoginBody, request: Request):
    if not config.APP_PASSWORD:
        return {"ok": True}
    if not hmac.compare_digest(body.password.encode(), config.APP_PASSWORD.encode()):
        await asyncio.sleep(1)  # slow down guessing
        raise HTTPException(401, "Wrong password")
    resp = JSONResponse({"ok": True})
    secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    resp.set_cookie(COOKIE, _session_token(), max_age=30 * 86400, httponly=True, samesite="lax", secure=secure)
    return resp


@app.post("/api/logout")
async def logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(COOKIE)
    return resp


# ------------------------------------------------------------------ config
def _settings() -> dict:
    fmt, quality = formats.normalize(
        db.get_setting("default_format", config.DEFAULT_FORMAT),
        db.get_setting("default_quality", config.DEFAULT_QUALITY),
    )
    return {
        "retention_hours": retention_hours(),
        "default_format": fmt,
        "default_quality": quality,
        "history_days": config.HISTORY_DAYS,
        "has_cookies": config.COOKIES_PATH.exists(),
    }


@app.get("/api/config")
async def get_config(request: Request):
    authed = _authed(request)
    data = {"version": __version__, "auth_required": bool(config.APP_PASSWORD), "authenticated": authed}
    if authed:
        data |= {"formats": formats.public(), "settings": _settings(), "max_batch": config.MAX_BATCH}
    return data


class SettingsBody(BaseModel):
    retention_hours: float | None = None
    default_format: str | None = None
    default_quality: str | None = None


@app.put("/api/settings")
async def put_settings(body: SettingsBody):
    if body.retention_hours is not None:
        if not 0 <= body.retention_hours <= 24 * 365:
            raise HTTPException(400, "Retention must be between 0 (keep forever) and 8760 hours")
        db.set_setting("retention_hours", str(body.retention_hours))
    if body.default_format is not None:
        fmt, quality = formats.normalize(body.default_format, body.default_quality)
        db.set_setting("default_format", fmt)
        db.set_setting("default_quality", quality)
    await asyncio.to_thread(cleanup_once)
    return _settings()


@app.post("/api/cookies")
async def upload_cookies(file: UploadFile = File(...)):
    data = await file.read(config.MAX_UPLOAD_BYTES + 1)
    if len(data) > config.MAX_UPLOAD_BYTES:
        raise HTTPException(413, "File too large")
    text = data.decode("utf-8", "replace")
    if "\t" not in text:
        raise HTTPException(400, "That doesn't look like a Netscape-format cookies.txt")
    config.COOKIES_PATH.write_text(text)
    config.COOKIES_PATH.chmod(0o600)
    return _settings()


@app.delete("/api/cookies")
async def delete_cookies():
    config.COOKIES_PATH.unlink(missing_ok=True)
    return _settings()


# ------------------------------------------------------------------- items
def _public(item: dict) -> dict:
    return {
        **{k: item[k] for k in (
            "id", "url", "status", "stage", "progress", "title", "uploader", "platform", "duration",
            "thumbnail", "format", "quality", "filename", "filesize", "error", "batch_id",
            "created_at", "finished_at",
        )},
        "pinned": bool(item["pinned"]),
        "format_label": formats.describe(item["format"], item["quality"]),
        "expires_at": expires_at(item),
    }


@app.get("/api/items")
async def list_items():
    return {"items": [_public(i) for i in db.all_items()], "now": time.time()}


def _enqueue(urls: list[str], fmt: str | None, quality: str | None) -> dict:
    if not urls:
        raise HTTPException(400, "No links found. Paste a URL starting with http:// or https://")
    if len(urls) > config.MAX_BATCH:
        raise HTTPException(400, f"Too many links ({len(urls)}); the limit is {config.MAX_BATCH} at a time")
    fmt, quality = formats.normalize(
        fmt or db.get_setting("default_format", config.DEFAULT_FORMAT),
        quality if quality is not None else db.get_setting("default_quality", config.DEFAULT_QUALITY),
    )
    batch_id = db.new_id() if len(urls) > 1 else None
    ids = []
    for url in urls:
        item_id = db.create_item(url, fmt, quality, batch_id)
        worker.enqueue(item_id)
        ids.append(item_id)
    return {"added": len(ids), "ids": ids, "batch_id": batch_id}


class SubmitBody(BaseModel):
    text: str | None = None
    urls: list[str] | None = None
    format: str | None = None
    quality: str | None = None


@app.post("/api/items")
async def submit(body: SubmitBody):
    urls = extract_urls("\n".join(body.urls or []) + "\n" + (body.text or ""))
    return _enqueue(urls, body.format, body.quality)


@app.post("/api/items/upload")
async def submit_file(
    file: UploadFile = File(...),
    format: str | None = Form(None),
    quality: str | None = Form(None),
):
    data = await file.read(config.MAX_UPLOAD_BYTES + 1)
    if len(data) > config.MAX_UPLOAD_BYTES:
        raise HTTPException(413, "File too large (2 MB max for link lists)")
    return _enqueue(extract_urls(data.decode("utf-8", "replace")), format, quality)


def _get_or_404(item_id: str) -> dict:
    item = db.get(item_id)
    if not item:
        raise HTTPException(404, "Not found")
    return item


@app.delete("/api/items/{item_id}")
async def remove(item_id: str):
    _get_or_404(item_id)
    worker.cancel(item_id)
    db.delete(item_id)
    shutil.rmtree(config.FILES_DIR / item_id, ignore_errors=True)
    return {"ok": True}


@app.post("/api/items/{item_id}/retry")
async def retry(item_id: str):
    item = _get_or_404(item_id)
    if item["status"] in ("queued", "processing"):
        raise HTTPException(409, "Already in progress")
    db.update(item_id, status="queued", stage=None, progress=0, error=None, filename=None,
              filesize=None, finished_at=None)
    worker.enqueue(item_id)
    return _public(db.get(item_id))


class PinBody(BaseModel):
    pinned: bool


@app.post("/api/items/{item_id}/pin")
async def pin(item_id: str, body: PinBody):
    _get_or_404(item_id)
    db.update(item_id, pinned=int(body.pinned))
    return _public(db.get(item_id))


class BulkBody(BaseModel):
    action: str  # clear_failed | clear_expired | clear_finished


@app.post("/api/items/bulk")
async def bulk(body: BulkBody):
    statuses = {
        "clear_failed": ("error",),
        "clear_expired": ("expired",),
        "clear_finished": ("done", "error", "expired"),
    }.get(body.action)
    if not statuses:
        raise HTTPException(400, "Unknown action")
    removed = 0
    for item in db.by_status(*statuses):
        if body.action == "clear_finished" and item["pinned"]:
            continue
        db.delete(item["id"])
        shutil.rmtree(config.FILES_DIR / item["id"], ignore_errors=True)
        removed += 1
    return {"removed": removed}


def _file_path(item: dict) -> Path:
    if item["status"] != "done" or not item["filename"]:
        raise HTTPException(404, "Audio not available")
    path = (config.FILES_DIR / item["id"] / item["filename"]).resolve()
    if config.FILES_DIR.resolve() not in path.parents or not path.exists():
        raise HTTPException(404, "Audio file missing")
    return path


MEDIA_TYPES = {
    ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".mp4": "audio/mp4", ".opus": "audio/ogg",
    ".ogg": "audio/ogg", ".flac": "audio/flac", ".wav": "audio/wav", ".webm": "audio/webm",
    ".aac": "audio/aac",
}


@app.get("/api/items/{item_id}/audio")
async def audio(item_id: str, download: bool = False):
    item = _get_or_404(item_id)
    path = _file_path(item)
    return FileResponse(
        path,
        media_type=MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream"),
        filename=path.name,
        content_disposition_type="attachment" if download else "inline",
    )


@app.get("/api/zip")
async def zip_items(ids: str = ""):
    wanted = [i for i in ids.split(",") if i] or [i["id"] for i in db.by_status("done")]
    paths: list[Path] = []
    for item_id in wanted[:1000]:
        item = db.get(item_id)
        if item and item["status"] == "done":
            with contextlib.suppress(HTTPException):
                paths.append(_file_path(item))
    if not paths:
        raise HTTPException(404, "Nothing ready to download")

    def build() -> str:
        tmp = tempfile.NamedTemporaryFile(prefix="tincture-", suffix=".zip", delete=False, dir=config.DATA_DIR)
        tmp.close()
        used: set[str] = set()
        with zipfile.ZipFile(tmp.name, "w", zipfile.ZIP_STORED) as zf:  # audio is already compressed
            for p in paths:
                name, n = p.name, 1
                while name in used:
                    n += 1
                    name = f"{p.stem} ({n}){p.suffix}"
                used.add(name)
                zf.write(p, name)
        return tmp.name

    zip_path = await asyncio.to_thread(build)
    stamp = time.strftime("%Y%m%d-%H%M")
    return FileResponse(zip_path, media_type="application/zip", filename=f"tincture-{stamp}.zip",
                        background=BackgroundTask(Path(zip_path).unlink, missing_ok=True))


@app.get("/healthz")
async def healthz():
    return {"ok": True, "version": __version__}


@app.get("/api/version")
async def version():
    import yt_dlp.version
    return {"tincture": __version__, "yt_dlp": yt_dlp.version.__version__}


# --------------------------------------------------------------- frontend
@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return FileResponse(STATIC_DIR / "favicon.svg", media_type="image/svg+xml")


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")


@app.exception_handler(404)
async def not_found(request: Request, exc):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": getattr(exc, "detail", "Not found")}, status_code=404)
    return Response("Not found", status_code=404)
