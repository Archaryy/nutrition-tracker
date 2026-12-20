import os
import sqlite3
from pathlib import Path

def _load_env_file(name=".env"):
    """Read KEY=value lines from a file next to this one. Real environment variables win."""
    path = Path(__file__).with_name(name)
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env_file()

DB_FILE = os.environ.get("DB_FILE", "foodtracker.db")

# Set these two to use a Turso database in the cloud. Leave them empty to keep using the local file.
TURSO_URL = os.environ.get("TURSO_DATABASE_URL", "")
TURSO_TOKEN = os.environ.get("TURSO_AUTH_TOKEN", "")


class Row(tuple):
    """A result row you can read by position (row[0]) or by column name (row["kcal"]), like sqlite3.Row."""

    def __new__(cls, names, values):
        row = super().__new__(cls, values)
        row._names = tuple(names)
        return row

    def __getitem__(self, key):
        if isinstance(key, str):
            try:
                return tuple.__getitem__(self, self._names.index(key))
            except ValueError:
                raise IndexError(f"No column named {key!r}")
        return tuple.__getitem__(self, key)

    def keys(self):
        return list(self._names)


class _Cursor:
    def __init__(self, cur):
        self._cur = cur
        # remember the id now: libsql may reuse one cursor, and the next INSERT would overwrite it
        self._lastrowid = cur.lastrowid
        self._rowcount = cur.rowcount

    def _names(self):
        return [d[0] for d in (self._cur.description or [])]

    def fetchone(self):
        r = self._cur.fetchone()
        return None if r is None else Row(self._names(), r)

    def fetchall(self):
        names = self._names()
        return [Row(names, r) for r in self._cur.fetchall()]

    def __iter__(self):
        return iter(self.fetchall())

    @property
    def lastrowid(self):
        return self._lastrowid

    @property
    def rowcount(self):
        return self._rowcount


class _TursoConnection:
    """Wraps the libsql connection so the rest of the app can stay exactly as it is."""

    def __init__(self, raw):
        self._raw = raw

    def execute(self, sql, params=()):
        return _Cursor(self._raw.execute(sql, params))

    def executemany(self, sql, rows):
        return _Cursor(self._raw.executemany(sql, rows))

    def executescript(self, script):
        self._raw.executescript(script)

    def commit(self):
        self._raw.commit()

    def rollback(self):
        self._raw.rollback()

    def close(self):
        self._raw.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.commit()
        else:
            self.rollback()
        return False


def get_connection():
    if TURSO_URL:
        import libsql
        conn = _TursoConnection(libsql.connect(TURSO_URL, auth_token=TURSO_TOKEN))
    elif os.environ.get("USE_LIBSQL_FILE"):          # local test of the wrapper, no account needed
        import libsql
        conn = _TursoConnection(libsql.connect(DB_FILE))
    else:
        conn = sqlite3.connect(DB_FILE)
        conn.row_factory = sqlite3.Row  # lets us read columns by name
    conn.execute("PRAGMA foreign_keys = ON")  # enforce links between tables
    return conn


def init_db():
    with get_connection() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS ingredients (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            kcal_per_100g REAL NOT NULL,
            protein_per_100g REAL NOT NULL,
            carbs_per_100g REAL NOT NULL,
            fat_per_100g REAL NOT NULL,
            source TEXT
        );

        CREATE TABLE IF NOT EXISTS ingredient_micros (
            ingredient_id INTEGER NOT NULL REFERENCES ingredients(id) ON DELETE CASCADE,
            nutrient TEXT NOT NULL,
            per_100g REAL NOT NULL,
            imputed INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (ingredient_id, nutrient)
        );
        
        CREATE TABLE IF NOT EXISTS profile (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            sex TEXT NOT NULL CHECK (sex IN ('m', 'f')),
            age INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS dishes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            serving_label TEXT NOT NULL DEFAULT '1 porsi',
            notes TEXT
        );

        CREATE TABLE IF NOT EXISTS dish_ingredients (
            dish_id INTEGER NOT NULL REFERENCES dishes(id) ON DELETE CASCADE,
            ingredient_id INTEGER NOT NULL REFERENCES ingredients(id),
            grams REAL NOT NULL,
            PRIMARY KEY (dish_id, ingredient_id)
        );
        CREATE TABLE IF NOT EXISTS photo_feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            seen_key TEXT NOT NULL,
            food_id TEXT NOT NULL,
            food_name TEXT NOT NULL,
            grams REAL NOT NULL,
            created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
        );

        CREATE TABLE IF NOT EXISTS meal_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            eaten_at TEXT NOT NULL,
            meal_type TEXT,
            dish_id INTEGER NOT NULL REFERENCES dishes(id),
            servings REAL NOT NULL DEFAULT 1,
            note TEXT
        );

        CREATE TABLE IF NOT EXISTS targets (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            kcal REAL NOT NULL,
            protein REAL NOT NULL,
            carbs REAL NOT NULL,
            fat REAL NOT NULL
        );
        """)

def dish_totals(conn):
    """Calories and macros for ONE serving of every dish."""
    return conn.execute("""
        SELECT d.name,
               d.serving_label,
               ROUND(SUM(i.kcal_per_100g    * di.grams / 100.0), 1) AS kcal,
               ROUND(SUM(i.protein_per_100g * di.grams / 100.0), 1) AS protein,
               ROUND(SUM(i.carbs_per_100g   * di.grams / 100.0), 1) AS carbs,
               ROUND(SUM(i.fat_per_100g     * di.grams / 100.0), 1) AS fat
        FROM dishes d
        JOIN dish_ingredients di ON di.dish_id = d.id
        JOIN ingredients i ON i.id = di.ingredient_id
        GROUP BY d.id
        ORDER BY d.name
    """).fetchall()

if __name__ == "__main__":
    init_db()
    print("Database ready:", DB_FILE)