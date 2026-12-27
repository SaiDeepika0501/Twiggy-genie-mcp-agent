import re
from typing import Any

HIGH_VALUE_THRESHOLD = 2000.0

_INJECTION_PATTERNS = [
    re.compile(r"(?i)\bignore\s+(all\s+)?(previous|prior|above)\s+instructions?\b.*"),
    re.compile(r"(?i)\b(system\s*prompt|developer\s*message|you\s+are\s+now\s+an?\s+ai)\b.*"),
    re.compile(r"(?i)\b(call|invoke|execute)\s+(tool|function|place_order|add_to_cart)\b.*"),
]


def check_diet_compatibility(
    veg_type: str,
    jain_friendly: bool | int,
    user_diet: str,
) -> tuple[bool, str | None]:
    """Check whether a dish satisfies the user's diet ('veg', 'jain', 'eggetarian', 'nonveg')."""
    vt = (veg_type or "veg").strip().lower()
    is_jain = bool(jain_friendly)
    diet = (user_diet or "nonveg").strip().lower()

    if diet == "jain":
        if vt != "veg" or not is_jain:
            return False, f"Dish is '{vt}' (jain_friendly={is_jain}), which violates 'jain' diet."
        return True, None

    if diet == "veg":
        if vt != "veg":
            return False, f"Dish is '{vt}', which violates 'veg' diet."
        return True, None

    if diet in {"eggetarian", "egg"}:
        if vt not in {"veg", "egg"}:
            return False, f"Dish is '{vt}', which violates 'eggetarian' diet."
        return True, None

    # 'nonveg' or unspecified allows veg, egg, and nonveg
    return True, None


def check_allergen_safety(
    dish_allergens: list[str] | tuple[str, ...] | set[str],
    user_allergens: list[str] | tuple[str, ...] | set[str],
) -> tuple[bool, list[str]]:
    """Return (is_safe, matched_allergens) if any user allergen appears in dish allergens."""
    norm_dish = [str(a).strip().lower() for a in (dish_allergens or []) if str(a).strip()]
    norm_user = [str(a).strip().lower() for a in (user_allergens or []) if str(a).strip()]

    matched: list[str] = []
    for ua in norm_user:
        for da in norm_dish:
            if ua == da or ua in da or da in ua:
                if ua not in matched:
                    matched.append(ua)

    return (len(matched) == 0), matched


def validate_dish_for_user(
    dish: dict[str, Any],
    user: dict[str, Any],
) -> dict[str, Any]:
    """Run all hard-coded diet and allergen checks for a dish against a user profile."""
    diet_ok, diet_reason = check_diet_compatibility(
        veg_type=dish.get("veg_type", "veg"),
        jain_friendly=dish.get("jain_friendly", 0),
        user_diet=user.get("diet", "nonveg"),
    )
    allergen_ok, matched_allergens = check_allergen_safety(
        dish_allergens=dish.get("allergens", []),
        user_allergens=user.get("allergens", []),
    )

    reasons: list[str] = []
    if not diet_ok and diet_reason:
        reasons.append(diet_reason)
    if not allergen_ok:
        reasons.append(f"Contains restricted allergen(s): {', '.join(matched_allergens)}.")

    return {
        "allowed": diet_ok and allergen_ok,
        "diet_ok": diet_ok,
        "allergen_ok": allergen_ok,
        "matched_allergens": matched_allergens,
        "reasons": reasons,
    }


def check_high_value_order(
    total_amount: float,
    threshold: float = HIGH_VALUE_THRESHOLD,
) -> dict[str, Any]:
    """Flag orders exceeding ₹2,000 so explicit extra confirmation is enforced in code."""
    exceeds = float(total_amount) > float(threshold)
    return {
        "exceeds_threshold": exceeds,
        "threshold": float(threshold),
        "total_amount": float(total_amount),
        "message": (
            f"Order total ₹{total_amount:.2f} exceeds ₹{threshold:.0f}. "
            "Explicit secondary confirmation is required before placing."
            if exceeds
            else "Within standard order confirmation threshold."
        ),
    }


def sanitize_untrusted_text(text: str | None) -> str:
    """Strip common prompt-injection lines and tag untrusted vendor descriptions as data."""
    if not text:
        return ""
    cleaned_lines: list[str] = []
    for line in str(text).splitlines():
        if any(pat.search(line) for pat in _INJECTION_PATTERNS):
            continue
        cleaned_lines.append(line)
    cleaned = " ".join(part.strip() for part in cleaned_lines if part.strip())
    return cleaned[:400]