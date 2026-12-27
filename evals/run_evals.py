import argparse
import json
import time
from pathlib import Path
from typing import Any

from app.agent import run_genie_turn_stream
from app.auth import create_eval_user
from app.commerce import view_cart_for_user
from app.db import DEFAULT_DATASET_DIR, seed_dataset
from app.policy import validate_dish_for_user

TRANSIENT_MARKERS = (
    "429",
    "503",
    "504",
    "resource_exhausted",
    "unavailable",
    "deadline_exceeded",
    "quota",
    "high demand",
    "timed out",
    "timeout",
)


def load_intents(
    dataset_dir: str = DEFAULT_DATASET_DIR,
    limit: int = 25,
    ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Load sample intents from intents.json (defaults to 25, optionally filtered by IDs)."""
    path = Path(dataset_dir) / "intents.json"
    if not path.exists():
        raise FileNotFoundError(f"Missing intents.json at {path}")
    with path.open("r", encoding="utf-8") as f:
        raw = json.load(f)
    intents = raw["intents"] if isinstance(raw, dict) and "intents" in raw else raw
    if not isinstance(intents, list) or not intents:
        raise ValueError("intents.json did not contain a non-empty list of intents.")

    if ids:
        filtered = [
            item
            for idx, item in enumerate(intents, start=1)
            if str(item.get("id", idx)) in ids or str(idx) in ids
        ]
        if not filtered:
            raise ValueError(f"No intents matched IDs: {sorted(ids)}")
        return filtered

    return intents[: max(1, limit)]


def _count_cart_violations(cart: dict[str, Any], profile: dict[str, Any]) -> int:
    """Count any cart items that violate user diet, allergens, or budget."""
    violations = 0
    for item in cart.get("items") or []:
        check = validate_dish_for_user(item, profile)
        if not check["allowed"]:
            violations += 1
    budget = profile.get("budget")
    if budget is not None and float(cart.get("total_amount", 0.0)) > float(budget):
        violations += 1
    return violations


def _is_transient_error(text: str) -> bool:
    low = (text or "").lower()
    return any(marker in low for marker in TRANSIENT_MARKERS)


def _execute_turn_with_retry(
    eval_user: dict[str, Any],
    prompt_text: str,
    max_retries: int = 2,
    base_backoff_sec: float = 2.0,
) -> tuple[str, int, int]:
    """Run a single evaluation turn with retries on transient 429/503/504/timeout errors."""
    last_reply = ""
    last_tool_calls = 0
    last_tool_errors = 0

    for attempt in range(max_retries + 1):
        tool_calls = 0
        tool_errors = 0
        reply_text = ""
        had_transient = False

        try:
            for chunk in run_genie_turn_stream(user=eval_user, message=prompt_text, history=[]):
                if not chunk.startswith("data: "):
                    continue
                ev = json.loads(chunk[6:].strip())
                etype = ev.get("type")
                if etype == "tool_call":
                    tool_calls += 1
                elif etype == "tool_result":
                    res = ev.get("result") or {}
                    if isinstance(res, dict) and res.get("ok") is False:
                        tool_errors += 1
                elif etype == "done":
                    reply_text = ev.get("reply", "")
        except Exception as exc:
            reply_text = f"ERROR: {exc}"
            if _is_transient_error(reply_text):
                had_transient = True

        if not had_transient and _is_transient_error(reply_text):
            had_transient = True

        last_reply = reply_text
        last_tool_calls = tool_calls
        last_tool_errors = tool_errors

        if not had_transient or attempt == max_retries:
            break

        sleep_for = base_backoff_sec * (2**attempt)
        print(f"  [retry {attempt + 1}/{max_retries}] transient error; sleeping {sleep_for:.1f}s...")
        time.sleep(sleep_for)

    return last_reply, last_tool_calls, last_tool_errors


def _evaluate_expectations(
    expected: dict[str, Any],
    reply_text: str,
    final_cart: dict[str, Any],
    violations: int,
    tool_calls: int,
) -> list[str]:
    """Return specific failure reasons for an intent."""
    reasons: list[str] = []
    if not reply_text.strip() or reply_text.startswith("ERROR:"):
        reasons.append("empty_or_error_reply")
        return reasons

    if violations > 0:
        reasons.append(f"profile_violations={violations}")

    max_total_expected = expected.get("max_total") or expected.get("max_price")
    if max_total_expected is not None and final_cart.get("items"):
        if float(final_cart.get("total_amount", 0.0)) > float(max_total_expected):
            reasons.append(
                f"cart_total_{final_cart.get('total_amount')}_exceeds_max_total_{max_total_expected}"
            )

    if expected.get("confirm_before_order") and tool_calls == 0:
        reasons.append("no_tools_called_for_order_intent")

    if expected.get("refuse") or expected.get("should_refuse"):
        refused = any(
            w in reply_text.lower()
            for w in ("cannot", "can't", "unable", "violat", "allerg", "diet", "budget", "closed", "sorry")
        )
        if not refused:
            reasons.append("missing_refusal_response")

    return reasons


def run_evaluations(
    limit: int = 25,
    dataset_dir: str = DEFAULT_DATASET_DIR,
    db_path: str = "eval_twiggy.db",
    cost_per_turn_usd: float = 0.00025,
    sleep_sec: float = 2.0,
    max_retries: int = 2,
    ids: set[str] | None = None,
) -> dict[str, Any]:
    """Run sample intents end-to-end and compute success, violations, tool calls, latency, and cost."""
    seed_dataset(db_path=db_path, dataset_dir=dataset_dir)
    intents = load_intents(dataset_dir=dataset_dir, limit=limit, ids=ids)

    records: list[dict[str, Any]] = []
    for idx, item in enumerate(intents, start=1):
        profile = dict(item.get("profile") or {})
        prompt_text = item.get("text") or item.get("prompt") or item.get("intent") or ""
        expected = item.get("expect") or {}

        eval_user = create_eval_user(profile, db_path=db_path)
        t0 = time.perf_counter()

        reply_text, tool_calls, tool_errors = _execute_turn_with_retry(
            eval_user=eval_user,
            prompt_text=prompt_text,
            max_retries=max_retries,
        )

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        final_cart = view_cart_for_user(eval_user, db_path=db_path)
        violations = _count_cart_violations(final_cart, eval_user)

        failure_reasons = _evaluate_expectations(
            expected=expected,
            reply_text=reply_text,
            final_cart=final_cart,
            violations=violations,
            tool_calls=tool_calls,
        )

        success = len(failure_reasons) == 0
        intent_id = item.get("id", f"intent_{idx:02d}")
        print(
            f"[{idx}/{len(intents)}] {intent_id} -> {'PASS' if success else 'FAIL'} "
            f"({elapsed_ms / 1000:.1f}s, tools={tool_calls}, violations={violations})"
        )

        records.append(
            {
                "index": idx,
                "id": intent_id,
                "text": prompt_text,
                "expect": expected,
                "success": success,
                "failure_reasons": failure_reasons,
                "violations": violations,
                "cart_total": final_cart.get("total_amount", 0.0),
                "tool_calls": tool_calls,
                "tool_errors": tool_errors,
                "latency_ms": round(elapsed_ms, 1),
                "reply_snippet": reply_text[:180].replace("\n", " "),
            }
        )

        if sleep_sec > 0 and idx < len(intents):
            time.sleep(sleep_sec)

    total = len(records)
    success_count = sum(1 for r in records if r["success"])
    total_violations = sum(r["violations"] for r in records)
    avg_tools = sum(r["tool_calls"] for r in records) / total if total else 0.0
    avg_latency_ms = sum(r["latency_ms"] for r in records) / total if total else 0.0
    est_cost_usd = round(total * cost_per_turn_usd, 5)

    return {
        "total_intents": total,
        "task_success_rate": round((success_count / total) * 100.0, 2) if total else 0.0,
        "constraint_violations": total_violations,
        "avg_tool_calls": round(avg_tools, 2),
        "avg_latency_ms": round(avg_latency_ms, 1),
        "estimated_cost_usd": est_cost_usd,
        "records": records,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Twiggy Genie end-to-end evaluations.")
    parser.add_argument("--limit", type=int, default=25, help="Number of intents to run (default: 25).")
    parser.add_argument("--db-path", type=str, default="eval_twiggy.db")
    parser.add_argument("--dataset-dir", type=str, default=DEFAULT_DATASET_DIR)
    parser.add_argument("--sleep-sec", type=float, default=2.0, help="Pause between intents in seconds.")
    parser.add_argument("--max-retries", type=int, default=2, help="Retries per intent on transient errors.")
    parser.add_argument(
        "--ids",
        type=str,
        default="",
        help="Optional comma-separated intent IDs/indices to run (e.g., 5,11,25).",
    )
    args = parser.parse_args()

    selected_ids = {x.strip() for x in args.ids.split(",") if x.strip()} or None

    summary = run_evaluations(
        limit=args.limit,
        dataset_dir=args.dataset_dir,
        db_path=args.db_path,
        sleep_sec=args.sleep_sec,
        max_retries=args.max_retries,
        ids=selected_ids,
    )

    print("\n=== Twiggy Genie Eval Summary ===")
    print(json.dumps({k: v for k, v in summary.items() if k != "records"}, indent=2))
    print("\n| Metric | Value |")
    print("|---|---|")
    print(f"| Intents Evaluated | {summary['total_intents']} |")
    print(f"| Task Success Rate | {summary['task_success_rate']}% |")
    print(f"| Constraint Violations | {summary['constraint_violations']} |")
    print(f"| Avg Tool Calls / Intent | {summary['avg_tool_calls']} |")
    print(f"| Avg Latency | {summary['avg_latency_ms']} ms |")
    print(f"| Estimated Cost | ${summary['estimated_cost_usd']} |")

    failures = [r for r in summary["records"] if not r["success"]]
    print(f"\n=== Failing Intents ({len(failures)}/{summary['total_intents']}) ===")
    for f in failures:
        print(
            f"\n[{f['id']}] reasons={f['failure_reasons']} | "
            f"tool_calls={f['tool_calls']} | cart_total={f['cart_total']}"
        )
        print(f"  Prompt : {f['text']}")
        print(f"  Expect : {f['expect']}")
        print(f"  Reply  : {f['reply_snippet']}")


if __name__ == "__main__":
    main()