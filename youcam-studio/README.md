# YouCam Studio

A simple web app: upload a portrait, pick a YouCam feature, and see the result.

Features: AI headshot, face swap, virtual try-on (preset style or your own garment photo), mix & match (top + bottom), and enhance.

## Run it on your laptop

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
