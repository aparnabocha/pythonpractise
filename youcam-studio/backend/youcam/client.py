"""Minimal async client for the YouCam (Perfect Corp) AI API.

Every feature follows the same flow:
  1. POST /s2s/v2.0/file           -> get file_id + signed upload URL
  2. PUT bytes to the signed URL
  3. POST /s2s/v2.0/task/<feature> -> task_id
  4. GET  /s2s/v2.0/task/<feature>/<task_id> until success/error

The API key is read from the YOUCAM_API_KEY environment variable and never
leaves the server. Docs: https://docs.perfectcorp.com/
"""
from __future__ import annotations

import asyncio
import mimetypes
import os
from dataclasses import dataclass, field
from typing import Any

import httpx

BASE_URL = os.getenv("YOUCAM_BASE_URL", "https://yce-api-01.makeupar.com")
POLL_INTERVAL_S = 3.0
POLL_TIMEOUT_S = 300.0


class YouCamError(RuntimeError):
    pass


@dataclass
class UploadedFile:
    file_id: str
    file_name: str


@dataclass(frozen=True)
class StyleFeature:
    """A YouCam feature driven by preset templates (styles)."""
    label: str
    template_path: str
    task: str
    version: str = "v2.0"
    file_path: str = "/s2s/v2.0/file"
    extra: dict = field(default_factory=dict)


# Every template-based portrait feature in the YouCam API (verified live 2026-12-15).
STYLE_FEATURES: dict[str, StyleFeature] = {
    "headshot": StyleFeature("AI headshot", "/s2s/v2.0/task/template/headshot", "headshot-single",
                             file_path="/s2s/v2.0/file/headshot"),
    "studio": StyleFeature("AI studio photo", "/s2s/v2.0/task/template/ai-studio", "ai-studio-single",
                           file_path="/s2s/v2.0/file/ai-studio"),
    "avatar": StyleFeature("AI avatar", "/s2s/v2.0/task/template/ai-avatar", "ai-avatar-single",
                           file_path="/s2s/v2.0/file/ai-avatar"),
    "hairstyle": StyleFeature("AI hairstyle", "/s2s/v2.1/task/template/hair-transfer", "hair-transfer",
                              version="v2.1"),
    # Template try-ons fail without garment_category (verified live).
    "bg_change": StyleFeature("AI background change", "/s2s/v2.0/task/template/bg-replace", "bg-replace",
                              extra={"type": "template"}),
    "tryon_style": StyleFeature("Virtual try-on", "/s2s/v2.0/task/template/cloth", "cloth",
                                extra={"garment_category": "auto"}),
}


def template_gender(t: dict) -> str:
    """'female', 'male' or 'any', from YouCam's id/category naming."""
    tid = t.get("id", "").lower()
    cat = t.get("category_name", "").lower()
    if tid.startswith("female_") or "feminine" in tid or cat == "female":
        return "female"
    if tid.startswith("male_") or tid.startswith("m_") or "masculine" in tid or cat == "male":
        return "male"
    return "any"


def result_urls(res: Any) -> list[str]:
    """Results come back as {url}, {output:[{url}]}, or a list, depending on the feature."""
    if isinstance(res, dict):
        if res.get("url"):
            return [res["url"]]
        for key in ("output", "urls", "results", "images"):
            if isinstance(res.get(key), list):
                return result_urls(res[key])
    if isinstance(res, list):
        return [u for item in res for u in (result_urls(item) if not isinstance(item, str) else [item])]
    raise YouCamError(f"No image in result: {str(res)[:200]}")


class YouCamClient:
    def __init__(self, api_key: str | None = None, base_url: str = BASE_URL):
        key = api_key or os.getenv("YOUCAM_API_KEY")
        if not key:
            raise YouCamError("Set the YOUCAM_API_KEY environment variable.")
        self._http = httpx.AsyncClient(
            base_url=base_url,
            headers={"Authorization": f"Bearer {key}"},
            timeout=60,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def __aenter__(self) -> "YouCamClient":
        return self

    async def __aexit__(self, *exc) -> None:
        await self.aclose()

    # ---------- low level ----------
    async def _request(self, method: str, path: str, **kw) -> dict[str, Any]:
        r = await self._http.request(method, path, **kw)
        try:
            body = r.json()
        except ValueError:
            body = {"raw": r.text}
        if r.status_code >= 400:
            code = body.get("error_code") or body.get("error") or r.status_code
            raise YouCamError(f"{method} {path} failed: {code} {body.get('error_message', '')}".strip())
        return body

    async def upload(self, data: bytes, file_name: str, file_path: str = "/s2s/v2.0/file") -> UploadedFile:
        """Upload image bytes. Some features use a feature-specific path
        such as /s2s/v2.0/file/headshot."""
        content_type = mimetypes.guess_type(file_name)[0] or "image/jpeg"
        body = await self._request(
            "POST",
            file_path,
            json={"files": [{"content_type": content_type, "file_name": file_name, "file_size": len(data)}]},
        )
        f = body["data"]["files"][0]
        req = f["requests"][0]
        async with httpx.AsyncClient(timeout=120) as raw:
            put = await raw.request(req.get("method", "PUT"), req["url"], headers=req.get("headers", {}), content=data)
            if put.status_code >= 400:
                raise YouCamError(f"Upload to signed URL failed: {put.status_code}")
        return UploadedFile(file_id=f["file_id"], file_name=file_name)

    async def run_task(self, feature: str, payload: dict[str, Any], version: str = "v2.0") -> dict[str, Any]:
        """Start a task and poll until it finishes. Returns data.results."""
        started = await self._request("POST", f"/s2s/{version}/task/{feature}", json=payload)
        task_id = started["data"]["task_id"]
        return await self._poll(f"/s2s/{version}/task/{feature}/{task_id}")

    async def _poll(self, path: str, params: dict | None = None) -> dict[str, Any]:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + POLL_TIMEOUT_S
        while True:
            body = await self._request("GET", path, params=params)
            data = body.get("data", {})
            status = data.get("task_status")
            if status == "success":
                return data.get("results", data)
            if status == "error":
                raise YouCamError(f"Task failed: {data.get('error')} {data.get('error_message', '')}")
            if loop.time() > deadline:
                raise YouCamError("Timed out waiting for task.")
            await asyncio.sleep(POLL_INTERVAL_S)

    # ---------- features ----------
    async def list_templates(self, style: "StyleFeature", page_size: int = 20, starting_token: str | None = None) -> dict:
        params: dict[str, Any] = {"page_size": page_size}
        if starting_token:
            params["starting_token"] = starting_token
        return (await self._request("GET", style.template_path, params=params))["data"]

    async def list_all_templates(self, style: "StyleFeature", max_pages: int = 60) -> list[dict]:
        """Follow next_token until every template is fetched."""
        out: list[dict] = []
        token = None
        for _ in range(max_pages):
            page = await self.list_templates(style, starting_token=token)
            out += page.get("templates", [])
            token = page.get("next_token")
            if not token:
                break
        return out

    async def run_style(
        self, style: "StyleFeature", photo: UploadedFile, template_id: str, overrides: dict | None = None
    ) -> list[str]:
        payload = {"src_file_id": photo.file_id, "template_id": template_id, **style.extra, **(overrides or {})}
        return result_urls(await self.run_task(style.task, payload, style.version))

    async def run_simple(self, task: str, payload: dict[str, Any]) -> list[str]:
        """Run any v2.0 task (e.g. 'colorize', 'sod', 'bg-blur') and return result URLs."""
        return result_urls(await self.run_task(task, payload))

    async def enhance(self, photo: UploadedFile, scale: int = 2) -> list[str]:
        if scale not in (1, 2, 4):
            raise YouCamError("scale must be 1, 2 or 4")
        res = await self.run_task("enhance", {"src_file_id": photo.file_id, "scale": scale})
        return [res["url"]]

    async def try_on(
        self,
        person: UploadedFile,
        garment: UploadedFile,
        garment_category: str = "auto",
        change_shoes: bool = True,
    ) -> list[str]:
        """garment_category: full_body, upper_body, lower_body, outer, shoes, auto."""
        res = await self.run_task(
            "cloth-v4",
            {
                "src_file_id": person.file_id,
                "ref_file_id": garment.file_id,
                "garment_category": garment_category,
                "change_shoes": change_shoes,
            },
        )
        return [res["url"]]

    async def mix_and_match(self, person: UploadedFile, top: UploadedFile, bottom: UploadedFile) -> list[str]:
        """Interim mix & match: try on the bottom, then the top on that result.
        Swap for YouCam's dedicated Outfit Mix & Match endpoint once confirmed."""
        step1_url = (await self.try_on(person, bottom, "lower_body"))[0]
        res = await self.run_task(
            "cloth-v4",
            {"src_file_url": step1_url, "ref_file_id": top.file_id, "garment_category": "upper_body"},
        )
        return [res["url"]]

    async def face_swap(self, target: UploadedFile, face: UploadedFile) -> list[str]:
        """Put the face from `face` onto the first face found in `target`.
        Face swap uses the request_id/payload format and query-string polling."""
        pre = await self._request(
            "POST",
            "/s2s/v2.0/task/face-swap/pre-process",
            json={"request_id": 0, "payload": {"file_sets": {"src_ids": [target.file_id]}, "actions": [{"id": 0}]}},
        )
        await self._poll("/s2s/v2.0/task/face-swap/pre-process", params={"task_id": pre["data"]["task_id"]})
        started = await self._request(
            "POST",
            "/s2s/v2.0/task/face-swap",
            json={
                "request_id": 0,
                "payload": {
                    "file_sets": {"src_ids": [target.file_id], "ref_ids": [face.file_id]},
                    "actions": [{"id": 0, "params": {"face_mapping": [{"position": 0, "index": 0}]}}],
                },
            },
        )
        res = await self._poll("/s2s/v2.0/task/face-swap", params={"task_id": started["data"]["task_id"]})
        if isinstance(res, dict) and "url" in res:
            return [res["url"]]
        return [o["url"] for o in res.get("output", res if isinstance(res, list) else [])]
