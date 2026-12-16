"""Ask a vision model what is on a photo: Google Gemini (default when GEMINI_API_KEY is set)
or a local model through Ollama.

Gemini:  put GEMINI_API_KEY=... in a file named .env next to main.py (or set it as an environment
         variable). Photos are sent to Google.
Ollama:  install Ollama from ollama.com, then   ollama pull qwen3-vl:8b-instruct
         Nothing leaves your computer. Force it with PHOTO_BACKEND=ollama.
"""
import base64
import json
import os
import re
import time
import urllib.error
import urllib.request



def _load_dotenv(path=os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")):
    """Read KEY=value lines from .env into the environment (real environment variables win)."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    key, _, value = line.partition("=")
                    os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    except FileNotFoundError:
        pass


_load_dotenv()

GEMINI_KEY = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or ""
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash")
BACKEND = os.environ.get("PHOTO_BACKEND", "gemini" if GEMINI_KEY else "ollama").strip().lower()
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
MODEL = os.environ.get("OLLAMA_MODEL", "qwen3-vl:8b-instruct")
TIMEOUT = int(os.environ.get("OLLAMA_TIMEOUT", "300"))

KINDS = ("rice", "noodle", "bread", "chicken", "beef", "pork", "fish", "seafood", "egg",
         "tofu_tempeh", "vegetable", "fruit", "soup", "snack", "drink", "sauce", "other")
UNITS = ("piece", "slice", "egg", "bowl", "cup", "spoon", "none")

PROMPT = """You are a nutrition assistant for an Indonesian user. Look carefully at this photo of a meal and list every separate food on it.

For each food, write these fields in this order (describe first, then name):
- "look": 5 to 12 words on what you literally see: shape, colour, texture. Examples: "long thin yellow strands with sauce", "many small white separate grains", "golden crispy battered pieces".
- "kind": exactly one of: rice, noodle, bread, chicken, beef, pork, fish, seafood, egg, tofu_tempeh, vegetable, fruit, soup, snack, drink, sauce, other.
- "name": short Indonesian name that includes how it was cooked, for example "mie goreng", "dada ayam panggang", "tempe goreng", "nasi putih", "sayur bayam". Never just "daging": say which animal.
- "name_en": the same food in plain English.
- "count" and "unit": how many you can count, and of what. unit is one of: piece, slice, egg, bowl, cup, spoon, none. Use piece, slice or egg when you can count them, bowl or cup for soups and drinks, none for food heaped on a plate.
- "plate_share": for food on a plate, the fraction from 0 to 1 of the plate's surface it covers. Use 0 if it is not on a plate or you counted it.
- "grams": your best guess of its weight as eaten.

Rules:
- Noodles are long thin strands (mie, bihun, kwetiau, spaghetti). Rice is many small separate grains. Never call noodles rice.
- Kerupuk and keremes are pale, puffy, brittle fried snacks. They are not noodles.
- Sliced cooked chicken breast is "dada ayam".
- A single mixed dish (nasi goreng, mie ayam, soto, gado-gado) is ONE entry.
- Only list what you can see. Do not repeat a food.

Reply with JSON only, in exactly this shape:
{"items": [{"look": "long thin yellow strands with sauce", "kind": "noodle", "name": "mie goreng", "name_en": "fried noodles", "count": 1, "unit": "none", "plate_share": 0.5, "grams": 220}]}"""


def build_prompt():
    return PROMPT


def model_name():
    return GEMINI_MODEL if BACKEND == "gemini" else MODEL


class PhotoAIError(Exception):
    """The model could not be reached or gave an unusable answer."""


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_items(text):
    """Turn the model's reply into a list with one dict per food, tolerating junk around it."""
    if not text:
        raise PhotoAIError("The model returned an empty answer.")
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        raise PhotoAIError("The model's answer had no JSON in it.")
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        raise PhotoAIError("The model's answer was not valid JSON.")
    raw = data.get("items") if isinstance(data, dict) else None
    if not isinstance(raw, list):
        raise PhotoAIError("The model's answer had no 'items' list.")
    items = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        if not name:
            continue
        try:
            grams = float(str(entry.get("grams")).lower().replace("g", "").replace(",", ".").strip())
        except ValueError:
            grams = 100.0
        kind = str(entry.get("kind") or "").strip().lower().replace(" ", "_")
        unit = str(entry.get("unit") or "").strip().lower()
        items.append({
            "name": name[:80],
            "name_en": str(entry.get("name_en") or "").strip()[:80],
            "look": str(entry.get("look") or "").strip()[:120],
            "kind": kind if kind in KINDS else "other",
            "unit": unit if unit in UNITS else "none",
            "count": _num(entry.get("count")),
            "plate_share": _num(entry.get("plate_share")),
            "grams": min(max(grams, 1.0), 2000.0),
        })
    seen, unique = set(), []
    for it in items:                       # models sometimes list the same food twice
        k = it["name"].lower()
        if k not in seen:
            seen.add(k)
            unique.append(it)
    return unique[:15]


def _mime(image_bytes):
    if image_bytes[:4] == b"\x89PNG":
        return "image/png"
    if image_bytes[:4] == b"RIFF" and image_bytes[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


GEMINI_FALLBACK = os.environ.get("GEMINI_FALLBACK_MODEL", "gemini-3.5-flash-lite")
_BUSY = (429, 500, 502, 503, 504)       # Google is overloaded or hiccuping: worth trying again


def _ask_gemini(prompt, image_bytes):
    """Try the main model up to 3 times, then the fallback model once, when Google is busy."""
    attempts = [(GEMINI_MODEL, 0), (GEMINI_MODEL, 2), (GEMINI_MODEL, 5)]
    if GEMINI_FALLBACK and GEMINI_FALLBACK != GEMINI_MODEL:
        attempts.append((GEMINI_FALLBACK, 0))
    error = None
    for model, wait in attempts:
        if wait:
            time.sleep(wait)
        try:
            return _gemini_once(prompt, image_bytes, model)
        except _Busy as e:
            error = e
    raise PhotoAIError(f"Gemini is not answering ({error}). Check your connection, wait a minute and try again.")


class _Busy(Exception):
    pass


def _gemini_once(prompt, image_bytes, model):
    if not GEMINI_KEY:
        raise PhotoAIError("GEMINI_API_KEY is not set. Put it in a .env file next to main.py.")
    config = {"temperature": 0, "responseMimeType": "application/json"}
    if "flash" in model and "lite" not in model:      # lite models reject this setting
        config["thinkingConfig"] = {"thinkingBudget": 0}      # answer directly: faster and cheaper
    payload = {
        "contents": [{"parts": [
            {"text": prompt},
            {"inline_data": {"mime_type": _mime(image_bytes),
                             "data": base64.b64encode(image_bytes).decode("ascii")}}]}],
        "generationConfig": config,
    }
    request = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": GEMINI_KEY})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            reply = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code in (400, 403):
            raise PhotoAIError("Gemini refused the request. Check GEMINI_API_KEY and GEMINI_MODEL.")
        if e.code == 404:
            raise PhotoAIError(f"Gemini does not know the model '{model}'. Check GEMINI_MODEL.")
        if e.code in _BUSY:
            raise _Busy(f"error {e.code}")
        raise PhotoAIError(f"Gemini returned an error ({e.code}).")
    except TimeoutError:
        raise _Busy("no answer in time")
    except urllib.error.URLError as e:
        if isinstance(e.reason, TimeoutError):
            raise _Busy("no answer in time")
        raise PhotoAIError(f"Cannot reach Gemini ({e.reason}). Check your internet connection, VPN or firewall.")
    except ConnectionError as e:
        raise PhotoAIError(f"Cannot reach Gemini ({e}). Check your internet connection, VPN or firewall.")
    try:
        parts = reply["candidates"][0]["content"]["parts"]
        return "".join(p.get("text", "") for p in parts)
    except (KeyError, IndexError, TypeError):
        raise PhotoAIError("Gemini gave no answer (the photo may have been blocked). Try another photo.")


def _ask_ollama(prompt, image_bytes):
    payload = {
        "model": MODEL,
        "stream": False,
        "format": "json",
        "think": False,                 # answer directly (some models "think" first and are slow)
        "options": {"temperature": 0},
        "messages": [{"role": "user", "content": prompt,
                      "images": [base64.b64encode(image_bytes).decode("ascii")]}],
    }
    request = urllib.request.Request(
        OLLAMA_URL.rstrip("/") + "/api/chat", data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            reply = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise PhotoAIError(f"Ollama does not have the model '{MODEL}'. Run: ollama pull {MODEL}")
        raise PhotoAIError(f"Ollama returned an error ({e.code}).")
    except (urllib.error.URLError, TimeoutError, ConnectionError):
        raise PhotoAIError("Cannot reach Ollama. Is it running? Start it, then try again.")
    return (reply.get("message") or {}).get("content", "")


def ask(prompt, image_bytes):
    """Send a prompt and a photo to the chosen backend; return the raw text answer."""
    return (_ask_gemini if BACKEND == "gemini" else _ask_ollama)(prompt, image_bytes)


def analyze(image_bytes):
    """Send the meal photo to the model and return the detected items."""
    return parse_items(ask(build_prompt(), image_bytes))
