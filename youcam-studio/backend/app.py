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

from youcam import STYLE_FEATURES, UploadedFile, YouCamClient, YouCamError, template_gender  # noqa: E402

HERE = pathlib.Path(__file__).parent
MAX_BYTES = 10 * 1024 * 1024  # YouCam limit: 10 MB, jpg/png
ALLOWED = {"image/jpeg", "image/png"}

app = FastAPI(title="Aparna Agentic Studio")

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
            return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="Aparna Agentic Studio"'})
    return await call_next(request)


@app.get("/")
def index() -> FileResponse:
    return FileResponse(HERE / "static" / "index.html")


_template_cache: dict[str, tuple[float, list[dict]]] = {}
CACHE_SECONDS = 6 * 3600


@app.get("/api/features")
def features():
    return {k: v.label for k, v in STYLE_FEATURES.items()}


@app.get("/api/templates/{feature}")
async def templates(feature: str, gender: str = "female"):
    """Every template of a style feature for one gender, cached for 6 hours."""
    style = STYLE_FEATURES.get(feature)
    if not style:
        raise HTTPException(404, "Unknown feature")
    cached = _template_cache.get(feature)
    if not cached or time.time() - cached[0] > CACHE_SECONDS:
        try:
            async with YouCamClient() as yc:
                items = await yc.list_all_templates(style)
        except YouCamError as e:
            raise HTTPException(502, str(e))
        for t in items:
            t["gender"] = template_gender(t)
        cached = _template_cache[feature] = (time.time(), items)
    # The toggle already picks the gender, so "Female"/"Masculine" categories become "Featured".
    gender_cats = ("female", "male", "feminine", "masculine")
    items = [
        {**t, "category_name": "Featured"} if t.get("category_name", "").lower() in gender_cats else t
        for t in cached[1]
        if t["gender"] in (gender, "any")
    ]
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
            style = STYLE_FEATURES.get(feature)
            src = await _upload(yc, photo, "portrait photo", style.file_path if style else "/s2s/v2.0/file")
            if style:
                if not template_id:
                    raise HTTPException(400, "Pick a style first.")
                urls = await yc.run_style(style, src, template_id)
            elif feature == "enhance":
                urls = await yc.enhance(src, scale)
            elif feature == "face_swap":
                face = await _upload(yc, reference, "face photo")
                urls = await yc.face_swap(src, face)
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
