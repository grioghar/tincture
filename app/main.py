"""Tincture: extract the audio from a social media post."""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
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
from .worker import Worker, item_dir, remove_output_file

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("tincture")

STATIC_DIR = Path(__file__).parent / "static"
SESSION_COOKIE = "tincture_session"
USER_COOKIE = "tincture_user"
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
    last = item.get("touched_at") or item.get("finished_at")
    if item["status"] != "done" or item["pinned"] or not hours or not last:
        return None
    return last + hours * 3600


def expire_item(item: dict) -> None:
    shutil.rmtree(item_dir(item["id"]), ignore_errors=True)
    db.update_item(item["id"], status="expired", source_file=None, stage=None)
    for out in db.outputs_for(item["id"]):
        if out["status"] == "done":
            db.update_output(out["id"], status="expired", filename=None, filesize=None)


def cleanup_once() -> dict:
    now = time.time()
    expired = purged = 0
    for item in db.items_by_status("done"):
        exp = expires_at(item)
        if exp and exp <= now and not any(o["status"] in ("queued", "processing") for o in db.outputs_for(item["id"])):
            expire_item(item)
            expired += 1
    cutoff = now - config.HISTORY_DAYS * 86400
    for item in db.items_by_status("expired", "error"):
        if (item["touched_at"] or item["finished_at"] or item["created_at"]) < cutoff:
            shutil.rmtree(item_dir(item["id"]), ignore_errors=True)
            db.delete_item(item["id"])
            purged += 1
    live = {i["id"] for i in db.items_by_status("queued", "processing", "done", "error")}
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


# ------------------------------------------------------------ password auth
def _session_token() -> str:
    pw = hashlib.sha256(config.APP_PASSWORD.encode()).digest()
    return hmac.new(config.secret_key(), b"session-v1:" + pw, hashlib.sha256).hexdigest()


def _authed(request: Request) -> bool:
    if not config.APP_PASSWORD:
        return True
    return hmac.compare_digest(request.cookies.get(SESSION_COOKIE, ""), _session_token())


OPEN_PATHS = {"/api/config", "/api/login", "/api/logout", "/healthz"}


@app.middleware("http")
async def auth_guard(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/") and path not in OPEN_PATHS and not _authed(request):
        return JSONResponse({"detail": "Login required"}, status_code=401)
    return await call_next(request)


class LoginBody(BaseModel):
    password: str


def _secure(request: Request) -> bool:
    return request.headers.get("x-forwarded-proto", request.url.scheme) == "https"


@app.post("/api/login")
async def login(body: LoginBody, request: Request):
    if not config.APP_PASSWORD:
        return {"ok": True}
    if not hmac.compare_digest(body.password.encode(), config.APP_PASSWORD.encode()):
        await asyncio.sleep(1)
        raise HTTPException(401, "Wrong password")
    resp = JSONResponse({"ok": True})
    resp.set_cookie(SESSION_COOKIE, _session_token(), max_age=30 * 86400, httponly=True, samesite="lax",
                    secure=_secure(request))
    return resp


@app.post("/api/logout")
async def logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(SESSION_COOKIE)
    return resp


# ----------------------------------------------------------------- profiles
def sso_name(request: Request) -> str | None:
    if not config.USER_HEADER:
        return None
    name = request.headers.get(config.USER_HEADER, "").strip()
    return name[:40] or None


def current_user(request: Request) -> dict | None:
    """Proxy-provided identity wins; otherwise the profile picked in this browser."""
    name = sso_name(request)
    if name:
        user = db.user_by_name(name)
        if not user:
            with contextlib.suppress(Exception):
                user = db.create_user(name, source="sso")
            user = user or db.user_by_name(name)
        elif user["source"] != "sso":
            db.update_user(user["id"], source="sso")
    else:
        user = db.get_user(request.cookies.get(USER_COOKIE))
    if user and (time.time() - (user.get("last_seen") or 0)) > 60:
        db.update_user(user["id"], last_seen=time.time())
    return user


def require_user(request: Request) -> dict:
    user = current_user(request)
    if not user:
        raise HTTPException(409, "Pick or create a profile first.")
    return user


def _public_user(u: dict) -> dict:
    return {k: u.get(k) for k in ("id", "name", "color", "source", "created_at", "last_seen", "item_count",
                                   "file_count", "last_active")}


def _clean_name(name: str) -> str:
    name = " ".join((name or "").split())[:40]
    if not name:
        raise HTTPException(400, "Give the profile a name.")
    return name


class UserBody(BaseModel):
    name: str | None = None
    color: str | None = None


def _select_response(user: dict, request: Request) -> JSONResponse:
    resp = JSONResponse({"me": _public_user(user)})
    resp.set_cookie(USER_COOKIE, user["id"], max_age=365 * 86400, samesite="lax", secure=_secure(request))
    return resp


@app.post("/api/users")
async def create_user(body: UserBody, request: Request):
    name = _clean_name(body.name)
    if db.user_by_name(name):
        raise HTTPException(409, f"There's already a profile called {name}.")
    return _select_response(db.create_user(name), request)


@app.post("/api/users/{uid}/select")
async def select_user(uid: str, request: Request):
    if sso_name(request):
        raise HTTPException(409, "You're signed in through the proxy, so your profile is fixed.")
    user = db.get_user(uid)
    if not user:
        raise HTTPException(404, "No such profile")
    return _select_response(user, request)


@app.patch("/api/users/{uid}")
async def update_user(uid: str, body: UserBody, request: Request):
    me = require_user(request)
    if me["id"] != uid:
        raise HTTPException(403, "You can only rename your own profile.")
    fields = {}
    if body.name is not None:
        name = _clean_name(body.name)
        other = db.user_by_name(name)
        if other and other["id"] != uid:
            raise HTTPException(409, f"There's already a profile called {name}.")
        if me["source"] == "sso" and name.lower() != me["name"].lower():
            raise HTTPException(409, "This profile's name comes from your sign-in and can't be changed here.")
        fields["name"] = name
    if body.color and body.color in db.COLORS:
        fields["color"] = body.color
    db.update_user(uid, **fields)
    return {"me": _public_user(db.get_user(uid))}


@app.post("/api/users/signout")
async def forget_profile():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(USER_COOKIE)
    return resp


class PrefsBody(BaseModel):
    options: dict


@app.put("/api/me/prefs")
async def put_prefs(body: PrefsBody, request: Request):
    me = require_user(request)
    try:
        opts = formats.normalize(body.options)
    except ValueError as e:
        raise HTTPException(400, str(e))
    opts["trim_start"] = opts["trim_end"] = None  # trims are per-file, not a default
    db.update_user(me["id"], prefs={"options": opts})
    return {"options": opts}


def user_defaults(user: dict | None) -> dict:
    fallback = {"format": db.get_setting("default_format", config.DEFAULT_FORMAT),
                "quality": db.get_setting("default_quality", config.DEFAULT_QUALITY)}
    base = formats.normalize(fallback)
    if user and user["prefs"].get("options"):
        with contextlib.suppress(ValueError):
            return formats.normalize(user["prefs"]["options"], base)
    return base


# ------------------------------------------------------------------- config
def _settings() -> dict:
    d = formats.normalize({"format": db.get_setting("default_format", config.DEFAULT_FORMAT),
                           "quality": db.get_setting("default_quality", config.DEFAULT_QUALITY)})
    return {
        "retention_hours": retention_hours(),
        "default_format": d["format"],
        "default_quality": d["quality"],
        "history_days": config.HISTORY_DAYS,
        "has_cookies": config.COOKIES_PATH.exists(),
    }


@app.get("/api/config")
async def get_config(request: Request):
    authed = _authed(request)
    data = {"version": __version__, "auth_required": bool(config.APP_PASSWORD), "authenticated": authed}
    if authed:
        me = current_user(request)
        data |= {
            "options": formats.public(),
            "settings": _settings(),
            "max_batch": config.MAX_BATCH,
            "me": _public_user(me) if me else None,
            "my_defaults": user_defaults(me),
            "sso": bool(sso_name(request)),
            "colors": db.COLORS,
        }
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
        o = formats.normalize({"format": body.default_format, "quality": body.default_quality})
        db.set_setting("default_format", o["format"])
        db.set_setting("default_quality", o["quality"])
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


# ------------------------------------------------------------------ library
def _public_output(o: dict) -> dict:
    return {
        "id": o["id"], "item_id": o["item_id"], "user_id": o["user_id"], "status": o["status"],
        "progress": o["progress"], "options": o["options"], "label": formats.describe(o["options"]),
        "filename": Path(o["filename"]).name if o.get("filename") else None,
        "filesize": o["filesize"], "error": o["error"], "created_at": o["created_at"],
        "finished_at": o["finished_at"],
    }


def _public_item(item: dict, outputs: list[dict]) -> dict:
    keys = ("id", "url", "user_id", "status", "stage", "progress", "title", "uploader", "platform", "duration",
            "thumbnail", "error", "batch_id", "created_at", "finished_at", "touched_at")
    return {
        **{k: item.get(k) for k in keys},
        "pinned": bool(item["pinned"]),
        "expires_at": expires_at(item),
        "has_source": bool(item.get("source_file")),
        "outputs": [_public_output(o) for o in outputs],
    }


@app.get("/api/library")
async def library(request: Request):
    me = current_user(request)
    items = db.all_items()
    by_item: dict[str, list[dict]] = {}
    for o in db.all_outputs():
        by_item.setdefault(o["item_id"], []).append(o)
    return {
        "me": _public_user(me) if me else None,
        "users": [_public_user(u) for u in db.all_users()],
        "items": [_public_item(i, by_item.get(i["id"], [])) for i in items],
        "now": time.time(),
    }


def _options(raw: dict | None, user: dict) -> dict:
    try:
        return formats.normalize(raw, user_defaults(user))
    except ValueError as e:
        raise HTTPException(400, str(e))


def _enqueue(urls: list[str], opts: dict, user: dict) -> dict:
    if not urls:
        raise HTTPException(400, "No links found. Paste a URL starting with http:// or https://")
    if len(urls) > config.MAX_BATCH:
        raise HTTPException(400, f"Too many links ({len(urls)}); the limit is {config.MAX_BATCH} at a time")
    batch_id = db.new_id() if len(urls) > 1 else None
    ids = []
    for url in urls:
        item_id = db.create_item(url, user["id"], batch_id)
        db.create_output(item_id, user["id"], opts)
        worker.fetch(item_id)
        ids.append(item_id)
    # The last options used become this person's defaults (minus trims).
    db.update_user(user["id"], prefs={"options": {**opts, "trim_start": None, "trim_end": None}})
    return {"added": len(ids), "ids": ids, "batch_id": batch_id}


class SubmitBody(BaseModel):
    text: str | None = None
    urls: list[str] | None = None
    options: dict | None = None
    # v1 compatibility
    format: str | None = None
    quality: str | None = None


@app.post("/api/items")
async def submit(body: SubmitBody, request: Request):
    user = require_user(request)
    raw = dict(body.options or {})
    if body.format:
        raw.setdefault("format", body.format)
    if body.quality is not None:
        raw.setdefault("quality", body.quality)
    urls = extract_urls("\n".join(body.urls or []) + "\n" + (body.text or ""))
    return _enqueue(urls, _options(raw, user), user)


@app.post("/api/items/upload")
async def submit_file(request: Request, file: UploadFile = File(...), options: str | None = Form(None),
                      format: str | None = Form(None), quality: str | None = Form(None)):
    user = require_user(request)
    data = await file.read(config.MAX_UPLOAD_BYTES + 1)
    if len(data) > config.MAX_UPLOAD_BYTES:
        raise HTTPException(413, "File too large (2 MB max for link lists)")
    try:
        raw = json.loads(options) if options else {}
    except ValueError:
        raise HTTPException(400, "Bad options")
    if format:
        raw.setdefault("format", format)
    if quality is not None:
        raw.setdefault("quality", quality)
    return _enqueue(extract_urls(data.decode("utf-8", "replace")), _options(raw, user), user)


def _item_or_404(item_id: str) -> dict:
    item = db.get_item(item_id)
    if not item:
        raise HTTPException(404, "Not found")
    return item


def _output_or_404(oid: str) -> dict:
    out = db.get_output(oid)
    if not out:
        raise HTTPException(404, "Not found")
    return out


def _can_manage_item(user: dict, item: dict) -> bool:
    return item["user_id"] in (None, user["id"])


@app.post("/api/items/{item_id}/reprocess")
async def reprocess(item_id: str, request: Request):
    """Fetch the post again and rebuild every file made from it, with the same settings."""
    require_user(request)
    item = _item_or_404(item_id)
    if item["status"] in ("queued", "processing"):
        raise HTTPException(409, "Already being fetched")
    outs = db.outputs_for(item_id)
    if any(o["status"] == "processing" for o in outs):
        raise HTTPException(409, "A file from this video is still converting; try again in a moment.")
    shutil.rmtree(item_dir(item_id), ignore_errors=True)
    for o in outs:
        db.update_output(o["id"], status="queued", progress=0, filename=None, filesize=None, error=None,
                         finished_at=None)
    db.update_item(item_id, status="queued", stage=None, progress=0, error=None, source_file=None)
    worker.fetch(item_id)
    return {"ok": True}


class OptionsBody(BaseModel):
    options: dict


@app.post("/api/items/{item_id}/outputs")
async def new_output(item_id: str, body: OptionsBody, request: Request):
    """The wrench: make another file from this post with different settings."""
    user = require_user(request)
    item = _item_or_404(item_id)
    try:
        opts = formats.normalize(body.options)  # exactly what was asked; no profile defaults mixed in
    except ValueError as e:
        raise HTTPException(400, str(e))
    oid = db.create_output(item_id, user["id"], opts)
    if item["status"] == "done" and item.get("source_file"):
        worker.convert(oid)
    elif item["status"] in ("error", "expired"):
        db.update_item(item_id, status="queued", stage=None, progress=0, error=None, source_file=None)
        worker.fetch(item_id)
    # queued/processing: the fetch will pick this output up when it finishes
    return {"id": oid}


@app.post("/api/outputs/{oid}/retry")
async def retry_output(oid: str, request: Request):
    require_user(request)
    out = _output_or_404(oid)
    if out["status"] in ("queued", "processing"):
        raise HTTPException(409, "Already in progress")
    remove_output_file(out)
    db.update_output(oid, status="queued", progress=0, filename=None, filesize=None, error=None, finished_at=None)
    item = db.get_item(out["item_id"])
    if item["status"] in ("error", "expired"):
        db.update_item(item["id"], status="queued", stage=None, progress=0, error=None, source_file=None)
        worker.fetch(item["id"])
    elif item["status"] == "done":
        worker.convert(oid)
    return {"ok": True}


@app.delete("/api/outputs/{oid}")
async def delete_output(oid: str, request: Request):
    user = require_user(request)
    out = _output_or_404(oid)
    item = db.get_item(out["item_id"])
    if out["user_id"] not in (None, user["id"]) and not (item and _can_manage_item(user, item)):
        raise HTTPException(403, "Only the person who made this file (or added the video) can delete it.")
    worker.cancel(oid)
    remove_output_file(out)
    db.delete_output(oid)
    return {"ok": True}


@app.delete("/api/items/{item_id}")
async def remove_item(item_id: str, request: Request):
    user = require_user(request)
    item = _item_or_404(item_id)
    if not _can_manage_item(user, item):
        raise HTTPException(403, "Only the person who added this video can remove it.")
    worker.cancel(item_id)
    for o in db.outputs_for(item_id):
        worker.cancel(o["id"])
    db.delete_item(item_id)
    shutil.rmtree(item_dir(item_id), ignore_errors=True)
    return {"ok": True}


class PinBody(BaseModel):
    pinned: bool


@app.post("/api/items/{item_id}/pin")
async def pin(item_id: str, body: PinBody, request: Request):
    require_user(request)
    _item_or_404(item_id)
    db.update_item(item_id, pinned=int(body.pinned))
    return {"ok": True}


class BulkBody(BaseModel):
    action: str  # clear_failed | clear_expired | clear_finished


@app.post("/api/items/bulk")
async def bulk(body: BulkBody, request: Request):
    """Clears only the current profile's own videos."""
    user = require_user(request)
    statuses = {"clear_failed": ("error",), "clear_expired": ("expired",),
                "clear_finished": ("done", "error", "expired")}.get(body.action)
    if not statuses:
        raise HTTPException(400, "Unknown action")
    removed = 0
    for item in db.items_by_status(*statuses):
        if item["user_id"] != user["id"] or (body.action == "clear_finished" and item["pinned"]):
            continue
        if any(o["status"] in ("queued", "processing") for o in db.outputs_for(item["id"])):
            continue
        db.delete_item(item["id"])
        shutil.rmtree(item_dir(item["id"]), ignore_errors=True)
        removed += 1
    return {"removed": removed}


# -------------------------------------------------------------------- files
MEDIA_TYPES = {
    ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".mp4": "audio/mp4", ".opus": "audio/ogg",
    ".ogg": "audio/ogg", ".flac": "audio/flac", ".wav": "audio/wav", ".webm": "audio/webm",
    ".aac": "audio/aac", ".mka": "audio/x-matroska",
}


def _file_path(out: dict) -> Path:
    if out["status"] != "done" or not out["filename"]:
        raise HTTPException(404, "Audio not available")
    path = (config.FILES_DIR / out["filename"]).resolve()
    if config.FILES_DIR.resolve() not in path.parents or not path.exists():
        raise HTTPException(404, "Audio file missing")
    return path


@app.get("/api/outputs/{oid}/audio")
async def audio(oid: str, download: bool = False):
    path = _file_path(_output_or_404(oid))
    return FileResponse(path, media_type=MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream"),
                        filename=path.name, content_disposition_type="attachment" if download else "inline")


@app.get("/api/zip")
async def zip_outputs(ids: str = ""):
    wanted = [i for i in ids.split(",") if i]
    if not wanted:
        raise HTTPException(400, "Nothing selected")
    paths: list[Path] = []
    for oid in wanted[:2000]:
        out = db.get_output(oid)
        if out and out["status"] == "done":
            with contextlib.suppress(HTTPException):
                paths.append(_file_path(out))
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
