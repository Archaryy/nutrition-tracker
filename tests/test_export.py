"""The CSV download on the Target page."""
import csv
import io

import pytest
from fastapi.testclient import TestClient

import main

client = TestClient(main.app)


def log(db, dish_id, servings, eaten_at="2026-12-13 12:30", meal="Makan Siang"):
    db.execute("INSERT INTO meal_log (eaten_at, meal_type, dish_id, servings) VALUES (?, ?, ?, ?)",
               (eaten_at, meal, dish_id, servings))
    db.commit()


def read_csv(response):
    assert response.content.startswith(b"\xef\xbb\xbf")      # BOM, so Excel reads it as UTF-8
    return list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))


def test_export_has_one_row_per_entry_with_nutrients(db, nasi_goreng):
    log(db, nasi_goreng, 1.5)
    r = client.get("/export")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert "attachment" in r.headers["content-disposition"]
    (row,) = read_csv(r)
    assert (row["tanggal"], row["jam"]) == ("2026-12-13", "12:30")
    assert (row["makanan"], row["waktu_makan"]) == ("Nasi goreng", "Makan Siang")
    assert float(row["porsi"]) == 1.5
    assert float(row["gram"]) == pytest.approx(315)
    assert float(row["kcal"]) == pytest.approx(522.6)
    assert float(row["serat_g"]) == pytest.approx(1.5)       # 300 g rice x 0.5 g per 100 g
    assert row["kalsium_mg"] == ""                            # no data: unknown, not zero


def test_export_rows_are_in_time_order(db, nasi_goreng):
    log(db, nasi_goreng, 1, "2026-12-13 19:00", "Makan Malam")
    log(db, nasi_goreng, 1, "2026-12-12 07:00", "Sarapan")
    days = [row["tanggal"] for row in read_csv(client.get("/export"))]
    assert days == ["2026-12-12", "2026-12-13"]


def test_export_of_an_empty_log_is_just_the_header(db):
    assert read_csv(client.get("/export")) == []


def test_export_needs_the_password_when_one_is_set(db, monkeypatch):
    monkeypatch.setattr(main, "APP_PASSWORD", "rahasia")
    assert client.get("/export").status_code == 401
    assert client.get("/export", auth=("", "rahasia")).status_code == 200
