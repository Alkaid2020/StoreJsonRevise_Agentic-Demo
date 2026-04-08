"""
Rule-based batch editor. No AI / API calls needed.
All rules: snapshot → load JSON → mutate → write back → diff → run dir output.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from shop_editor.tools import _load_json, _save_json, validate_file
from shop_editor.pipeline import begin_run, finish_run


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def apply_rule(file_path: str, rule: str, **kwargs) -> dict:
    """
    Apply a named rule to shop.json.

    Supported rules and their kwargs:
      increase_prices  percent=float
      decrease_prices  percent=float
      set_status       category_id=str, status=str
      add_promo_tag    max_price=float, tag=str
      remove_promo_tag tag=str (optional, removes all if not given)
      deactivate_out_of_stock  (no kwargs)
      reindex_seo      (no kwargs — fills missing seo.title from product name)
    """
    dispatch = {
        "increase_prices":         _rule_increase_prices,
        "decrease_prices":         _rule_decrease_prices,
        "set_status":              _rule_set_status,
        "add_promo_tag":           _rule_add_promo_tag,
        "remove_promo_tag":        _rule_remove_promo_tag,
        "deactivate_out_of_stock": _rule_deactivate_out_of_stock,
        "reindex_seo":             _rule_reindex_seo,
    }
    if rule not in dispatch:
        raise ValueError(
            f"Unknown rule '{rule}'. Available: {', '.join(dispatch.keys())}"
        )

    ctx = begin_run(file_path, mode="rule", label=rule)

    data = _load_json(file_path)
    modified, skipped, details = dispatch[rule](data, **kwargs)
    _save_json(file_path, data)
    validation = validate_file(file_path)

    diff = finish_run(ctx)

    return {
        "rule": rule,
        "modified": modified,
        "skipped": skipped,
        "details": details,
        "validation": "PASSED" if validation["valid"] else f"FAILED: {validation['errors']}",
        "run_id": diff["run_id"],
        "diff_changed_count": diff["changed_count"],
    }


# ---------------------------------------------------------------------------
# Rule implementations
# ---------------------------------------------------------------------------

def _rule_increase_prices(data: dict, percent: float = 10.0, **_) -> tuple:
    modified = skipped = 0
    for p in data["products"]:
        price = p.get("price", {})
        base = price.get("base")
        if isinstance(base, (int, float)):
            price["base"] = round(base * (1 + percent / 100), 2)
            modified += 1
        else:
            skipped += 1
    return modified, skipped, {"percent": percent}


def _rule_decrease_prices(data: dict, percent: float = 10.0, **_) -> tuple:
    modified = skipped = 0
    for p in data["products"]:
        price = p.get("price", {})
        base = price.get("base")
        if isinstance(base, (int, float)):
            price["base"] = round(base * (1 - percent / 100), 2)
            modified += 1
        else:
            skipped += 1
    return modified, skipped, {"percent": percent}


def _rule_set_status(
    data: dict,
    category_id: str = "",
    status: str = "active",
    **_,
) -> tuple:
    if not category_id:
        raise ValueError("set_status requires --category")
    # Verify category exists
    cat_ids = {c["id"] for c in data.get("categories", [])}
    if category_id not in cat_ids:
        raise ValueError(f"Category '{category_id}' not found in shop.json")

    modified = skipped = 0
    for p in data["products"]:
        if p.get("category_id") == category_id:
            if p.get("status") != status:
                p["status"] = status
                modified += 1
            else:
                skipped += 1
    return modified, skipped, {"category_id": category_id, "new_status": status}


def _rule_add_promo_tag(
    data: dict,
    max_price: float | None = None,
    min_price: float | None = None,
    tag: str = "PROMO",
    category_id: str | None = None,
    **_,
) -> tuple:
    modified = skipped = 0
    for p in data["products"]:
        base = p.get("price", {}).get("base", 0)
        if max_price is not None and base > max_price:
            skipped += 1
            continue
        if min_price is not None and base < min_price:
            skipped += 1
            continue
        if category_id and p.get("category_id") != category_id:
            skipped += 1
            continue
        p["promo_tag"] = tag
        modified += 1
    return modified, skipped, {"tag": tag, "max_price": max_price, "min_price": min_price}


def _rule_remove_promo_tag(
    data: dict,
    tag: str | None = None,
    **_,
) -> tuple:
    modified = skipped = 0
    for p in data["products"]:
        current = p.get("promo_tag")
        if current is None:
            skipped += 1
            continue
        if tag is None or current == tag:
            p["promo_tag"] = None
            modified += 1
        else:
            skipped += 1
    return modified, skipped, {"removed_tag": tag or "(all)"}


def _rule_deactivate_out_of_stock(data: dict, **_) -> tuple:
    modified = skipped = 0
    for p in data["products"]:
        qty = p.get("inventory", {}).get("quantity", 0)
        if qty == 0 and p.get("status") == "active":
            p["status"] = "inactive"
            modified += 1
        else:
            skipped += 1
    return modified, skipped, {}


def _rule_reindex_seo(data: dict, **_) -> tuple:
    """Fill in missing seo.title for any product where it's blank or missing."""
    shop_name = data.get("shop", {}).get("name", "Store")
    modified = skipped = 0
    for p in data["products"]:
        seo = p.setdefault("seo", {})
        if not seo.get("title"):
            seo["title"] = f"{p.get('name', 'Product')} | {shop_name}"
            modified += 1
        else:
            skipped += 1
    return modified, skipped, {}
