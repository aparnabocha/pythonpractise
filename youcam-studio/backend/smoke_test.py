"""Quick check that your key works: enhances one photo and prints the result URL.

Usage (on your laptop):
    pip install httpx
    export YOUCAM_API_KEY=...      # Windows PowerShell: $env:YOUCAM_API_KEY="..."
    python smoke_test.py path/to/photo.jpg

Uses about 2 units.
"""
import asyncio
import pathlib
import sys

from youcam import YouCamClient


async def main(path: str) -> None:
    p = pathlib.Path(path)
    async with YouCamClient() as yc:
        photo = await yc.upload(p.read_bytes(), p.name)
        urls = await yc.enhance(photo, scale=2)
        print("Enhanced image (link valid 2 hours):", urls[0])


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))
