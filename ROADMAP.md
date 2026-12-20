# Roadmap

**Goal:** log every meal of a normal day in under 2 minutes, on your phone, with numbers you can trust.

**Now working on:** Phase 0

## How to use this file

- Work top to bottom. A phase is finished when its "Done when" check passes on your real meals. Then start the next one.
- Got a new idea in the middle of a phase? Put it in the **Parking lot** at the bottom. Don't build it yet.
- One checkbox is about one small commit. Tick it when it's merged.
- Before starting any work, Claude reads this file and says which item it is working on. If a request doesn't fit the current phase, Claude says so and suggests the Parking lot.

## Ground rules (keep these as the app grows)

- **Review before saving.** The AI suggests, you confirm.
- **Every number has a source:** a TKPI code, a product label, a recipe or USDA. Guessed (imputed) macros are never logged without telling you.
- **History doesn't change.** Editing a food or recipe never changes meals you already logged.
- **Indonesian interface, phone first.**
- **Privacy:** photos go to Gemini only when you scan them. Nothing else leaves the app.

## Where we are (December 2026)

**Already works:** photo scan, then review, then log. 1,249 measured foods (TKPI + MyFCD). 54 recipes. Daily and weekly views with macros and 7 micronutrients against AKG 2019. A target calculator. The app learns from your corrections. Deployed on Vercel with Turso.

**What slows down daily use:**

1. The manual **Catat** page only has a dropdown of saved dishes. You can't search the 1,249-food catalog there or enter grams. Only the photo review page can do that.
2. You can delete a logged entry but you can't edit it.
3. The only way to make a recipe is to edit `recipes.csv` and run scripts on a computer.
4. A recipe's weight is the sum of its raw ingredients. The cooked weight isn't stored (rice absorbs water, frying loses it), so "I ate 250 g of it" comes out wrong.
5. Editing a recipe would quietly change past days, because totals are recalculated from the recipe every time.
6. TKPI is mostly single ingredients. Many everyday dishes (warteg, padang, street food, drinks) are missing, or you can only get them through a photo.
7. There are no packaged products except two labels typed in by hand.

## Phase 0: Make it safe to use every day (small)

- [x] Turso has the food data: 65 ingredients and 54 recipes were already there. Micronutrients were missing (0 rows), so `import_micros.py` was run on 2026-12-13 (952 values for 56 ingredients).
- [ ] **You, on your phone:** `APP_PASSWORD`, `PHOTO_PROVIDER=gemini` and `GEMINI_API_KEY` are set in Vercel. The browser asks for the password, **Catat** lists dishes, and a photo scan returns foods. Also fill in **Target** (targets and profile are still empty).
- [x] Make the README match the code (`PHOTO_PROVIDER`, the Gemini model name, the Turso and password settings, a deployment section, no `debug_photo.py`).
- [x] Export your log as a CSV file: `/export`, with a button on the **Target** page. Your logged data is the valuable part.
- [x] Add `pytest` tests for the math we are about to change: the target calculator, dish totals, grams to servings in `save_items`, and the export (17 tests). They never touch Turso.

**Done when:** you've logged one full real day on your phone with the deployed app.

## Phase 1: Fast daily logging

- [ ] Search to log on **Catat**: one search box over your foods, your recipes and the catalog (reusing `/foods/search`), then enter grams or portions. This replaces the dish dropdown.
- [ ] Edit a logged entry: grams or portions, meal and time.
- [ ] **Sering dimakan** (eaten often) and **Terakhir** (recent) lists: one tap logs the food again with the last amount you used.
- [ ] Copy a meal from another day ("salin sarapan kemarin").
- [ ] The home page shows what's left today: calories and protein.

**Done when:** a normal day (3 meals and 1 snack) can be logged in under 2 minutes without using the camera.

## Phase 2: Recipes, combining ingredients in the app

- [ ] Recipes (the `dishes` table) get three new fields: `servings` (how many portions one batch makes), `cooked_grams` (optional, weight of the whole cooked batch) and `archived`.
- [ ] Copy on edit: if a recipe is already in your log, editing it saves a new version and archives the old one, so past days stay the same.
- [ ] Recipe builder page (`/resep`): a name, ingredient rows (search, then grams), the number of portions and an optional cooked weight. Totals per portion and per 100 g update as you type.
- [ ] Duplicate a recipe to make your own version of it.
- [ ] **Simpan sebagai resep** button on the photo review page, to turn a reviewed plate into a recipe you can reuse.
- [ ] Log a recipe by portions or by grams eaten (using the cooked weight when you entered one).

**Done when:** you can create a dish you cook at home on your phone, and log half a portion of it the next day.

## Phase 3: More Indonesian food data

The vision model only names the food. `food_match.py` then looks that name up in this data. More data means better search and better photo matches. Add data based on what you actually eat, not on what happens to exist.

- [ ] **Miss log:** record searches and photo items that found nothing, or that you corrected. This list decides what gets added next.
- [ ] **Ready dishes:** grow `recipes.csv` from 54 to about 150 everyday dishes (warteg, padang, street food, gorengan, breakfast, and drinks like es teh manis and kopi susu). Build each one from TKPI ingredients and note where the recipe came from. Start with the miss log.
- [ ] **Aliases** (`aliases.csv`): regional and everyday names that point to a food (pecel lele, penyetan, cilok, seblak, es teh, ...). Used by search and by photo matching.
- [ ] **Household portions per food** (`portions.csv`): food, unit (centong, potong, mangkuk, gelas, bungkus, sdm) and grams. Lets you log "2 potong tempe", and gives better photo estimates than the per-kind numbers in `weights.py`.
- [ ] **Foods TKPI doesn't have** (oats, whey, avocado, ...): add them from USDA FoodData Central (public domain) with a source tag, only when the miss log asks for them.
- [ ] Put a short list of your frequent foods and recipes in the Gemini prompt, so it uses names the app already knows.
- [ ] **Measure:** run `eval_photos.py` before and after, and add 10 more eval photos of your own meals.

**Done when:** over 2 weeks, at least 95% of what you log is found by the first search (according to the miss log), and photo match accuracy has been measured instead of guessed.

## Phase 4: Packaged products, labels and barcodes

- [ ] **Label scan:** take a photo of the "Informasi Nilai Gizi" panel. Gemini reads the serving size, servings per pack, energi, lemak, lemak jenuh, protein, karbohidrat, gula, serat and natrium. You check the values on a review page, which also runs the 4/4/9 calorie check from `import_data.py`. The product is saved as your own ingredient, per 100 g, with "1 sajian" and "1 bungkus" portions.
- [ ] **Barcode on ingredients:** scan a barcode to log a product you saved before.
- [ ] **Unknown barcode:** look it up in Open Food Facts (open data, ODbL licence). If it's missing or incomplete, fall back to the label scan.

**Done when:** a new product goes from first scan to logged in under 30 seconds, and logging it again takes one scan.

Note: Chrome on Android has a built-in barcode reader. iPhone Safari needs a small JavaScript library. We'll pick one when we get to this phase.

## Parking lot (after Phase 4, not now)

- Body weight log and its trend against your target
- Water tracking
- Install it as a phone app (PWA) and make it work offline
- Reminders
- Micronutrient goals in Settings, and show more nutrients (the data already has sugar, saturated fat and potassium)
- Meal planning and a shopping list
- Several users or family members
- Send new products back to Open Food Facts
- A weekly AI summary ("protein is low on weekdays")

## Decisions

- **2026-12-13:** Roadmap created. The order is fast logging, then recipes, then data, then labels. Daily use stalls on how slow logging is before anything else, and more data only helps once logging is quick. Recipes come before data because the recipe builder is also the tool for adding Indonesian dishes.
