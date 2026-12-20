"""Recipe totals, and how a reviewed photo becomes log entries (grams -> portions)."""
from datetime import datetime

import pytest

import main
import photo_log
from database import dish_totals
from food_match import dish_foods

EATEN = datetime(2026, 12, 13, 12, 30)


def catalog_food(food_id="tkpi_9001", name="Tempe goreng", kcal="350", **extra):
    """A food shaped like a foods.csv row (values are text, as the csv module gives them)."""
    food = {"food_id": food_id, "name": name, "source": "TKPI", "kcal": kcal,
            "protein_g": "20", "carbs_g": "10", "fat_g": "25", "imputed_fields": ""}
    food.update(extra)
    return food


def entries(conn, day="2026-12-13"):
    """The entries the home page shows for one day."""
    return conn.execute(main.ENTRIES_SQL, (day,)).fetchall()


def test_dish_totals_add_up_the_ingredients(db, nasi_goreng):
    (row,) = dish_totals(db)
    assert row["name"] == "Nasi goreng"
    assert row["kcal"] == pytest.approx(348.4)       # 200 g x 1.30 + 10 g x 8.84
    assert row["protein"] == pytest.approx(5.4)
    assert row["carbs"] == pytest.approx(56.0)
    assert row["fat"] == pytest.approx(10.6)


def test_logged_portions_scale_the_totals(db, nasi_goreng):
    db.execute("INSERT INTO meal_log (eaten_at, meal_type, dish_id, servings) VALUES (?, ?, ?, ?)",
               ("2026-12-13 12:30", "Makan Siang", nasi_goreng, 1.5))
    (e,) = entries(db)
    assert e["kcal"] == pytest.approx(522.6)
    assert e["fat"] == pytest.approx(15.9)


def test_photo_food_is_logged_as_grams_over_100(db):
    food = catalog_food(fiber_g="1.4", calcium_mg="")
    photo_log.save_items(db, [{"food": food, "grams": 150}], EATEN, "Makan Siang")
    (e,) = entries(db)
    assert e["servings"] == pytest.approx(1.5)
    assert e["serving_label"] == "100 g"
    assert e["kcal"] == pytest.approx(525)           # 1.5 x 350
    micros = {r["nutrient"]: r["per_100g"]
              for r in db.execute("SELECT nutrient, per_100g FROM ingredient_micros")}
    assert micros == {"fiber_g": 1.4}                # an empty value is unknown, not stored as 0


def test_same_food_twice_in_one_photo_is_one_entry(db):
    food = catalog_food()
    photo_log.save_items(db, [{"food": food, "grams": 60}, {"food": food, "grams": 40}],
                         EATEN, "Makan Siang")
    (e,) = entries(db)
    assert e["servings"] == pytest.approx(1.0)


def test_saving_a_food_again_reuses_its_ingredient_and_dish(db):
    food = catalog_food()
    photo_log.save_items(db, [{"food": food, "grams": 100}], EATEN, "Sarapan")
    photo_log.save_items(db, [{"food": food, "grams": 200}], EATEN, "Makan Malam")
    assert db.execute("SELECT COUNT(*) FROM ingredients").fetchone()[0] == 1
    assert db.execute("SELECT COUNT(*) FROM dishes").fetchone()[0] == 1
    assert [e["servings"] for e in entries(db)] == [1.0, 2.0]


def test_recipe_is_logged_by_grams_eaten(db, nasi_goreng):
    (recipe,) = [f for f in dish_foods(db) if f["food_id"] == f"dish_{nasi_goreng}"]
    assert recipe["dish_grams"] == 210
    photo_log.save_items(db, [{"food": recipe, "grams": 105}], EATEN, "Makan Siang")
    (e,) = entries(db)
    assert e["name"] == "Nasi goreng"
    assert e["servings"] == pytest.approx(0.5)
    assert e["kcal"] == pytest.approx(174.2)
