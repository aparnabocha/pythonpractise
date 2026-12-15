# YouCam Studio

A simple web app: upload a portrait, pick a YouCam feature, and see the result.

Features: AI headshot, face swap, virtual try-on (preset style or your own garment photo), mix & match (top + bottom), and enhance.

## Option A: host it online (Render, free tier)

1. Merge PR 1 so `render.yaml` is on `main`.
2. Open https://dashboard.render.com/blueprints, click **New Blueprint Instance**, connect GitHub and pick `pythonpractise`.
3. When Render asks for values:
   - `YOUCAM_API_KEY`: your key from the YouCam API Console
   - `APP_PASSWORD`: any password you choose. The browser asks for it, with any username, so strangers can't spend your units.
4. Click **Apply**. In a few minutes you get a link like `https://youcam-studio-xxxx.onrender.com`.

The free tier sleeps when idle, so the first visit after a while takes about 30 seconds.

## Option B: run it on your laptop

You need Python 3.10 or newer.

```bash
cd backend
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # Windows: copy .env.example .env
# open .env and paste your YouCam API key after YOUCAM_API_KEY=
uvicorn app:app --reload
```

Then open http://localhost:8000.

Your key stays in `.env` on your machine. The browser never sees it. Only the Python server talks to YouCam.

## Quick key check

```bash
python smoke_test.py path/to/photo.jpg   # enhances one photo, about 2 units
```

## Notes

- Each transform uses YouCam units. Check feature costs in the API Console.
- Result links expire after 2 hours. Download any you want to keep.
- Mix & match runs two try-ons, bottom first and then top, so it uses about twice the units of one try-on.
