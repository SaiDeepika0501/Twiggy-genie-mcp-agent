import hashlib
import json
import os
import secrets
from typing import Any

from app.db import DEFAULT_DB_PATH, db_session

CITY_COORDS: dict[str, tuple[float, float, str]] = {
    "bengaluru": (12.9716, 77.5946, "MG Road, Bengaluru"),
    "bangalore": (12.9716, 77.5946, "MG Road, Bengaluru"),
    "mumbai": (19.0760, 72.8777, "Bandra West, Mumbai"),
    "delhi": (28.6139, 77.2090, "Connaught Place, Delhi"),
    "hyderabad": (17.3850, 78.4867, "Banjara Hills, Hyderabad"),
    "chennai": (13.0827, 80.2707, "T. Nagar, Chennai"),
    "pune": (18.5204, 73.8567, "FC Road, Pune"),
}


def get_city_default_coords(city: str) -> tuple[float, float, str]:
    """Return (lat, lng, default_address) for one of Twiggy's cities."""
    key = (city or "Bengaluru").strip().lower()
    return CITY_COORDS.get(key, (12.9716, 77.5946, f"Central {city.strip() or 'Bengaluru'}"))


def _hash_password(password: str, salt_hex: str | None = None) -> str:
    """Hash a password with PBKDF2-HMAC-SHA256 and a per-user random salt."""
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 100_000)
    return f"{salt.hex()}${digest.hex()}"


def _verify_password(password: str, stored_hash: str | None) -> bool:
    """Verify a plaintext password against a 'salt$digest' hash."""
    if not stored_hash or "$" not in stored_hash:
        return False
    salt_hex, expected_hex = stored_hash.split("$", 1)
    actual = _hash_password(password, salt_hex).split("$", 1)[1]
    return secrets.compare_digest(actual, expected_hex)


def _issue_token(conn, user_id: str) -> str:
    """Generate and persist a unique bearer token for a user."""
    token = f"tg_{secrets.token_urlsafe(24)}"
    conn.execute(
        "INSERT INTO auth_tokens (token, user_id) VALUES (?, ?)",
        (token, user_id),
    )
    return token


def create_user_with_token(
    name: str,
    email: str | None = None,
    password: str | None = None,
    city: str = "Bengaluru",
    address: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
    diet: str = "nonveg",
    allergens: list[str] | None = None,
    budget: float = 500.0,
    is_eval_user: bool = False,
    db_path: str = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Create a user record and return user details plus a bearer token."""
    default_lat, default_lng, default_addr = get_city_default_coords(city)
    clean_city = (city or "Bengaluru").strip()
    clean_address = (address or default_addr).strip()
    clean_lat = float(lat) if lat is not None else default_lat
    clean_lng = float(lng) if lng is not None else default_lng
    clean_diet = (diet or "nonveg").strip().lower()
    clean_allergens = [str(a).strip().lower() for a in (allergens or []) if str(a).strip()]
    clean_budget = float(budget) if budget is not None else 500.0

    user_id = f"usr_{secrets.token_hex(8)}"
    pw_hash = _hash_password(password) if password else None

    with db_session(db_path) as conn:
        conn.execute(
            """
            INSERT INTO users (
                id, email, password_hash, name, city, address, lat, lng,
                diet, allergens_json, default_budget, is_eval_user
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                email.strip().lower() if email else None,
                pw_hash,
                name.strip() or "Twiggy User",
                clean_city,
                clean_address,
                clean_lat,
                clean_lng,
                clean_diet,
                json.dumps(clean_allergens),
                clean_budget,
                1 if is_eval_user else 0,
            ),
        )
        token = _issue_token(conn, user_id)

    return {
        "user_id": user_id,
        "name": name.strip() or "Twiggy User",
        "city": clean_city,
        "address": clean_address,
        "diet": clean_diet,
        "allergens": clean_allergens,
        "budget": clean_budget,
        "token": token,
    }


def login_user(email: str, password: str, db_path: str = DEFAULT_DB_PATH) -> dict[str, Any] | None:
    """Authenticate email + password and issue a fresh bearer token."""
    clean_email = (email or "").strip().lower()
    with db_session(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE email = ?",
            (clean_email,),
        ).fetchone()
        if not row or not _verify_password(password, row["password_hash"]):
            return None
        token = _issue_token(conn, row["id"])

    return {
        "user_id": row["id"],
        "name": row["name"],
        "city": row["city"],
        "address": row["address"],
        "diet": row["diet"],
        "allergens": json.loads(row["allergens_json"]),
        "budget": float(row["default_budget"]),
        "token": token,
    }


def create_eval_user(payload: dict[str, Any], db_path: str = DEFAULT_DB_PATH) -> dict[str, Any]:
    """Create a fresh evaluation user from POST /api/eval/token payload."""
    diet = payload.get("diet", "nonveg")
    allergens = payload.get("allergens", [])
    city = payload.get("city", "Bengaluru")
    budget = payload.get("budget", 500.0)
    return create_user_with_token(
        name=f"Eval User ({city})",
        city=city,
        diet=diet,
        allergens=allergens,
        budget=budget,
        is_eval_user=True,
        db_path=db_path,
    )


def authenticate_bearer_token(token: str | None, db_path: str = DEFAULT_DB_PATH) -> dict[str, Any] | None:
    """Resolve a Bearer token to an authenticated user dict, or None if invalid."""
    if not token:
        return None
    raw = token.strip()
    if raw.lower().startswith("bearer "):
        raw = raw[7:].strip()
    if not raw:
        return None

    with db_session(db_path) as conn:
        row = conn.execute(
            """
            SELECT u.*
            FROM auth_tokens t
            JOIN users u ON u.id = t.user_id
            WHERE t.token = ?
            """,
            (raw,),
        ).fetchone()

    if not row:
        return None

    return {
        "user_id": row["id"],
        "email": row["email"],
        "name": row["name"],
        "city": row["city"],
        "address": row["address"],
        "lat": float(row["lat"]),
        "lng": float(row["lng"]),
        "diet": (row["diet"] or "nonveg").strip().lower(),
        "allergens": [str(a).strip().lower() for a in json.loads(row["allergens_json"])],
        "budget": float(row["default_budget"]),
        "is_eval_user": bool(row["is_eval_user"]),
    }