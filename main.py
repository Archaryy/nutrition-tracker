from datetime import date, datetime, timedelta
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from database import get_connection, init_db
from food_match import load_foods, suggest, user_foods, dish_foods, CONFIDENT
from food_match import search as search_foods
import weights
import base64
import csv
import os
import photo_ai
import photo_memory
import photo_log
import label_scan
import re

app = FastAPI()
templates = Jinja2Templates(directory="templates")

_HARI = ["Senin", "Selasa", "Rabu", "Kamis", "Jumat", "Sabtu", "Minggu"]
_BULAN = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus",
          "September", "Oktober", "November", "Desember"]


def _hari(d, short=False):
    """Day name in Indonesian: {{ day|hari }} -> Rabu, {{ day|hari(true) }} -> Rab"""
    return _HARI[d.weekday()][:3] if short else _HARI[d.weekday()]


def _tgl(d, style="long"):
    """{{ day|tgl }} -> 25 November 2026, {{ day|tgl("short") }} -> 25 Nov"""
    month = _BULAN[d.month - 1]
    return f"{d.day} {month[:3]}" if style == "short" else f"{d.day} {month} {d.year}"


templates.env.filters["hari"] = _hari
templates.env.filters["tgl"] = _tgl

templates.env.globals["css_version"] = lambda: int(os.path.getmtime("templates/styles.css"))


@app.get("/styles.css")
def styles():
    return FileResponse("templates/styles.css", media_type="text/css",
                        headers={"Cache-Control": "no-cache"})

MEAL_TYPES = ["Sarapan", "Makan Siang", "Makan Malam", "Camilan"]

init_db()

with get_connection() as _conn:
    _conn.execute("""
                  CREATE TABLE IF NOT EXISTS targets (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            kcal REAL NOT NULL, protein REAL NOT NULL, carbs REAL NOT NULL, fat REAL NOT NULL)
                  """)
ACTIVITIES = [
    ("1.2", "Hampir tidak olahraga (kerja duduk)"),
    ("1.375", "Olahraga ringan 1-3x/minggu"),
    ("1.55", "Olahraga sedang 3-5x/minggu"),
    ("1.725", "Olahraga berat 6-7x/minggu"),
]

GOALS = [
    ("lose", "Turun berat badan"),
    ("maintain", "Jaga berat badan"),
    ("gain", "Naik berat/ otot")
]

def get_targets(conn):
    return conn.execute("SELECT kcal, protein, carbs, fat FROM targets WHERE id = 1").fetchone()

def suggest_targets(sex, age, weight, height, activity, goal):
    """Mifflin-St Jeor BMR x activity, then adjust for the goal."""
    bmr = 10 * weight + 6.25 * height - 5 * age + (5 if sex == "m" else -161)
    tdee = bmr * activity
    if goal == "lose":
        kcal = max(tdee - 500, bmr)  # never below BMR
    elif goal == "gain":
        kcal = tdee + 300
    else:
        kcal = tdee
    protein = weight * {"lose": 1.6, "gain": 1.8, "maintain": 1.2}[goal]
    fat = kcal * 0.25 / 9
    carbs = max((kcal - protein * 4 - fat * 9) / 4, 0)
    return {k: round(v) for k, v in
            {"tdee": tdee, "kcal": kcal, "protein": protein, "carbs": carbs, "fat": fat}.items()}

def default_meal_type(now):
    if now.hour < 10:
        return "Sarapan"
    if now.hour < 15:
        return "Makan Siang"
    if now.hour < 18:
        return "Camilan"
    if now.hour < 21:
        return "Makan Malam"
    return "Camilan"

def parse_day(text):
    """Turn '2026-11-123' into a date, or fall back to today."""
    try:
        return date.fromisoformat(text)
    except (TypeError, ValueError):
        return date.today()

ENTRIES_SQL = """
SELECT m.id, m.eaten_at, m.meal_type, m.servings,
       d.name, d.serving_label,
       m.servings * COALESCE(SUM(i.kcal_per_100g    * di.grams / 100.0), 0) AS kcal,
       m.servings * COALESCE(SUM(i.protein_per_100g * di.grams / 100.0), 0) AS protein,
       m.servings * COALESCE(SUM(i.carbs_per_100g   * di.grams / 100.0), 0) AS carbs,
       m.servings * COALESCE(SUM(i.fat_per_100g     * di.grams / 100.0), 0) AS fat
FROM meal_log m
JOIN dishes d ON d.id = m.dish_id
LEFT JOIN dish_ingredients di ON di.dish_id = d.id
LEFT JOIN ingredients i ON i.id = di.ingredient_id
WHERE date(m.eaten_at) = ?
GROUP BY m.id
ORDER BY m.eaten_at, m.id
"""

# nutrient key -> (label, unit, rough adult daily reference). The reference is only a
# general yardstick, not personal advice: needs differ by age, sex and condition.
MICROS = {
    "fiber_g": ("Serat", "g", 25),
    "calcium_mg": ("Kalsium", "mg", 1000),
    "iron_mg": ("Zat besi", "mg", 15),
    "zinc_mg": ("Seng", "mg", 10),
    "magnesium_mg": ("Magnesium", "mg", 350),
    "vitamin_c_mg": ("Vitamin C", "mg", 75),
    "sodium_mg": ("Natrium", "mg", 2000),
}

MICRO_SQL = """
SELECT im.nutrient,
       SUM(m.servings * im.per_100g * di.grams / 100.0) AS total,
       SUM(CASE WHEN im.imputed = 1 THEN m.servings * im.per_100g * di.grams / 100.0
                ELSE 0 END) AS imputed_total
FROM meal_log m
JOIN dish_ingredients di ON di.dish_id = m.dish_id
JOIN ingredient_micros im ON im.ingredient_id = di.ingredient_id
WHERE date(m.eaten_at) = ?
GROUP BY im.nutrient
"""


def load_akg(path="akg.csv"):
    """AKG 2019 (Permenkes 28/2019, Tabel 1-3), adults and teens, as a list of rows."""
    try:
        with open(path, newline="", encoding="utf-8-sig") as f:
            return list(csv.DictReader(f))
    except FileNotFoundError:
        return []


AKG_ROWS = load_akg()


def akg_for(profile):
    """The AKG row for this person's sex and age, or None (then generic values are used)."""
    if profile is None:
        return None
    for r in AKG_ROWS:
        if r["sex"] == profile["sex"] and int(r["age_min"]) <= profile["age"] <= int(r["age_max"]):
            return r
    return None


def get_profile(conn):
    return conn.execute("SELECT sex, age FROM profile WHERE id = 1").fetchone()


def day_micros(conn, day, akg=None):
    found = {r["nutrient"]: r for r in conn.execute(MICRO_SQL, (day.isoformat(),))}
    out = []
    for key, (label, unit, ref) in MICROS.items():
        if akg is not None and akg.get(key, "") != "":
            ref = float(akg[key])
        r = found.get(key)
        total = r["total"] if r else 0.0
        out.append({"label": label, "unit": unit, "ref": ref, "total": total,
                    "imputed_pct": (100 * r["imputed_total"] / total) if r and total else 0,
                    "limit": key == "sodium_mg"})
    return out

WEEK_MICRO_SQL = """
SELECT date(m.eaten_at) AS day, im.nutrient,
       SUM(m.servings * im.per_100g * di.grams / 100.0) AS total
FROM meal_log m
JOIN dish_ingredients di ON di.dish_id = m.dish_id
JOIN ingredient_micros im ON im.ingredient_id = di.ingredient_id
WHERE date(m.eaten_at) BETWEEN ? AND ?
GROUP BY day, im.nutrient
"""


def week_micros(conn, first, last, logged_days, akg=None):
    """Average per logged day, and on how many logged days the reference was reached."""
    if not logged_days:
        return []
    per_day = {}
    for r in conn.execute(WEEK_MICRO_SQL, (first.isoformat(), last.isoformat())):
        per_day[(r["day"], r["nutrient"])] = r["total"]
    out = []
    for key, (label, unit, ref) in MICROS.items():
        if akg is not None and akg.get(key, "") != "":
            ref = float(akg[key])
        totals = [per_day.get((d, key), 0.0) for d in logged_days]
        limit = key == "sodium_mg"
        hit = sum(1 for t in totals if (t <= ref if limit else t >= ref))
        out.append({"label": label, "unit": unit, "ref": ref, "limit": limit,
                    "avg": sum(totals) / len(totals), "hit": hit, "days": len(totals)})
    return out

@app.get("/")
def home(request: Request, day: str =""):
    shown = parse_day(day)
    now = datetime.now()
    with get_connection() as conn:
        entries = conn.execute(ENTRIES_SQL, (shown.isoformat(), )).fetchall()
        dishes = conn.execute(
            "SELECT id, name, serving_label FROM dishes ORDER BY name"
        ).fetchall()
        targets = get_targets(conn)
        akg = akg_for(get_profile(conn))
        micros = day_micros(conn, shown, akg) if entries else []
        totals = {
            key: sum(e[key] for e in entries) for key in ("kcal", "protein", "carbs", "fat")
        }
    return templates.TemplateResponse(request, "index.html", {
        "page": "today",
        "targets": targets,
        "day": shown,
        "prev_day": shown - timedelta(days=1),
        "next_day": shown + timedelta(days=1),
        "is_today": shown == date.today(),
        "entries": entries,
        "dishes": dishes,
        "totals": totals,
        "micros": micros,
        "akg": akg,
        "meal_types": MEAL_TYPES,
        "default_meal": default_meal_type(now),
        "now_time": now.strftime("%H:%M"),
    })
@app.get("/add")
def add_page(request: Request, day: str = ""):
    """Log a dish you already have by hand."""   
    now = datetime.now()
    with get_connection() as conn:
        dishes = conn.execute(
            "SELECT id, name, serving_label FROM dishes ORDER BY name"
        ).fetchall()
        return templates.TemplateResponse(request, "add.html", {
            "page": "add",
            "dishes": dishes,
            "day": parse_day(day).isoformat(),
            "meal_types": MEAL_TYPES,
            "default_meal": default_meal_type(now),
            "now_time": now.strftime("%H:%M"),
        })
 
@app.post("/log")
def log_meal(
    day: str = Form(...),
    time: str = Form(...),
    meal_type: str = Form(...),
    dish_id: int = Form(...),
    servings: float = Form(...),
):
    try:
        eaten_at = datetime.fromisoformat(f"{day} {time}")
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date or time")
    if meal_type not in MEAL_TYPES:
        raise HTTPException(status_code=400, detail="Invalid meal type")
    if not 0 < servings <= 20:
        raise HTTPException(status_code=400, detail="Servings must be above 0 and at most 20")

    with get_connection() as conn:
        exists = conn.execute("SELECT 1 FROM dishes WHERE id = ?", (dish_id,)).fetchone()
        if exists is None:
            raise HTTPException(status_code=400, detail="Unknown dish")
        conn.execute(
            "INSERT INTO meal_log (eaten_at, meal_type, dish_id, servings) VALUES (?, ?, ?, ?)",
            (eaten_at.strftime("%Y-%m-%d %H:%M"), meal_type, dish_id, servings),
        )
    return RedirectResponse(f"/?day={eaten_at.date().isoformat()}", status_code=303)


@app.post("/delete/{entry_id}")
def delete_entry(entry_id: int, day: str = Form("")):
    with get_connection() as conn:
        conn.execute("DELETE FROM meal_log WHERE id = ?", (entry_id,))
    return RedirectResponse(f"/?day={parse_day(day).isoformat()}", status_code=303)

DAILY_SQL = """
SELECT date(m.eaten_at) AS day,
       SUM(m.servings * COALESCE(i.kcal_per_100g    * di.grams / 100.0, 0)) AS kcal,
       SUM(m.servings * COALESCE(i.protein_per_100g * di.grams / 100.0, 0)) AS protein,
       SUM(m.servings * COALESCE(i.carbs_per_100g   * di.grams / 100.0, 0)) AS carbs,
       SUM(m.servings * COALESCE(i.fat_per_100g     * di.grams / 100.0, 0)) AS fat
FROM meal_log m
LEFT JOIN dish_ingredients di ON di.dish_id = m.dish_id
LEFT JOIN ingredients i ON i.id = di.ingredient_id
WHERE date(m.eaten_at) BETWEEN ? AND ?
GROUP BY date(m.eaten_at)
"""


@app.get("/week")
def week(request: Request, end: str = ""):
    last = parse_day(end)
    first = last - timedelta(days=6)
    with get_connection() as conn:
        rows = {r["day"]: r for r in conn.execute(DAILY_SQL, (first.isoformat(), last.isoformat()))}
        targets = get_targets(conn)
        akg = akg_for(get_profile(conn))
        micros = week_micros(conn, first, last, sorted(rows), akg)
    days = []
    for n in range(7):
        d = first + timedelta(days=n)
        r = rows.get(d.isoformat())
        days.append({"date": d, "logged": r is not None,
                     "kcal": r["kcal"] if r else 0.0})
    logged = [rows[k] for k in rows]
    avg = {key: (sum(r[key] for r in logged) / len(logged) if logged else 0)
           for key in ("kcal", "protein", "carbs", "fat")}
    scale = max([d["kcal"] for d in days] + [targets["kcal"] if targets else 0, 1]) * 1.1
    return templates.TemplateResponse(request, "week.html", {
        "page": "week", "days": days, "targets": targets, "avg": avg,
        "logged_days": len(logged), "scale": scale, "micros": micros, "akg": akg,
        "prev_end": last - timedelta(days=7), "next_end": last + timedelta(days=7),
    })


def _float(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


@app.get("/settings")
def settings(request: Request, saved: int = 0, sex: str = "", age: str = "", weight: str = "",
             height: str = "", activity: str = "1.375", goal: str = "maintain"):
    with get_connection() as conn:
        current = get_targets(conn)
        profile = get_profile(conn)
    form = dict(current) if current else {"kcal": "", "protein": "", "carbs": "", "fat": ""}
    suggestion = None
    a, w, h, act = _float(age), _float(weight), _float(height), _float(activity)
    if (sex in ("m", "f") and goal in dict(GOALS) and activity in dict(ACTIVITIES)
            and a and w and h and 15 <= a <= 90 and 30 <= w <= 250 and 120 <= h <= 230):
        suggestion = suggest_targets(sex, a, w, h, act, goal)
        form = suggestion
    return templates.TemplateResponse(request, "settings.html", {
        "page": "settings", "saved": bool(saved), "profile": profile,
        "akg": akg_for(profile), "form": form, "suggestion": suggestion,
        "activities": ACTIVITIES, "goals": GOALS,
        "calc": {"sex": sex or "m", "age": age, "weight": weight, "height": height,
                 "activity": activity, "goal": goal},
    })


@app.post("/settings")
def save_settings(kcal: float = Form(...), protein: float = Form(...),
                  carbs: float = Form(...), fat: float = Form(...)):
    if not (800 <= kcal <= 6000 and 10 <= protein <= 500 and 20 <= carbs <= 900 and 10 <= fat <= 300):
        raise HTTPException(status_code=400, detail="Target di luar rentang wajar")
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO targets (id, kcal, protein, carbs, fat) VALUES (1, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET kcal=excluded.kcal, protein=excluded.protein,
               carbs=excluded.carbs, fat=excluded.fat""",
            (kcal, protein, carbs, fat))
    return RedirectResponse("/settings?saved=1", status_code=303)

@app.post("/profile")
def save_profile(sex: str = Form(...), age: int = Form(...)):
    if sex not in ("m", "f") or not 13 <= age <= 120:
        raise HTTPException(status_code=400, detail="Profil tidak valid")
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO profile (id, sex, age) VALUES (1, ?, ?)
               ON CONFLICT(id) DO UPDATE SET sex=excluded.sex, age=excluded.age""",
            (sex, age))
    return RedirectResponse("/settings?saved=1", status_code=303)



_FOODS_CSV = load_foods()   # loaded once at startup (foods with guessed macros are left out)


def _catalog(conn):
    """Your own foods first, then the catalog: (foods, labels, label->food, id->food).
    A catalog food you already use (it became one of your ingredients) is listed only once,
    under your ingredient, and its catalog code still points to it."""
    mine = user_foods(conn)
    mine_by_id = {f["food_id"]: f for f in mine}
    imported = {}
    for r in conn.execute("SELECT id, source FROM ingredients WHERE source IS NOT NULL"):
        for code in re.findall(r"(?:tkpi|myfcd)_\d{4}", r["source"], re.I):
            imported[code.lower()] = f"ing_{r['id']}"
    foods = mine + dish_foods(conn) + [f for f in _FOODS_CSV if f["food_id"] not in imported]
    labels, lookup = photo_log.label_map(foods)
    by_id = {f["food_id"]: f for f in foods}
    for code, ing in imported.items():
        by_id[code] = mine_by_id[ing]
    return foods, labels, lookup, by_id


@app.get("/photo")
def photo_upload(request: Request):
    """Show the photo upload form."""
    return templates.TemplateResponse(request, "photo_upload.html", {
        "page": "photo",
        "model": photo_ai.model_name(),
        "cloud": photo_ai.BACKEND == "gemini",
        })


@app.get("/foods/search")
def food_search(q: str = ""):
    """Type-to-search for the food picker on the review page."""
    with get_connection() as conn:
        foods, labels, _, _ = _catalog(conn)
    label_of = {f["food_id"]: l for f, l in zip(foods, labels)}
    return [{"label": label_of[f["food_id"]], "kcal": round(float(f["kcal"] or 0)),
             "mine": f["food_id"].startswith(("ing_", "dish_"))}
            for f in search_foods(q, foods, limit=8)]


@app.post("/photo")
async def photo_analyze(request: Request, photo: UploadFile = File(...), plate: int = Form(24)):
    """Receive the uploaded image, run the vision model, show the review form."""
    image_bytes = await photo.read()
    photo_src = ("data:" + (photo.content_type or "image/jpeg") + ";base64,"
                 + base64.b64encode(image_bytes).decode("ascii"))
    plate = plate if 15 <= plate <= 40 else weights.REFERENCE_PLATE_CM

    with get_connection() as conn:
        foods, labels, lookup, by_id = _catalog(conn)
        label_of = {f["food_id"]: l for f, l in zip(foods, labels)}
        error, detected = None, []
        try:
            detected = photo_ai.analyze(image_bytes)
        except photo_ai.PhotoAIError as exc:
            error = str(exc)

        kcal_map = {l.lower(): float(f["kcal"] or 0) for f, l in zip(foods, labels)}
        rows = []
        for item in detected:
            seen = item["name"]
            grams, how = weights.estimate(item, plate)
            pick, why = "", ""
            matches = suggest(seen, foods, limit=5, alt=item.get("name_en"), kind=item.get("kind"))
            known = photo_memory.recall(conn, seen)
            if known and known["food_id"] in by_id:           # you taught us this one
                pick = label_of[by_id[known["food_id"]]["food_id"]]
                grams = int(known["grams"])
                how = ""
                why = f"sesuai pilihanmu sebelumnya ({known['n']}x)"
            elif matches and matches[0][0] >= CONFIDENT:
                pick = label_of[matches[0][1]["food_id"]]
            alts = [label_of[f["food_id"]] for _, f in matches if label_of[f["food_id"]] != pick][:4]
            rows.append({"seen": seen, "look": item.get("look", ""), "grams": grams, "how": how,
                         "pick": pick, "alts": alts, "why": why})
        for _ in range(1 if rows else 3):        # blank rows, for foods the model missed
            rows.append({"seen": "", "look": "", "grams": "", "how": "", "pick": "",
                         "alts": [], "why": ""})

    now = datetime.now()
    return templates.TemplateResponse(request, "photo_review.html", {
        "page": "photo",
        "photo_src": photo_src,
        "error": error,
        "rows": rows,
        "kcal_map": kcal_map,
        "day": date.today().isoformat(),
        "now_time": now.strftime("%H:%M"),
        "default_meal": default_meal_type(now),
        "meal_types": MEAL_TYPES,
    })

@app.post("/photo/save")
async def photo_save(request: Request):
    """Save the reviewed rows: one log entry per food, and remember what you corrected."""
    form = await request.form()
    day = parse_day(form.get("day", ""))
    time_str = form.get("time", datetime.now().strftime("%H:%M"))
    meal_type = form.get("meal_type", MEAL_TYPES[0])
    if meal_type not in MEAL_TYPES:
        meal_type = MEAL_TYPES[0]
    try:
        eaten_at = datetime.strptime(f"{day.isoformat()} {time_str}", "%Y-%m-%d %H:%M")
    except ValueError:
        eaten_at = datetime.combine(day, datetime.now().time())

    with get_connection() as conn:
        _, _, lookup, by_id = _catalog(conn)
        items, i = [], 0
        while f"food_{i}" in form or f"grams_{i}" in form:
            food = photo_log.find_food(form.get(f"food_{i}"), lookup, by_id)
            try:
                grams = float(form.get(f"grams_{i}") or 0)
            except ValueError:
                grams = 0
            if food is not None and 0 < grams <= 2000:
                items.append({"food": food, "grams": grams})
                photo_memory.remember(conn, form.get(f"seen_{i}") or "", food["food_id"],
                                      food["name"], grams)
            i += 1
        if items:
            photo_log.save_items(conn, items, eaten_at, meal_type)

    return RedirectResponse(f"/?day={day.isoformat()}", status_code=303)


# ---- nutrition label scanner -------------------------------------------------------------------

def _label_form(scan_result=None, error=None, photo_src=""):
    v = (scan_result or {}).get("per100", {})
    return {"error": error, "photo_src": photo_src, "scan": scan_result or {},
            "v": {k: ("" if v.get(k) is None else v[k]) for k in label_scan.FIELDS},
            "warning": label_scan.energy_warning(v) if scan_result else ""}


@app.get("/label")
def label_upload(request: Request):
    return templates.TemplateResponse(request, "label_upload.html", {
        "page": "photo", "model": photo_ai.model_name(), "cloud": photo_ai.BACKEND == "gemini"})


@app.post("/label")
async def label_analyze(request: Request, photo: UploadFile = File(...)):
    image_bytes = await photo.read()
    photo_src = ("data:" + (photo.content_type or "image/jpeg") + ";base64,"
                 + base64.b64encode(image_bytes).decode("ascii"))
    result, error = None, None
    try:
        result = label_scan.scan(image_bytes)
        if not result["readable"]:
            error = "Tabel nilai gizi tidak terbaca di foto ini. Coba foto lebih dekat dan terang."
    except photo_ai.PhotoAIError as exc:
        error = str(exc)
    now = datetime.now()
    ctx = _label_form(result, error, photo_src)
    ctx.update({"page": "photo", "day": date.today().isoformat(), "now_time": now.strftime("%H:%M"),
                "default_meal": "Camilan", "meal_types": MEAL_TYPES})
    return templates.TemplateResponse(request, "label_review.html", ctx)


def _label_number(form, key, low=0, high=100000):
    try:
        n = float(str(form.get(key) or "").replace(",", "."))
    except ValueError:
        return None
    return n if low <= n <= high else None


@app.post("/label/save")
async def label_save(request: Request):
    """Store the reviewed label as one of your ingredients (per 100 g), optionally log it."""
    form = await request.form()
    name = " ".join((form.get("name") or "").split())[:80]
    macros = {k: _label_number(form, k, high=1000 if k == "kcal" else 100)
              for k in ("kcal", "protein_g", "carbs_g", "fat_g")}
    if not name or None in macros.values():
        raise HTTPException(status_code=400, detail="Nama dan kalori/protein/karbo/lemak per 100 g wajib diisi")
    micros = {}
    for field, column in label_scan.MICRO_COLUMNS.items():
        n = _label_number(form, field)
        if n is not None:
            micros[column] = n

    with get_connection() as conn:
        row = conn.execute("SELECT id, source FROM ingredients WHERE name = ? COLLATE NOCASE", (name,)).fetchone()
        if row and not (row["source"] or "").startswith("label"):
            name = f"{name} (label)"                      # never overwrite a catalog ingredient
            row = conn.execute("SELECT id FROM ingredients WHERE name = ? COLLATE NOCASE", (name,)).fetchone()
        values = (macros["kcal"], macros["protein_g"], macros["carbs_g"], macros["fat_g"], "label: scan foto kemasan")
        if row:
            ingredient_id = row["id"]
            conn.execute("UPDATE ingredients SET kcal_per_100g=?, protein_per_100g=?, carbs_per_100g=?, "
                         "fat_per_100g=?, source=? WHERE id=?", values + (ingredient_id,))
            conn.execute("DELETE FROM ingredient_micros WHERE ingredient_id = ?", (ingredient_id,))
        else:
            ingredient_id = conn.execute(
                "INSERT INTO ingredients (name, kcal_per_100g, protein_per_100g, carbs_per_100g, "
                "fat_per_100g, source) VALUES (?, ?, ?, ?, ?, ?)", (name,) + values).lastrowid
        for column, amount in micros.items():
            conn.execute("INSERT INTO ingredient_micros (ingredient_id, nutrient, per_100g, imputed) "
                         "VALUES (?, ?, ?, 0)", (ingredient_id, column, amount))

        grams = _label_number(form, "eaten_g", low=1, high=2000)
        if form.get("log") and grams:
            day = parse_day(form.get("day", ""))
            try:
                eaten_at = datetime.strptime(f"{day.isoformat()} {form.get('time', '')}", "%Y-%m-%d %H:%M")
            except ValueError:
                eaten_at = datetime.combine(day, datetime.now().time())
            meal_type = form.get("meal_type") if form.get("meal_type") in MEAL_TYPES else "Camilan"
            food = next(f for f in user_foods(conn) if f["food_id"] == f"ing_{ingredient_id}")
            photo_log.save_items(conn, [{"food": food, "grams": grams}], eaten_at, meal_type)
            return RedirectResponse(f"/?day={eaten_at.date().isoformat()}", status_code=303)
    return RedirectResponse("/label?saved=1", status_code=303)
