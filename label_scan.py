"""Read a nutrition facts label ("Informasi Nilai Gizi") from a photo of a packaged food.

The model copies the numbers exactly as printed and says whether they are per serving or per
100 g / 100 ml. This module turns them into per-100 g values, the unit the app stores.
"""
import json
import re

import photo_ai

PROMPT = """You are reading the nutrition facts table ("Informasi Nilai Gizi" / "Nutrition Facts") on a packaged food or drink from Indonesia. Copy the numbers exactly as printed. Do not guess, convert, or calculate anything.

Reply with JSON only, in exactly this shape (use null for anything not printed on the label):
{"product": "product name and brand as printed on the pack, or null",
 "basis": "per_serving" or "per_100g" or "per_100ml" or "per_pack",
 "basis_amount": the number of grams or millilitres the printed values refer to (for example 30 for "per 30 g", 100 for "per 100 g"), or null,
 "serving_size": grams or millilitres in ONE serving ("takaran saji"), or null,
 "servings_per_pack": number of servings in the pack ("sajian per kemasan"), or null,
 "kcal": energy in kcal ("energi total", kkal). If only kJ is printed, put null,
 "protein_g": protein ("protein") in g,
 "carbs_g": total carbohydrate ("karbohidrat total") in g,
 "fat_g": total fat ("lemak total") in g,
 "sugars_g": sugars ("gula") in g,
 "fiber_g": dietary fibre ("serat pangan") in g,
 "saturated_fat_g": saturated fat ("lemak jenuh") in g,
 "sodium_mg": sodium ("natrium" / "garam (natrium)") in mg,
 "cholesterol_mg": cholesterol ("kolesterol") in mg,
 "readable": true if you could read the table, false if it is missing, blurred or cut off}

Rules:
- If the table has two columns (per serving and per 100 g), use the per 100 g column and set basis "per_100g".
- "basis_amount" is the weight or volume printed in the column header, such as "Per sajian (30 g)" gives 30.
- Numbers use Indonesian style: "1,5" means 1.5.
- "< 1" or "tidak signifikan" means 0.
- Do not put percentages of daily value (%AKG) in any field."""

FIELDS = ["kcal", "protein_g", "carbs_g", "fat_g", "sugars_g", "fiber_g",
          "saturated_fat_g", "sodium_mg", "cholesterol_mg"]
# which row of the ingredient_micros table each extra field is stored in
MICRO_COLUMNS = {"sugars_g": "sugars_total_g", "fiber_g": "fiber_g",
                 "saturated_fat_g": "saturated_fat_g", "sodium_mg": "sodium_mg",
                 "cholesterol_mg": "cholesterol_mg"}


def _num(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if value >= 0 else None
    text = str(value).strip().lower().replace(",", ".")
    if text.startswith("<"):
        return 0.0
    m = re.search(r"\d+(?:\.\d+)?", text)
    return float(m.group(0)) if m else None


def parse_label(text):
    """The model's reply -> {'product', 'readable', 'serving_size', 'servings_per_pack',
    'per100': {field: value per 100 g}, 'basis_note'}. Raises PhotoAIError if unusable."""
    if not text:
        raise photo_ai.PhotoAIError("The model returned an empty answer.")
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        raise photo_ai.PhotoAIError("The model's answer had no JSON in it.")
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        raise photo_ai.PhotoAIError("The model's answer was not valid JSON.")
    if not isinstance(data, dict):
        raise photo_ai.PhotoAIError("The model's answer had the wrong shape.")

    basis = str(data.get("basis") or "").strip().lower()
    amount = _num(data.get("basis_amount"))
    serving = _num(data.get("serving_size"))
    if basis in ("per_100g", "per_100ml"):
        factor = 1.0                              # already per 100 (1 ml of a drink ~ 1 g)
        note = "Angka di label per 100 " + ("ml" if basis == "per_100ml" else "g") + "."
    elif basis in ("per_serving", "per_pack"):
        size = amount or (serving if basis == "per_serving" else None)
        factor = 100.0 / size if size and size > 0 else None
        note = (f"Angka di label per {size:g} (sajian), dihitung ulang ke per 100 g."
                if factor else "Berat per sajian tidak terbaca, isi sendiri.")
    else:
        factor = 100.0 / amount if amount and amount > 0 else None
        note = ("Dihitung ulang ke per 100 g." if factor else
                "Tidak jelas angka itu per berapa gram. Periksa di bawah.")

    per100 = {}
    for field in FIELDS:
        v = _num(data.get(field))
        per100[field] = None if v is None or factor is None else round(v * factor, 1)
    if per100["kcal"] is None and None not in (per100["protein_g"], per100["carbs_g"], per100["fat_g"]):
        per100["kcal"] = round(4 * per100["protein_g"] + 4 * per100["carbs_g"] + 9 * per100["fat_g"])
    return {
        "product": str(data.get("product") or "").strip()[:80],
        "readable": data.get("readable") is not False,
        "serving_size": serving,
        "servings_per_pack": _num(data.get("servings_per_pack")),
        "per100": per100,
        "basis_note": note,
    }


def scan(image_bytes):
    return parse_label(photo_ai.ask(PROMPT, image_bytes))


def energy_warning(v):
    """A short warning if kcal does not match protein/carbs/fat (a misread digit), else ''."""
    try:
        kcal, p, c, f = (float(v[k]) for k in ("kcal", "protein_g", "carbs_g", "fat_g"))
    except (TypeError, ValueError, KeyError):
        return ""
    expected = 4 * p + 4 * c + 9 * f
    if abs(kcal - expected) > max(25, 0.2 * kcal):
        return (f"Kalori {kcal:g} tidak cocok dengan protein/karbo/lemak (sekitar {expected:.0f}). "
                "Periksa angkanya dengan label asli.")
    return ""
