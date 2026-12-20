# Nutrition Tracker

Take a photo of a meal and the app lists what is on the plate, estimates the portions, and logs calories and nutrients. The interface is in Indonesian. Foods come from Indonesian food-composition data (TKPI and MyFCD), and daily targets use AKG 2019.

It runs on your own computer, or online with Vercel and Turso. With the default local setup nothing leaves your computer.

What's planned next, and in which order: [ROADMAP.md](ROADMAP.md).

## What it does

- **Photo scan:** a vision model names each food, then the app matches it to a food in the database.
- **Review before saving:** every item can be changed. Type to search the food list, tap an alternative, edit grams.
- **Portion estimate:** from piece counts, how much of the plate a food covers, or the model's own guess. Shows which one was used.
- **Learns from you:** if you correct a food, the app suggests your choice next time.
- **Manual entry**, a **weekly view** with charts, and a **settings** page for your profile and targets.
- **Export:** download your whole meal log as a CSV file.
- Works on phone and desktop layouts.

## Quick start

You need Python 3.10+ and [Ollama](https://ollama.com) (or a Gemini API key, see below).

```
pip install -r requirements.txt
python import_data.py
python import_micros.py
ollama pull qwen3-vl:8b-instruct
uvicorn main:app --reload
```

Open http://127.0.0.1:8000

`import_data.py` loads the starter ingredients and recipes (`ingredients.csv`, `recipes.csv`) into the database. `import_micros.py` then adds their vitamins and minerals. Run both again whenever you change those files.

Use the `-instruct` model tag. The plain tag is a "thinking" model and is slow.

The first photo after starting Ollama is slow because the model loads into memory. If it returns nothing, wait a minute and try again.

No Ollama? Set `PHOTO_PROVIDER=gemini` and `GEMINI_API_KEY` instead (see Settings).

## Settings (environment variables)

Put these in a `.env` file next to `main.py`, one `NAME=value` per line, or set them in the terminal before `uvicorn`. A value set in the terminal wins over `.env`.

| Variable | Default | Use |
|---|---|---|
| `PHOTO_PROVIDER` | `ollama` | Set to `gemini` to use Google's Gemini API instead of Ollama. |
| `OLLAMA_MODEL` | `qwen3-vl:8b-instruct` | Local model name. Must match `ollama list`. |
| `OLLAMA_URL` | `http://localhost:11434` | Where Ollama runs. |
| `OLLAMA_TIMEOUT` | `300` | Seconds to wait for the model. |
| `GEMINI_API_KEY` | none | Key from aistudio.google.com. |
| `GEMINI_MODEL` | `gemini-3.1-flash-lite` | Check the current name in AI Studio. |
| `TURSO_DATABASE_URL` | none | A Turso database to use instead of the local file. |
| `TURSO_AUTH_TOKEN` | none | The token for that Turso database. |
| `DB_FILE` | `foodtracker.db` | The local database file, used when no Turso URL is set. |
| `APP_PASSWORD` | none | If set, every page asks for this password. Always set it when the app is online. |

**Privacy:** with the default setup, photos stay on your computer. With `PHOTO_PROVIDER=gemini` photos are sent to Google, and on the free tier Google may use them to improve its products. Never commit your API key or your `.env` file.

**Careful:** if `.env` has the Turso settings, the app on your computer and every script (`import_data.py`, `import_micros.py`, ...) use the online database too.

PowerShell example: `$env:OLLAMA_MODEL="qwen3-vl:4b-instruct"`
Mac/Linux example: `export OLLAMA_MODEL=qwen3-vl:4b-instruct`

## Put it online (Vercel + Turso)

1. Create a Turso database. Put `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN` in your `.env`.
2. From your computer, load the food data into it: `python import_data.py`, then `python import_micros.py`. The second one takes about a minute over the internet.
3. In the Vercel project settings, add these environment variables: `TURSO_DATABASE_URL`, `TURSO_AUTH_TOKEN`, `PHOTO_PROVIDER=gemini`, `GEMINI_API_KEY` and `APP_PASSWORD`. Ollama can't run on Vercel, so use Gemini there.
4. Deploy. `vercel.json` runs the app in Singapore (`sin1`), close to Indonesia.

Check it on your phone:
- The browser asks for a password.
- **Catat** lists your dishes, which means the food data is loaded.
- A photo scan returns foods, which means the Gemini key works.

## Your data

On the **Target** page, **Unduh data (CSV)** downloads your whole meal log (or open `/export`). There is one row per entry, with grams, calories, macros and micronutrients. It opens in Excel or Google Sheets. A micronutrient cell is empty when none of the food's ingredients have data for it.

## Tests

```
pip install -r requirements-dev.txt
python -m pytest
```

The tests use a temporary database file. They never touch Turso, even if your `.env` has the Turso settings.

## Measure accuracy on your own meals

1. Make a folder `eval/` with 15 to 20 photos of meals you eat.
2. Add `eval/truth.csv`, one row per food on the plate (grams from a kitchen scale if you can):

   ```
   file,name,grams
   lunch1.jpg,nasi putih,150
   lunch1.jpg,ayam goreng,90
   ```
3. Run `python eval_photos.py`. It prints how many foods were found, extras, and typical weight error.
4. To compare models, run it again with `OLLAMA_MODEL=...` or `PHOTO_PROVIDER=gemini`, then compare the last line.

## Project layout

| File | Role |
|---|---|
| `main.py` | Web routes (FastAPI) |
| `photo_ai.py` | Prompt, model backends (Ollama, Gemini), reply parsing |
| `food_match.py` | Matches model names to foods; type-to-search |
| `weights.py` | Portion estimates (typical household values) |
| `photo_memory.py`, `photo_log.py` | Remembers your corrections |
| `database.py` | Storage: a local SQLite file (`foodtracker.db`, not in git) or Turso |
| `foods.csv`, `tkpi.csv`, `akg.csv` | Food data and daily targets |
| `ingredients.csv`, `recipes.csv`, `picks.txt` | Your starter ingredients and recipes |
| `build_foods.py`, `import_*.py`, `make_ingredients.py` | Data preparation scripts |
| `tests/` | Automated tests (`python -m pytest`) |
| `eval_photos.py`, `check_db.py`, `seed_test.py` | Other testing tools |
| `templates/` | Pages, styles, icons |
| `ROADMAP.md` | The plan for what comes next |

## Known limits

- Recognition depends on the model. Published food benchmarks put cloud models ahead of small local ones, and none were found for Indonesian food specifically, so test on your own meals.
- Portion tables are typical household values. Check them against a kitchen scale and adjust `weights.py`.
- Phone browsers, dark mode and the plate-size setting have only been checked in a headless browser, not on real devices.
- Gemini free-tier limits and the current model name were not confirmed. Check AI Studio.
- Ingredients typed in from product labels (for example kecap manis) have no micronutrients, so the micronutrient totals can be a little low.

## Data sources

- TKPI (Indonesian Food Composition Table, Ministry of Health) and MyFCD
- AKG 2019 (Indonesian recommended nutrient intakes)
- Extra food data merged from the `food-nutrition` repository by intanypurbasari; imputed rows are excluded
