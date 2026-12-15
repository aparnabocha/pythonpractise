"""YouCam Studio: a simple web app over the YouCam AI API.

Run:  uvicorn app:app --reload   then open http://localhost:8000
"""
from __future__ import annotations

import base64
import io
import os
import pathlib
import secrets
import time

from dotenv import load_dotenv
from PIL import Image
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


# Photo-editing features that need only the photo (plus simple options).
SIMPLE_TASKS = {
    "colorize": "colorize",
    "color_correct": "colorize/color-correct",
    "lighting": "lighting",
    "bg_remove": "sod",
    "watermark": "wmk-removal",
}

# Image extender presets: target aspect ratio (w, h).
EXTEND_RATIOS = {"square": (1, 1), "landscape": (16, 9), "portrait": (9, 16), "wide": (4, 3), "tall": (3, 4)}


def extender_payload(width: int, height: int, ratio: str) -> dict:
    rw, rh = EXTEND_RATIOS.get(ratio, (1, 1))
    out_w, out_h = width, height
    if width * rh > height * rw:  # image is wider than target: add height
        out_h = round(width * rh / rw)
    else:
        out_w = round(height * rw / rh)
    if out_w == width and out_h == height:  # already that ratio: extend 25% on every side
        out_w, out_h = round(width * 1.5), round(height * 1.5)
    scale = min(1.0, 4096 / max(out_w, out_h))  # API max side is 4096
    out_w, out_h = int(out_w * scale), int(out_h * scale)
    in_w, in_h = int(width * scale), int(height * scale)
    return {
        "output_width": out_w, "output_height": out_h,
        "input_x": (out_w - in_w) // 2, "input_y": (out_h - in_h) // 2,
        "input_width": in_w, "input_height": in_h,
        "crop_input_x": 0, "crop_input_y": 0, "crop_input_width": width, "crop_input_height": height,
    }


@app.post("/api/transform")
async def transform(
    feature: str = Form(...),
    photo: UploadFile | None = File(None),
    reference: UploadFile | None = File(None),  # face (face swap) or garment (try-on)
    bottom: UploadFile | None = File(None),  # mix & match bottom garment
    mask: UploadFile | None = File(None),  # painted area for object removal / replace
    template_id: str | None = Form(None),
    garment_category: str = Form("auto"),
    scale: int = Form(2),
    intensity: int = Form(60),
    prompt: str = Form(""),
    ratio: str = Form("square"),
    size: str = Form("1328*1328"),
):
    prompt = prompt.strip()
    try:
        async with YouCamClient() as yc:
            if feature == "generate":  # text to image: no photo needed
                if not prompt:
                    raise HTTPException(400, "Describe the image you want.")
                urls = await yc.run_simple(
                    "text-to-image/youcam", {"model": "youcam-image-v2", "prompt": prompt, "size": size}
                )
                return {"urls": urls}

            style = STYLE_FEATURES.get(feature)
            raw = await photo.read() if photo and photo.filename else b""
            if photo:
                await photo.seek(0)
            src = await _upload(yc, photo, "photo", style.file_path if style else "/s2s/v2.0/file")
            base = {"src_file_id": src.file_id}

            if feature == "bg_change" and prompt:
                urls = await yc.run_simple("bg-replace", {**base, "type": "prompt", "prompt": prompt})
            elif style:
                if not template_id:
                    raise HTTPException(400, "Pick a style first.")
                urls = await yc.run_style(style, src, template_id)
            elif feature in SIMPLE_TASKS:
                urls = await yc.run_simple(SIMPLE_TASKS[feature], base)
            elif feature == "enhance":
                urls = await yc.enhance(src, scale)
            elif feature == "bg_blur":
                urls = await yc.run_simple("bg-blur", {**base, "intensity": max(0, min(100, intensity))})
            elif feature == "extend":
                w, h = Image.open(io.BytesIO(raw)).size
                urls = await yc.run_simple("out-paint", {**base, **extender_payload(w, h, ratio)})
            elif feature in ("remove_object", "replace"):
                m = await _upload(yc, mask, "painted area")
                if feature == "remove_object":
                    urls = await yc.run_simple("generative-fill", {**base, "msk_file_id": m.file_id})
                else:
                    if not prompt:
                        raise HTTPException(400, "Describe what to put in the painted area.")
                    urls = await yc.run_simple("obj-replace", {**base, "msk_file_id": m.file_id, "prompt": prompt})
            elif feature == "edit_prompt":
                if not prompt:
                    raise HTTPException(400, "Describe the edit you want.")
                urls = await yc.run_simple(
                    "image-to-image/youcam", {"src_file_ids": [src.file_id], "model": "youcam-image-v2", "prompt": prompt}
                )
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
