"""Test setup.

This file runs before any app module is imported. It blanks the Turso and password settings,
so the tests can never reach your online database, even when .env has its settings
(database.py only fills in values from .env that are not set yet).
"""
import os

import pytest

os.environ["TURSO_DATABASE_URL"] = ""
os.environ["TURSO_AUTH_TOKEN"] = ""
os.environ["APP_PASSWORD"] = ""
os.environ.pop("USE_LIBSQL_FILE", None)
os.environ["DB_FILE"] = ":memory:"      # main.py sets up a database when imported; keep it throwaway

import database  # noqa: E402  (must come after the settings above)


@pytest.fixture
def db(tmp_path, monkeypatch):
    """A fresh, empty local database file for one test. Gives an open connection to it;
    the app's own code opens its own connections to the same file."""
    assert not database.TURSO_URL, "tests must never use Turso"
    monkeypatch.setattr(database, "DB_FILE", str(tmp_path / "test.db"))
    database.init_db()
    conn = database.get_connection()
    yield conn
    conn.close()


@pytest.fixture
def add_ingredient(db):
    """add_ingredient(name, kcal, protein, carbs, fat, micros={'fiber_g': 0.5}) -> id. Per 100 g."""
    def add(name, kcal, protein=0.0, carbs=0.0, fat=0.0, micros=None, source=None):
        cur = db.execute(
            "INSERT INTO ingredients (name, kcal_per_100g, protein_per_100g, carbs_per_100g, "
            "fat_per_100g, source) VALUES (?, ?, ?, ?, ?, ?)",
            (name, kcal, protein, carbs, fat, source))
        for nutrient, per_100g in (micros or {}).items():
            db.execute("INSERT INTO ingredient_micros (ingredient_id, nutrient, per_100g) "
                       "VALUES (?, ?, ?)", (cur.lastrowid, nutrient, per_100g))
        db.commit()
        return cur.lastrowid
    return add


@pytest.fixture
def add_dish(db):
    """add_dish(name, [(ingredient_id, grams), ...]) -> dish id."""
    def add(name, items, serving_label="1 piring"):
        cur = db.execute("INSERT INTO dishes (name, serving_label) VALUES (?, ?)",
                         (name, serving_label))
        for ingredient_id, grams in items:
            db.execute("INSERT INTO dish_ingredients (dish_id, ingredient_id, grams) "
                       "VALUES (?, ?, ?)", (cur.lastrowid, ingredient_id, grams))
        db.commit()
        return cur.lastrowid
    return add


@pytest.fixture
def nasi_goreng(add_ingredient, add_dish):
    """A small recipe: 200 g rice + 10 g oil = 210 g, 348.4 kcal per portion."""
    nasi = add_ingredient("Nasi putih", 130, 2.7, 28.0, 0.3, micros={"fiber_g": 0.5})
    minyak = add_ingredient("Minyak goreng", 884, 0, 0, 100)
    return add_dish("Nasi goreng", [(nasi, 200), (minyak, 10)])
