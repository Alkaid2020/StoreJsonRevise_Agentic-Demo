"""
ShopIndex: compact in-memory index of shop.json.

The file can be 10k+ lines (~400KB). Instead of passing the whole thing to Claude,
we build a ~5KB summary index that fits comfortably in the system prompt.
Claude reads the index first, then requests specific slices via tools.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class ProductSummary:
    id: str
    sku: str
    name: str
    category_id: str
    status: str
    price_base: float
    price_sale: float | None
    tags: list[str]
    promo_tag: str | None
    inventory_qty: int
    brand: str


@dataclass
class ShopIndex:
    shop_meta: dict[str, Any]
    categories: dict[str, dict]        # cat_id -> full category object (small)
    products: list[ProductSummary]
    total_products: int
    file_path: str


def build_index(file_path: str) -> ShopIndex:
    """Load shop.json once and build the compact index."""
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(
            f"{file_path} not found. Run: python main.py generate"
        )

    with open(path, encoding="utf-8") as f:
        data = json.load(f)

    categories = {c["id"]: c for c in data.get("categories", [])}

    products = []
    for p in data.get("products", []):
        price = p.get("price", {})
        inv = p.get("inventory", {})
        products.append(ProductSummary(
            id=p["id"],
            sku=p.get("sku", ""),
            name=p.get("name", ""),
            category_id=p.get("category_id", ""),
            status=p.get("status", ""),
            price_base=price.get("base", 0.0),
            price_sale=price.get("sale"),
            tags=p.get("tags", []),
            promo_tag=p.get("promo_tag"),
            inventory_qty=inv.get("quantity", 0),
            brand=p.get("brand", ""),
        ))

    return ShopIndex(
        shop_meta=data.get("shop", {}),
        categories=categories,
        products=products,
        total_products=len(products),
        file_path=file_path,
    )


def refresh_product(index: ShopIndex, product_id: str, file_path: str) -> None:
    """Refresh a single product in the index after a patch."""
    with open(file_path, encoding="utf-8") as f:
        data = json.load(f)
    prod_map = {p["id"]: p for p in data.get("products", [])}
    if product_id not in prod_map:
        return
    p = prod_map[product_id]
    price = p.get("price", {})
    inv = p.get("inventory", {})
    new_summary = ProductSummary(
        id=p["id"],
        sku=p.get("sku", ""),
        name=p.get("name", ""),
        category_id=p.get("category_id", ""),
        status=p.get("status", ""),
        price_base=price.get("base", 0.0),
        price_sale=price.get("sale"),
        tags=p.get("tags", []),
        promo_tag=p.get("promo_tag"),
        inventory_qty=inv.get("quantity", 0),
        brand=p.get("brand", ""),
    )
    for i, s in enumerate(index.products):
        if s.id == product_id:
            index.products[i] = new_summary
            return
    index.products.append(new_summary)


def index_to_context_string(index: ShopIndex) -> str:
    """
    Serialize the index to a compact string for the Claude system prompt.
    Keeps Claude's view of the shop under ~6KB.
    """
    lines = []
    lines.append("=== SHOP METADATA ===")
    lines.append(json.dumps(index.shop_meta, indent=2))

    lines.append("\n=== CATEGORIES ===")
    for cat in index.categories.values():
        lines.append(
            f"  {cat['id']} | slug={cat['slug']} | name={cat['name']} | "
            f"parent={cat.get('parent_id','null')} | status={cat['status']}"
        )

    lines.append(f"\n=== PRODUCTS ({index.total_products} total) ===")
    lines.append(
        "Format: id | sku | name | category_id | status | "
        "price_base | price_sale | inventory_qty | promo_tag | brand | tags"
    )
    for p in index.products:
        sale = f"${p.price_sale:.2f}" if p.price_sale else "null"
        promo = p.promo_tag or "null"
        tags = ",".join(p.tags[:4])
        lines.append(
            f"  {p.id} | {p.sku} | {p.name[:40]:<40} | "
            f"{p.category_id} | {p.status} | "
            f"${p.price_base:.2f} | {sale} | qty={p.inventory_qty} | "
            f"promo={promo} | {p.brand} | [{tags}]"
        )

    return "\n".join(lines)
