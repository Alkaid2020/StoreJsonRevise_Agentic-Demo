"""
Tool implementations for the AI editor's agentic loop.

All writes use surgical patch semantics (RFC 7396 JSON Merge Patch):
  - Only changed fields are updated
  - Setting a value to None/null removes the key
  - Nested objects are merged, not replaced wholesale
  - The file is loaded once, mutated, and written back once per tool call
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from shop_editor.index import ShopIndex, refresh_product


# ---------------------------------------------------------------------------
# I/O helpers
# ---------------------------------------------------------------------------

def _load_json(file_path: str) -> dict:
    with open(file_path, encoding="utf-8") as f:
        return json.load(f)


def _save_json(file_path: str, data: dict) -> None:
    with open(file_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def _deep_merge(base: dict, patch: dict) -> dict:
    """
    RFC 7396 JSON Merge Patch.
    - For dicts: recursively merge.
    - For None values in patch: delete the key from result.
    - For non-dict values: patch value overwrites base.
    """
    result = dict(base)
    for key, val in patch.items():
        if val is None:
            result.pop(key, None)
        elif isinstance(val, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], val)
        else:
            result[key] = val
    return result


# ---------------------------------------------------------------------------
# Tool: get_schema_index
# ---------------------------------------------------------------------------

def get_schema_index(index: ShopIndex) -> dict:
    """Return a compact text index of the entire shop.json."""
    from shop_editor.index import index_to_context_string
    return {
        "index": index_to_context_string(index),
        "total_products": index.total_products,
        "total_categories": len(index.categories),
    }


# ---------------------------------------------------------------------------
# Tool: search_products
# ---------------------------------------------------------------------------

def search_products(index: ShopIndex, query: str) -> dict:
    """Full-text search against product name, SKU, brand, and tags (index only, no I/O)."""
    q = query.lower()
    matches = []
    for p in index.products:
        if (
            q in p.name.lower()
            or q in p.sku.lower()
            or q in p.brand.lower()
            or any(q in t.lower() for t in p.tags)
        ):
            matches.append({
                "id": p.id,
                "sku": p.sku,
                "name": p.name,
                "category_id": p.category_id,
                "status": p.status,
                "price_base": p.price_base,
                "tags": p.tags,
                "brand": p.brand,
            })
    return {"query": query, "matches": matches, "count": len(matches)}


# ---------------------------------------------------------------------------
# Tool: read_products
# ---------------------------------------------------------------------------

def _filter_summaries(
    summaries: list,
    product_ids: list[str] | None,
    filter_: dict | None,
) -> list:
    result = summaries
    if product_ids:
        id_set = set(product_ids)
        result = [p for p in result if p.id in id_set]
        return result

    if not filter_:
        return result

    if "category_id" in filter_:
        result = [p for p in result if p.category_id == filter_["category_id"]]
    if "status" in filter_:
        result = [p for p in result if p.status == filter_["status"]]
    if "max_price" in filter_:
        result = [p for p in result if p.price_base <= filter_["max_price"]]
    if "min_price" in filter_:
        result = [p for p in result if p.price_base >= filter_["min_price"]]
    if "tag" in filter_:
        t = filter_["tag"]
        result = [p for p in result if t in p.tags]
    if "has_promo_tag" in filter_:
        want = bool(filter_["has_promo_tag"])
        if want:
            result = [p for p in result if p.promo_tag]
        else:
            result = [p for p in result if not p.promo_tag]
    if "brand" in filter_:
        result = [p for p in result if p.brand.lower() == filter_["brand"].lower()]
    if "min_inventory" in filter_:
        result = [p for p in result if p.inventory_qty >= filter_["min_inventory"]]
    if "max_inventory" in filter_:
        result = [p for p in result if p.inventory_qty <= filter_["max_inventory"]]

    return result


def read_products(
    index: ShopIndex,
    file_path: str,
    product_ids: list[str] | None = None,
    filter: dict | None = None,
    limit: int = 20,
    offset: int = 0,
) -> dict:
    """Load full product objects for a filtered subset. Supports pagination."""
    matching = _filter_summaries(index.products, product_ids, filter)
    total = len(matching)
    page = matching[offset: offset + limit]

    # Load only the needed products from disk
    data = _load_json(file_path)
    prod_map = {p["id"]: p for p in data["products"]}

    products = [prod_map[s.id] for s in page if s.id in prod_map]
    return {
        "products": products,
        "total_matching": total,
        "returned": len(products),
        "offset": offset,
        "limit": limit,
        "has_more": (offset + limit) < total,
    }


# ---------------------------------------------------------------------------
# Tool: patch_product
# ---------------------------------------------------------------------------

def patch_product(
    file_path: str,
    index: ShopIndex,
    product_id: str,
    patch: dict,
) -> dict:
    """Apply a surgical merge-patch to a single product."""
    data = _load_json(file_path)
    prod_map = {p["id"]: i for i, p in enumerate(data["products"])}

    if product_id not in prod_map:
        return {"success": False, "error": f"Product {product_id} not found"}

    idx = prod_map[product_id]
    original = data["products"][idx]
    data["products"][idx] = _deep_merge(original, patch)
    _save_json(file_path, data)
    refresh_product(index, product_id, file_path)

    return {
        "success": True,
        "product_id": product_id,
        "fields_changed": list(patch.keys()),
    }


# ---------------------------------------------------------------------------
# Tool: batch_patch_products
# ---------------------------------------------------------------------------

def batch_patch_products(
    file_path: str,
    index: ShopIndex,
    product_ids: list[str],
    patch: dict,
) -> dict:
    """Apply the same merge-patch to multiple products in a single file write."""
    data = _load_json(file_path)
    prod_map = {p["id"]: i for i, p in enumerate(data["products"])}

    not_found = []
    patched_ids = []
    for pid in product_ids:
        if pid not in prod_map:
            not_found.append(pid)
            continue
        idx = prod_map[pid]
        data["products"][idx] = _deep_merge(data["products"][idx], patch)
        patched_ids.append(pid)

    _save_json(file_path, data)

    # Refresh index for patched products
    for pid in patched_ids:
        refresh_product(index, pid, file_path)

    result: dict[str, Any] = {
        "success": True,
        "patched_count": len(patched_ids),
        "fields_changed": list(patch.keys()),
    }
    if not_found:
        result["not_found"] = not_found
    return result


# ---------------------------------------------------------------------------
# Tool: patch_category
# ---------------------------------------------------------------------------

def patch_category(
    file_path: str,
    index: ShopIndex,
    category_id: str,
    patch: dict,
) -> dict:
    """Apply a surgical merge-patch to a category."""
    data = _load_json(file_path)
    cat_map = {c["id"]: i for i, c in enumerate(data["categories"])}

    if category_id not in cat_map:
        return {"success": False, "error": f"Category {category_id} not found"}

    idx = cat_map[category_id]
    data["categories"][idx] = _deep_merge(data["categories"][idx], patch)
    _save_json(file_path, data)

    # Refresh index categories
    index.categories[category_id] = data["categories"][idx]

    return {
        "success": True,
        "category_id": category_id,
        "fields_changed": list(patch.keys()),
    }


# ---------------------------------------------------------------------------
# Tool: validate_file
# ---------------------------------------------------------------------------

def validate_file(file_path: str) -> dict:
    """Validate JSON syntax and referential integrity of shop.json."""
    try:
        with open(file_path, encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as e:
        return {"valid": False, "errors": [f"JSON parse error: {e}"]}
    except FileNotFoundError:
        return {"valid": False, "errors": [f"File not found: {file_path}"]}

    errors = []
    cat_ids = {c["id"] for c in data.get("categories", [])}
    products = data.get("products", [])

    for p in products:
        pid = p.get("id", "?")
        if p.get("category_id") not in cat_ids:
            errors.append(f"Product {pid}: invalid category_id '{p.get('category_id')}'")
        price = p.get("price", {})
        if not isinstance(price.get("base"), (int, float)):
            errors.append(f"Product {pid}: price.base is not a number")

    return {
        "valid": len(errors) == 0,
        "product_count": len(products),
        "category_count": len(data.get("categories", [])),
        "errors": errors[:20],  # cap at 20 for readability
    }


# ---------------------------------------------------------------------------
# Tool definitions for the Anthropic SDK
# ---------------------------------------------------------------------------

TOOL_DEFINITIONS = [
    {
        "name": "get_schema_index",
        "description": (
            "Returns a compact index of the entire shop.json: shop metadata, "
            "all categories, and a one-line summary of every product "
            "(id, sku, name, category, status, price, inventory, promo_tag, brand, tags). "
            "Call this FIRST to understand the data before making any edits."
        ),
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "search_products",
        "description": (
            "Full-text search against product name, SKU, brand, and tags (index only, no file I/O). "
            "Returns matching product summaries. Use to identify IDs before loading full objects."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search term."},
            },
            "required": ["query"],
        },
    },
    {
        "name": "read_products",
        "description": (
            "Loads full product objects from shop.json for a filtered subset. "
            "Returns complete data including variants, SEO, inventory. "
            "Use filters to load only relevant products — never attempt to load all at once. "
            "Supports pagination with offset/limit."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "product_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Explicit product IDs to load. Use when you know the exact IDs.",
                },
                "filter": {
                    "type": "object",
                    "description": (
                        "Filter criteria. Supported keys: "
                        "category_id (str), status (str), "
                        "max_price (float), min_price (float), "
                        "tag (str), has_promo_tag (bool), "
                        "brand (str), min_inventory (int), max_inventory (int)."
                    ),
                },
                "limit": {
                    "type": "integer",
                    "description": "Max products to return. Default 20.",
                    "default": 20,
                },
                "offset": {
                    "type": "integer",
                    "description": "Pagination offset. Default 0.",
                    "default": 0,
                },
            },
            "required": [],
        },
    },
    {
        "name": "patch_product",
        "description": (
            "Applies a surgical patch to a single product using JSON Merge Patch semantics "
            "(RFC 7396): keys in the patch overwrite existing values; "
            "setting a key to null removes it; nested dicts are merged. "
            "ONLY include the fields that need to change — never supply the full product object."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "product_id": {
                    "type": "string",
                    "description": "ID of the product to patch (e.g. 'prod_00042').",
                },
                "patch": {
                    "type": "object",
                    "description": (
                        "The patch. Examples: "
                        "{\"status\": \"inactive\"}, "
                        "{\"price\": {\"sale\": 19.99}}, "
                        "{\"promo_tag\": \"SUMMER_SALE\"}, "
                        "{\"tags\": [\"new\", \"sale\"]}."
                    ),
                },
            },
            "required": ["product_id", "patch"],
        },
    },
    {
        "name": "batch_patch_products",
        "description": (
            "Applies the same patch to multiple products in a single file write. "
            "More efficient than calling patch_product in a loop. "
            "Use when the same change applies to many products."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "product_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "List of product IDs to patch.",
                },
                "patch": {
                    "type": "object",
                    "description": "Patch to apply to every product in the list.",
                },
            },
            "required": ["product_ids", "patch"],
        },
    },
    {
        "name": "patch_category",
        "description": (
            "Applies a surgical patch to a category object. "
            "Same merge-patch semantics as patch_product."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "category_id": {
                    "type": "string",
                    "description": "ID of the category to patch.",
                },
                "patch": {
                    "type": "object",
                    "description": "The patch to apply.",
                },
            },
            "required": ["category_id", "patch"],
        },
    },
    {
        "name": "validate_file",
        "description": (
            "Validates that shop.json is well-formed JSON and that all internal references "
            "are intact (e.g., product category_ids refer to existing categories). "
            "Always call this after finishing your edits to confirm integrity."
        ),
        "input_schema": {"type": "object", "properties": {}, "required": []},
    },
]
