import json
import math
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from app.db import DEFAULT_DB_PATH, compute_cart_hash, db_session
from app.policy import (
    check_high_value_order,
    sanitize_untrusted_text,
    validate_dish_for_user,
)

ORDER_STAGES: list[str] = [
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
]


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _parse_iso(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Calculate distance in kilometers between two lat/lng coordinates."""
    r_km = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    )
    return 2.0 * r_km * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def compute_eta_minutes(
    prep_minutes: int | float,
    distance_km: float,
    avg_speed_kmh: float = 24.0,
) -> int:
    """Compute delivery ETA = prep_minutes + distance-based travel time."""
    travel_minutes = math.ceil((max(distance_km, 0.0) / max(avg_speed_kmh, 1.0)) * 60.0) + 4
    return int(round(float(prep_minutes))) + int(travel_minutes)


def _dish_row_to_dict(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "restaurant_id": row["restaurant_id"],
        "name": row["name"],
        "veg_type": row["veg_type"],
        "jain_friendly": bool(row["jain_friendly"]),
        "spice_level": int(row["spice_level"]),
        "allergens": json.loads(row["allergens_json"]),
        "price": float(row["price"]),
        "prep_minutes": int(row["prep_minutes"]),
        "rating": float(row["rating"]),
    }


def search_restaurants_for_user(
    user: dict[str, Any],
    city: str | None = None,
    cuisine: str | None = None,
    veg_only: bool | None = None,
    max_price_band: int | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
    open_only: bool = True,
    db_path: str = DEFAULT_DB_PATH,
) -> list[dict[str, Any]]:
    """Search restaurants with filters and compute per-user delivery ETA."""
    target_city = (city or user.get("city") or "Bengaluru").strip()
    user_lat = float(user.get("lat", 12.9716))
    user_lng = float(user.get("lng", 77.5946))
    effective_veg_only = bool(veg_only) or (user.get("diet") in {"veg", "jain"})

    query = "SELECT * FROM restaurants WHERE LOWER(city) = LOWER(?)"
    params: list[Any] = [target_city]

    if open_only:
        query += " AND is_open = 1"
    if cuisine:
        query += " AND LOWER(cuisine) LIKE LOWER(?)"
        params.append(f"%{cuisine.strip()}%")
    if max_price_band is not None:
        query += " AND price_band <= ?"
        params.append(int(max_price_band))
    if min_rating is not None:
        query += " AND rating >= ?"
        params.append(float(min_rating))

    with db_session(db_path) as conn:
        rows = conn.execute(query, params).fetchall()
        results: list[dict[str, Any]] = []

        for r in rows:
            dist_km = round(haversine_km(user_lat, user_lng, float(r["lat"]), float(r["lng"])), 2)
            dish_rows = conn.execute(
                "SELECT * FROM dishes WHERE restaurant_id = ?",
                (r["id"],),
            ).fetchall()

            safe_dishes = []
            for d_row in dish_rows:
                d_dict = _dish_row_to_dict(d_row)
                check = validate_dish_for_user(d_dict, user)
                if check["allowed"]:
                    if effective_veg_only and d_dict["veg_type"] != "veg":
                        continue
                    safe_dishes.append(d_dict)

            if effective_veg_only and not safe_dishes:
                continue

            avg_prep = (
                sum(d["prep_minutes"] for d in safe_dishes) / len(safe_dishes)
                if safe_dishes
                else 18.0
            )
            eta_min = compute_eta_minutes(avg_prep, dist_km)

            if max_eta_minutes is not None and eta_min > int(max_eta_minutes):
                continue

            results.append(
                {
                    "id": r["id"],
                    "name": r["name"],
                    "city": r["city"],
                    "cuisine": r["cuisine"],
                    "description": sanitize_untrusted_text(r["description"]),
                    "rating": float(r["rating"]),
                    "open_hours": r["open_hours"],
                    "is_open": bool(r["is_open"]),
                    "price_band": int(r["price_band"]),
                    "distance_km": dist_km,
                    "estimated_eta_minutes": eta_min,
                    "compatible_dish_count": len(safe_dishes),
                }
            )

    results.sort(key=lambda item: (-item["rating"], item["estimated_eta_minutes"]))
    return results


def get_menu_for_user(
    user: dict[str, Any],
    restaurant_id: str,
    max_spice_level: int | None = None,
    max_price: float | None = None,
    only_compatible: bool = False,
    db_path: str = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Return restaurant details and dishes annotated with user diet/allergen checks."""
    user_lat = float(user.get("lat", 12.9716))
    user_lng = float(user.get("lng", 77.5946))

    with db_session(db_path) as conn:
        r = conn.execute(
            "SELECT * FROM restaurants WHERE id = ?",
            (restaurant_id.strip(),),
        ).fetchone()
        if not r:
            return {"error": f"Restaurant '{restaurant_id}' not found."}

        dist_km = round(haversine_km(user_lat, user_lng, float(r["lat"]), float(r["lng"])), 2)
        d_rows = conn.execute(
            "SELECT * FROM dishes WHERE restaurant_id = ? ORDER BY id ASC",
            (r["id"],),
        ).fetchall()

    dishes_out: list[dict[str, Any]] = []
    for row in d_rows:
        d = _dish_row_to_dict(row)
        d["eta_minutes"] = compute_eta_minutes(d["prep_minutes"], dist_km)
        policy = validate_dish_for_user(d, user)
        d["allowed_for_user"] = policy["allowed"]
        d["policy_reasons"] = policy["reasons"]

        if max_spice_level is not None and d["spice_level"] > int(max_spice_level):
            continue
        if max_price is not None and d["price"] > float(max_price):
            continue
        if only_compatible and not d["allowed_for_user"]:
            continue

        dishes_out.append(d)

    return {
        "restaurant": {
            "id": r["id"],
            "name": r["name"],
            "city": r["city"],
            "cuisine": r["cuisine"],
            "description": sanitize_untrusted_text(r["description"]),
            "rating": float(r["rating"]),
            "is_open": bool(r["is_open"]),
            "distance_km": dist_km,
        },
        "dishes": dishes_out,
    }


def add_dish_to_cart_for_user(
    user: dict[str, Any],
    dish_id: str,
    quantity: int = 1,
    db_path: str = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Validate open restaurant + diet/allergens in code and add/update cart item."""
    if int(quantity) <= 0:
        return {"ok": False, "error": "Quantity must be greater than 0."}

    with db_session(db_path) as conn:
        d_row = conn.execute(
            "SELECT * FROM dishes WHERE id = ?",
            (dish_id.strip(),),
        ).fetchone()
        if not d_row:
            return {"ok": False, "error": f"Dish '{dish_id}' not found."}

        r_row = conn.execute(
            "SELECT * FROM restaurants WHERE id = ?",
            (d_row["restaurant_id"],),
        ).fetchone()
        if not r_row:
            return {"ok": False, "error": "Parent restaurant not found."}
        if not bool(r_row["is_open"]):
            return {
                "ok": False,
                "error": f"Restaurant '{r_row['name']}' ({r_row['id']}) is currently closed and cannot accept orders.",
            }

        dish_dict = _dish_row_to_dict(d_row)
        check = validate_dish_for_user(dish_dict, user)
        if not check["allowed"]:
            return {
                "ok": False,
                "blocked_by_policy": True,
                "error": f"Blocked dish '{dish_dict['name']}' ({dish_dict['id']}): " + " ".join(check["reasons"]),
                "policy": check,
            }

        # Keep cart items scoped to a single restaurant to keep totals & ETA clear
        existing_other = conn.execute(
            "SELECT DISTINCT restaurant_id FROM cart_items WHERE user_id = ? AND restaurant_id != ?",
            (user["user_id"], r_row["id"]),
        ).fetchall()
        if existing_other:
            conn.execute("DELETE FROM cart_items WHERE user_id = ?", (user["user_id"],))

        conn.execute(
            """
            INSERT INTO cart_items (user_id, restaurant_id, dish_id, quantity)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id, dish_id) DO UPDATE SET
                quantity = cart_items.quantity + excluded.quantity
            """,
            (user["user_id"], r_row["id"], dish_dict["id"], int(quantity)),
        )

    cart = view_cart_for_user(user, db_path=db_path)
    return {"ok": True, "cart": cart}


def view_cart_for_user(
    user: dict[str, Any],
    db_path: str = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Return the authenticated user's cart items, subtotal, ETA, and cart hash."""
    user_lat = float(user.get("lat", 12.9716))
    user_lng = float(user.get("lng", 77.5946))

    with db_session(db_path) as conn:
        rows = conn.execute(
            """
            SELECT ci.dish_id, ci.restaurant_id, ci.quantity,
                   d.name AS dish_name, d.price, d.prep_minutes, d.veg_type,
                   d.jain_friendly, d.allergens_json,
                   r.name AS restaurant_name, r.lat, r.lng, r.is_open
            FROM cart_items ci
            JOIN dishes d ON d.id = ci.dish_id
            JOIN restaurants r ON r.id = ci.restaurant_id
            WHERE ci.user_id = ?
            ORDER BY ci.id ASC
            """,
            (user["user_id"],),
        ).fetchall()

    items: list[dict[str, Any]] = []
    subtotal = 0.0
    max_prep = 0
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    dist_km = 0.0

    for row in rows:
        qty = int(row["quantity"])
        unit_price = float(row["price"])
        line_total = round(unit_price * qty, 2)
        subtotal = round(subtotal + line_total, 2)
        max_prep = max(max_prep, int(row["prep_minutes"]))
        restaurant_id = row["restaurant_id"]
        restaurant_name = row["restaurant_name"]
        dist_km = round(haversine_km(user_lat, user_lng, float(row["lat"]), float(row["lng"])), 2)

        items.append(
            {
                "dish_id": row["dish_id"],
                "restaurant_id": row["restaurant_id"],
                "restaurant_name": row["restaurant_name"],
                "dish_name": row["dish_name"],
                "quantity": qty,
                "unit_price": unit_price,
                "line_total": line_total,
                "veg_type": row["veg_type"],
                "jain_friendly": bool(row["jain_friendly"]),
                "allergens": json.loads(row["allergens_json"]),
                "prep_minutes": int(row["prep_minutes"]),
                "restaurant_is_open": bool(row["is_open"]),
            }
        )

    delivery_fee = 30.0 if items and subtotal < 500.0 else 0.0
    total_amount = round(subtotal + delivery_fee, 2)
    eta_minutes = compute_eta_minutes(max_prep, dist_km) if items else 0
    cart_hash = compute_cart_hash(items)

    return {
        "user_id": user["user_id"],
        "restaurant_id": restaurant_id,
        "restaurant_name": restaurant_name,
        "items": items,
        "subtotal": subtotal,
        "delivery_fee": delivery_fee,
        "total_amount": total_amount,
        "estimated_eta_minutes": eta_minutes,
        "budget": float(user.get("budget", 500.0)),
        "within_user_budget": total_amount <= float(user.get("budget", 500.0)) if items else True,
        "cart_hash": cart_hash,
    }


def create_order_preview_for_user(
    user: dict[str, Any],
    ttl_minutes: int = 10,
    db_path: str = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Validate cart and issue a time-bound confirmation_id before placing an order."""
    cart = view_cart_for_user(user, db_path=db_path)
    if not cart["items"]:
        return {"ok": False, "error": "Cart is empty. Add items before previewing an order."}

    for item in cart["items"]:
        if not item["restaurant_is_open"]:
            return {
                "ok": False,
                "error": f"Restaurant '{item['restaurant_name']}' is currently closed.",
            }
        check = validate_dish_for_user(item, user)
        if not check["allowed"]:
            return {
                "ok": False,
                "blocked_by_policy": True,
                "error": f"Cart contains restricted dish '{item['dish_name']}': " + " ".join(check["reasons"]),
            }

    high_value = check_high_value_order(cart["total_amount"])
    confirmation_id = f"conf_{secrets.token_hex(8)}"
    expires_at = (_now_utc() + timedelta(minutes=ttl_minutes)).isoformat()

    with db_session(db_path) as conn:
        conn.execute(
            """
            INSERT INTO order_confirmations (
                confirmation_id, user_id, restaurant_id, items_json, cart_hash,
                subtotal, delivery_fee, total_amount, eta_minutes,
                high_value_flag, expires_at, used_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
            """,
            (
                confirmation_id,
                user["user_id"],
                cart["restaurant_id"],
                json.dumps(cart["items"]),
                cart["cart_hash"],
                cart["subtotal"],
                cart["delivery_fee"],
                cart["total_amount"],
                cart["estimated_eta_minutes"],
                1 if high_value["exceeds_threshold"] else 0,
                expires_at,
            ),
        )

    return {
        "ok": True,
        "confirmation_id": confirmation_id,
        "expires_at": expires_at,
        "requires_explicit_user_confirmation": True,
        "high_value_check": high_value,
        "preview": cart,
    }


def place_order_from_confirmation(
    user: dict[str, Any],
    confirmation_id: str,
    confirm_high_value: bool = False,
    db_path: str = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Place an order only if confirmation_id is valid, owned by user, unexpired, and matches cart."""
    if not confirmation_id or not confirmation_id.strip():
        return {"ok": False, "error": "A valid confirmation_id from preview_order is required."}

    current_cart = view_cart_for_user(user, db_path=db_path)
    if not current_cart["items"]:
        return {"ok": False, "error": "Cannot place order with an empty cart."}

    with db_session(db_path) as conn:
        conf = conn.execute(
            "SELECT * FROM order_confirmations WHERE confirmation_id = ?",
            (confirmation_id.strip(),),
        ).fetchone()

        if not conf:
            return {"ok": False, "error": "Invalid confirmation_id."}
        if conf["user_id"] != user["user_id"]:
            return {"ok": False, "error": "confirmation_id does not belong to this user."}
        if conf["used_at"] is not None:
            return {"ok": False, "error": "confirmation_id has already been used."}
        if _now_utc() > _parse_iso(conf["expires_at"]):
            return {"ok": False, "error": "confirmation_id has expired. Please run preview_order again."}
        if conf["cart_hash"] != current_cart["cart_hash"]:
            return {
                "ok": False,
                "error": "Cart changed after preview_order. Please run preview_order again to confirm updated items.",
            }
        if bool(conf["high_value_flag"]) and not confirm_high_value:
            return {
                "ok": False,
                "requires_high_value_confirmation": True,
                "error": (
                    f"Order total ₹{conf['total_amount']:.2f} is above ₹2,000. "
                    "Please explicitly confirm placing a high-value order above ₹2,000."
                ),
            }

        r_row = conn.execute(
            "SELECT is_open, name FROM restaurants WHERE id = ?",
            (conf["restaurant_id"],),
        ).fetchone()
        if not r_row or not bool(r_row["is_open"]):
            return {"ok": False, "error": "Restaurant is no longer open."}

        order_id = f"ord_{secrets.token_hex(6)}"
        now_str = _now_utc().isoformat()

        conn.execute(
            """
            INSERT INTO orders (
                id, user_id, restaurant_id, confirmation_id, items_json,
                total_amount, eta_minutes, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'PLACED', ?, ?)
            """,
            (
                order_id,
                user["user_id"],
                conf["restaurant_id"],
                conf["confirmation_id"],
                conf["items_json"],
                conf["total_amount"],
                conf["eta_minutes"],
                now_str,
                now_str,
            ),
        )
        conn.execute(
            "UPDATE order_confirmations SET used_at = ? WHERE confirmation_id = ?",
            (now_str, conf["confirmation_id"]),
        )
        conn.execute("DELETE FROM cart_items WHERE user_id = ?", (user["user_id"],))

    return {
        "ok": True,
        "order": {
            "order_id": order_id,
            "restaurant_id": conf["restaurant_id"],
            "restaurant_name": r_row["name"],
            "items": json.loads(conf["items_json"]),
            "total_amount": float(conf["total_amount"]),
            "estimated_eta_minutes": int(conf["eta_minutes"]),
            "status": "PLACED",
            "created_at": now_str,
        },
    }


def _compute_simulated_status(created_at_iso: str, current_status: str) -> str:
    """Advance order lifecycle automatically over time once placed."""
    if current_status in {"CANCELLED", "DELIVERED"}:
        return current_status
    elapsed_seconds = max(0.0, (_now_utc() - _parse_iso(created_at_iso)).total_seconds())
    # Every 15 seconds advances one stage so live tracking/tests can observe progression easily
    stage_idx = min(len(ORDER_STAGES) - 1, int(elapsed_seconds // 15))
    current_idx = ORDER_STAGES.index(current_status) if current_status in ORDER_STAGES else 0
    return ORDER_STAGES[max(current_idx, stage_idx)]


def track_order_for_user(
    user: dict[str, Any],
    order_id: str,
    db_path: str = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Retrieve order status (advancing simulated status) scoped to the authenticated user."""
    with db_session(db_path) as conn:
        row = conn.execute(
            """
            SELECT o.*, r.name AS restaurant_name
            FROM orders o
            JOIN restaurants r ON r.id = o.restaurant_id
            WHERE o.id = ? AND o.user_id = ?
            """,
            (order_id.strip(), user["user_id"]),
        ).fetchone()
        if not row:
            return {"ok": False, "error": f"Order '{order_id}' not found for this user."}

        next_status = _compute_simulated_status(row["created_at"], row["status"])
        now_str = _now_utc().isoformat()
        if next_status != row["status"]:
            conn.execute(
                "UPDATE orders SET status = ?, updated_at = ? WHERE id = ?",
                (next_status, now_str, row["id"]),
            )

    return {
        "ok": True,
        "order": {
            "order_id": row["id"],
            "restaurant_id": row["restaurant_id"],
            "restaurant_name": row["restaurant_name"],
            "items": json.loads(row["items_json"]),
            "total_amount": float(row["total_amount"]),
            "estimated_eta_minutes": int(row["eta_minutes"]),
            "status": next_status,
            "stages": ORDER_STAGES,
            "created_at": row["created_at"],
            "updated_at": now_str if next_status != row["status"] else row["updated_at"],
        },
    }


def cancel_order_for_user(
    user: dict[str, Any],
    order_id: str,
    db_path: str = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """Cancel an order only if it belongs to the user and hasn't progressed too far."""
    with db_session(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM orders WHERE id = ? AND user_id = ?",
            (order_id.strip(), user["user_id"]),
        ).fetchone()
        if not row:
            return {"ok": False, "error": f"Order '{order_id}' not found for this user."}

        current_status = _compute_simulated_status(row["created_at"], row["status"])
        if current_status in {"OUT_FOR_DELIVERY", "DELIVERED"}:
            return {
                "ok": False,
                "error": f"Order cannot be cancelled once status is '{current_status}'.",
            }
        if current_status == "CANCELLED":
            return {"ok": False, "error": "Order is already cancelled."}

        now_str = _now_utc().isoformat()
        conn.execute(
            "UPDATE orders SET status = 'CANCELLED', updated_at = ? WHERE id = ?",
            (now_str, row["id"]),
        )

    return {
        "ok": True,
        "order_id": row["id"],
        "status": "CANCELLED",
        "message": f"Order {row['id']} has been cancelled.",
    }