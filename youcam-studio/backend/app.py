"""YouCam Studio: a simple web app over the YouCam AI API.

Run:  uvicorn app:app --reload   then open http://localhost:8000
"""
from __future__ import annotations

import base64
import os
import pathlib
import secrets
import time

from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response

load_dotenv()  # reads YOUCAM_API_KEY from a local .env file if present

from youcam import UploadedFile, YouCamClient, YouCamError  # noqa: E402

HERE = pathlib.Path(__file__).parent
MAX_BYTES = 10 * 1024 * 1024  # YouCam limit: 10 MB, jpg/png
ALLOWED = {"image/jpeg", "image/png"}

app = FastAPI(title="YouCam Studio")

# Optional password protection for hosted deployments: set APP_PASSWORD and
# the browser asks for it (any username). Leave unset for local use.
APP_PASSWORD = os.getenv("APP_PASSWORD")


@app.middleware("http")
async def require_password(request: Request, call_next):
    if APP_PASSWORD:
        ok = False
        auth = request.headers.get("authorization", "")
        if auth.startswith("Basic "):
            try:
                _, _, pw = base64.b64decode(auth[6:]).decode().partition(":")
                ok = secrets.compare_digest(pw, APP_PASSWORD)
            except Exception:
                ok = False
        if not ok:
            return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="YouCam Studio"'})
    return await call_next(request)


@app.get("/")
def index() -> FileResponse:
    return FileResponse(HERE / "static" / "index.html")


def is_feminine(kind: str, t: dict) -> bool:
    tid = t.get("id", "")
    if kind == "headshot":
        return tid.startswith("female_")
    return "feminine" in tid or t.get("category_name") == "Feminine"


_template_cache: dict[str, tuple[float, list[dict]]] = {}
CACHE_SECONDS = 6 * 3600


@app.get("/api/templates/{kind}")
async def templates(kind: str):
    """All feminine templates of a kind, across every page, cached for 6 hours."""
    if kind not in ("headshot", "cloth"):
        raise HTTPException(404, "Unknown template kind")
    cached = _template_cache.get(kind)
    if cached and time.time() - cached[0] < CACHE_SECONDS:
        return {"templates": cached[1]}
    try:
        async with YouCamClient() as yc:
            items = [t for t in await yc.list_all_templates(kind) if is_feminine(kind, t)]
    except YouCamError as e:
        raise HTTPException(502, str(e))
    _template_cache[kind] = (time.time(), items)
    return {"templates": items}


async def _upload(yc: YouCamClient, f: UploadFile | None, label: str, file_path: str = "/s2s/v2.0/file") -> UploadedFile:
    if f is None or not f.filename:
        raise HTTPException(400, f"Please upload the {label}.")
    if f.content_type not in ALLOWED:
        raise HTTPException(400, f"The {label} must be a JPG or PNG.")
    data = await f.read()
    if len(data) > MAX_BYTES:
        raise HTTPException(400, f"The {label} must be under 10 MB.")
    return await yc.upload(data, f.filename, file_path)


@app.post("/api/transform")
async def transform(
    feature: str = Form(...),
    photo: UploadFile = File(...),
    reference: UploadFile | None = File(None),  # face (face swap) or garment (try-on)
    bottom: UploadFile | None = File(None),  # mix & match bottom garment
    template_id: str | None = Form(None),
    garment_category: str = Form("auto"),
    scale: int = Form(2),
):
    try:
        async with YouCamClient() as yc:
            # Headshot uses its own File API path (verified live 2026-12-15).
            src_path = "/s2s/v2.0/file/headshot" if feature == "headshot" else "/s2s/v2.0/file"
            src = await _upload(yc, photo, "portrait photo", src_path)
            if feature == "headshot":
                if not template_id:
                    raise HTTPException(400, "Pick a headshot style.")
                urls = await yc.headshot(src, template_id)
            elif feature == "enhance":
                urls = await yc.enhance(src, scale)
            elif feature == "face_swap":
                face = await _upload(yc, reference, "face photo")
                urls = await yc.face_swap(src, face)
            elif feature == "tryon_style":
                if not template_id:
                    raise HTTPException(400, "Pick a clothing style.")
                urls = await yc.try_on_style(src, template_id)
            elif feature == "tryon_garment":
                garment = await _upload(yc, reference, "garment photo")
                urls = await yc.try_on(src, garment, garment_category)
            elif feature == "mix_match":
                top = await _upload(yc, reference, "top garment photo")
                bot = await _upload(yc, bottom, "bottom garment photo")
                urls = await yc.mix_and_match(src, top, bot)
            else:
                raise HTTPException(400, f"Unknown feature: {feature}")
    except YouCamError as e:
        raise HTTPException(502, str(e))
    return {"urls": urls}
