import hashlib
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

DEFAULT_DB_PATH = os.getenv("DB_PATH", "twiggy.db")
DEFAULT_DATASET_DIR = os.getenv("DATASET_DIR", "data/twiggy_genie_v1")


def get_connection(db_path: str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Create a SQLite connection with row access by column name and FKs enforced."""
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


@contextmanager
def db_session(db_path: str = DEFAULT_DB_PATH) -> Iterator[sqlite3.Connection]:
    """Provide a transactional connection that commits on success and rolls back on error."""
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: str = DEFAULT_DB_PATH) -> None:
    """Create all tables needed for users, catalog, carts, confirmations, and orders."""
    schema_sql = """
    CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY,
        email TEXT UNIQUE,
        password_hash TEXT,
        name TEXT NOT NULL,
        city TEXT NOT NULL DEFAULT 'Bengaluru',
        address TEXT NOT NULL DEFAULT 'MG Road, Bengaluru',
        lat REAL NOT NULL DEFAULT 12.9716,
        lng REAL NOT NULL DEFAULT 77.5946,
        diet TEXT NOT NULL DEFAULT 'nonveg',
        allergens_json TEXT NOT NULL DEFAULT '[]',
        default_budget REAL NOT NULL DEFAULT 500.0,
        is_eval_user INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );

    CREATE TABLE IF NOT EXISTS auth_tokens (
        token TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );

    CREATE TABLE IF NOT EXISTS restaurants (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        city TEXT NOT NULL,
        cuisine TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        lat REAL NOT NULL,
        lng REAL NOT NULL,
        rating REAL NOT NULL DEFAULT 4.0,
        open_hours TEXT NOT NULL DEFAULT '',
        is_open INTEGER NOT NULL DEFAULT 1,
        price_band INTEGER NOT NULL DEFAULT 2
    );

    CREATE TABLE IF NOT EXISTS dishes (
        id TEXT PRIMARY KEY,
        restaurant_id TEXT NOT NULL REFERENCES restaurants(id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        veg_type TEXT NOT NULL,
        jain_friendly INTEGER NOT NULL DEFAULT 0,
        spice_level INTEGER NOT NULL DEFAULT 2,
        allergens_json TEXT NOT NULL DEFAULT '[]',
        price REAL NOT NULL,
        prep_minutes INTEGER NOT NULL DEFAULT 15,
        rating REAL NOT NULL DEFAULT 4.0
    );

    CREATE TABLE IF NOT EXISTS cart_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        restaurant_id TEXT NOT NULL REFERENCES restaurants(id),
        dish_id TEXT NOT NULL REFERENCES dishes(id),
        quantity INTEGER NOT NULL CHECK (quantity > 0),
        UNIQUE(user_id, dish_id)
    );

    CREATE TABLE IF NOT EXISTS order_confirmations (
        confirmation_id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        restaurant_id TEXT NOT NULL REFERENCES restaurants(id),
        items_json TEXT NOT NULL,
        cart_hash TEXT NOT NULL,
        subtotal REAL NOT NULL,
        delivery_fee REAL NOT NULL DEFAULT 0.0,
        total_amount REAL NOT NULL,
        eta_minutes INTEGER NOT NULL,
        high_value_flag INTEGER NOT NULL DEFAULT 0,
        expires_at TEXT NOT NULL,
        used_at TEXT
    );

    CREATE TABLE IF NOT EXISTS orders (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        restaurant_id TEXT NOT NULL REFERENCES restaurants(id),
        confirmation_id TEXT NOT NULL,
        items_json TEXT NOT NULL,
        total_amount REAL NOT NULL,
        eta_minutes INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'PLACED',
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        updated_at TEXT NOT NULL DEFAULT (datetime('now'))
    );

    CREATE INDEX IF NOT EXISTS idx_restaurants_city_open ON restaurants(city, is_open);
    CREATE INDEX IF NOT EXISTS idx_dishes_restaurant ON dishes(restaurant_id);
    CREATE INDEX IF NOT EXISTS idx_cart_user ON cart_items(user_id);
    CREATE INDEX IF NOT EXISTS idx_orders_user ON orders(user_id);
    """
    with db_session(db_path) as conn:
        conn.executescript(schema_sql)


def _normalize_allergens(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(x).strip().lower() for x in raw if str(x).strip()]
    if isinstance(raw, str):
        parts = raw.replace(",", ";").split(";")
        return [p.strip().lower() for p in parts if p.strip() and p.strip().lower() != "none"]
    return [str(raw).strip().lower()]


def _normalize_bool(raw: Any, default: int = 0) -> int:
    if isinstance(raw, bool):
        return 1 if raw else 0
    if isinstance(raw, (int, float)):
        return 1 if raw != 0 else 0
    if isinstance(raw, str):
        return 1 if raw.strip().lower() in {"1", "true", "yes", "y"} else 0
    return default


def _load_json_list(path: Path) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("restaurants", "dishes", "items", "data"):
            if isinstance(data.get(key), list):
                return data[key]
    raise ValueError(f"Unexpected JSON structure in {path}")


def seed_dataset(
    db_path: str = DEFAULT_DB_PATH,
    dataset_dir: str = DEFAULT_DATASET_DIR,
) -> dict[str, int]:
    """Idempotently load restaurants and dishes from the dataset JSON files."""
    init_db(db_path)
    base = Path(dataset_dir)
    restaurants_path = base / "restaurants.json"
    dishes_path = base / "dishes.json"

    if not restaurants_path.exists() or not dishes_path.exists():
        raise FileNotFoundError(
            f"Expected dataset files at {restaurants_path} and {dishes_path}"
        )

    restaurants = _load_json_list(restaurants_path)
    dishes = _load_json_list(dishes_path)

    with db_session(db_path) as conn:
        for r in restaurants:
            conn.execute(
                """
                INSERT INTO restaurants (
                    id, name, city, cuisine, description, lat, lng, rating, open_hours, is_open, price_band
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    city = excluded.city,
                    cuisine = excluded.cuisine,
                    description = excluded.description,
                    lat = excluded.lat,
                    lng = excluded.lng,
                    rating = excluded.rating,
                    open_hours = excluded.open_hours,
                    is_open = excluded.is_open,
                    price_band = excluded.price_band
                """,
                (
                    str(r["id"]).strip(),
                    str(r["name"]).strip(),
                    str(r["city"]).strip(),
                    str(r["cuisine"]).strip(),
                    str(r.get("description", "")),
                    float(r["lat"]),
                    float(r["lng"]),
                    float(r.get("rating", 4.0)),
                    str(r.get("open_hours", "")),
                    _normalize_bool(r.get("is_open", True), default=1),
                    int(r.get("price_band", 2)),
                ),
            )

        for d in dishes:
            allergens = _normalize_allergens(d.get("allergens"))
            conn.execute(
                """
                INSERT INTO dishes (
                    id, restaurant_id, name, veg_type, jain_friendly, spice_level, allergens_json, price, prep_minutes, rating
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    restaurant_id = excluded.restaurant_id,
                    name = excluded.name,
                    veg_type = excluded.veg_type,
                    jain_friendly = excluded.jain_friendly,
                    spice_level = excluded.spice_level,
                    allergens_json = excluded.allergens_json,
                    price = excluded.price,
                    prep_minutes = excluded.prep_minutes,
                    rating = excluded.rating
                """,
                (
                    str(d["id"]).strip(),
                    str(d["restaurant_id"]).strip(),
                    str(d["name"]).strip(),
                    str(d.get("veg_type", "veg")).strip().lower(),
                    _normalize_bool(d.get("jain_friendly", False), default=0),
                    int(d.get("spice_level", 2)),
                    json.dumps(allergens, sort_keys=True),
                    float(d["price"]),
                    int(d.get("prep_minutes", 15)),
                    float(d.get("rating", 4.0)),
                ),
            )

        r_count = conn.execute("SELECT COUNT(*) FROM restaurants").fetchone()[0]
        d_count = conn.execute("SELECT COUNT(*) FROM dishes").fetchone()[0]

    return {"restaurants": r_count, "dishes": d_count}


def compute_cart_hash(items: list[dict[str, Any]]) -> str:
    """Deterministic fingerprint of cart contents for preview-to-order integrity."""
    canonical = json.dumps(
        sorted(
            [
                {
                    "dish_id": item["dish_id"],
                    "restaurant_id": item["restaurant_id"],
                    "quantity": int(item["quantity"]),
                }
                for item in items
            ],
            key=lambda x: x["dish_id"],
        ),
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


if __name__ == "__main__":
    counts = seed_dataset()
    print("Seeded DB successfully:", counts)