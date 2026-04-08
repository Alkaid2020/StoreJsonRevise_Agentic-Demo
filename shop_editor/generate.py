"""
Mock shop data generator.
Produces a realistic ~10,000-line shop JSON config with 250 products.
Writes both shop.json and shop.csv (same content, two formats).
"""

import csv
import json
import random
import string
from datetime import datetime, timedelta
from pathlib import Path

try:
    from faker import Faker
    _faker_available = True
except ImportError:
    _faker_available = False


CATEGORIES = [
    ("cat_electronics",   "electronics",    "Electronics",        None),
    ("cat_audio",         "audio",          "Audio",              "cat_electronics"),
    ("cat_computers",     "computers",      "Computers",          "cat_electronics"),
    ("cat_phones",        "phones",         "Phones & Tablets",   "cat_electronics"),
    ("cat_clothing",      "clothing",       "Clothing",           None),
    ("cat_mens",          "mens",           "Men's Clothing",     "cat_clothing"),
    ("cat_womens",        "womens",         "Women's Clothing",   "cat_clothing"),
    ("cat_outdoor",       "outdoor",        "Outdoor & Sports",   None),
    ("cat_camping",       "camping",        "Camping",            "cat_outdoor"),
    ("cat_fitness",       "fitness",        "Fitness",            "cat_outdoor"),
    ("cat_home",          "home",           "Home & Garden",      None),
    ("cat_kitchen",       "kitchen",        "Kitchen",            "cat_home"),
]

BRANDS_BY_CAT = {
    "cat_electronics": ["TechPro", "NovaTech", "PixelEdge"],
    "cat_audio":       ["SoundMax", "AudioPeak", "BassLine"],
    "cat_computers":   ["CompuCore", "ByteForce", "DataStream"],
    "cat_phones":      ["PhonePeak", "MobileX", "ConnectPro"],
    "cat_clothing":    ["StyleCo", "UrbanWear", "ThreadWorks"],
    "cat_mens":        ["MenStyle", "BoldWear", "ClassicFit"],
    "cat_womens":      ["LuxeWear", "ElegantCo", "ChicLine"],
    "cat_outdoor":     ["TrailBlaze", "PeakGear", "WildPath"],
    "cat_camping":     ["CampMaster", "WildNest", "TrailBase"],
    "cat_fitness":     ["FitForce", "IronEdge", "PulsePro"],
    "cat_home":        ["HomePrime", "NestCraft", "HarborHome"],
    "cat_kitchen":     ["ChefPro", "KitchenArt", "CookMaster"],
}

PRODUCT_TEMPLATES = {
    "cat_audio":    [
        ("Wireless Noise-Cancelling Headphones", 129.99, ["headphones", "wireless", "audio"]),
        ("Bluetooth Earbuds",                     49.99,  ["earbuds", "bluetooth", "audio"]),
        ("Studio Monitor Speakers",              299.99,  ["speakers", "studio", "audio"]),
        ("Portable Bluetooth Speaker",            79.99,  ["speaker", "portable", "outdoor"]),
        ("USB Condenser Microphone",              89.99,  ["microphone", "recording", "streaming"]),
    ],
    "cat_computers": [
        ("Mechanical Gaming Keyboard",            119.99, ["keyboard", "gaming", "mechanical"]),
        ("4K Ultra-Wide Monitor",                649.99, ["monitor", "4k", "display"]),
        ("Wireless Ergonomic Mouse",              59.99,  ["mouse", "ergonomic", "wireless"]),
        ("Laptop Cooling Pad",                    39.99,  ["laptop", "cooling", "accessories"]),
        ("External SSD 1TB",                     109.99, ["ssd", "storage", "portable"]),
    ],
    "cat_phones": [
        ("Tempered Glass Screen Protector",       14.99,  ["screen-protector", "phone", "accessories"]),
        ("Magsafe Compatible Phone Case",         29.99,  ["phone-case", "magsafe", "protection"]),
        ("20W Fast Charger",                      24.99,  ["charger", "fast-charging", "accessories"]),
        ("Wireless Charging Pad",                 34.99,  ["wireless-charging", "qi", "accessories"]),
        ("Phone Ring Holder Stand",               12.99,  ["ring-holder", "stand", "accessories"]),
    ],
    "cat_mens": [
        ("Classic Oxford Shirt",                  54.99,  ["shirt", "oxford", "formal"]),
        ("Slim Fit Chinos",                       64.99,  ["chinos", "slim-fit", "casual"]),
        ("Merino Wool Crew Sweater",              89.99,  ["sweater", "merino", "knitwear"]),
        ("Leather Bifold Wallet",                 39.99,  ["wallet", "leather", "accessories"]),
        ("Canvas Sneakers",                       74.99,  ["sneakers", "canvas", "footwear"]),
    ],
    "cat_womens": [
        ("Floral Wrap Dress",                     69.99,  ["dress", "floral", "casual"]),
        ("High-Waist Yoga Leggings",              49.99,  ["leggings", "yoga", "activewear"]),
        ("Cashmere V-Neck Pullover",             119.99,  ["pullover", "cashmere", "knitwear"]),
        ("Crossbody Leather Bag",                 94.99,  ["bag", "leather", "handbag"]),
        ("Block Heel Ankle Boots",               109.99,  ["boots", "block-heel", "footwear"]),
    ],
    "cat_camping": [
        ("3-Season Backpacking Tent",            249.99,  ["tent", "backpacking", "camping"]),
        ("Sleeping Bag -10°C",                   139.99,  ["sleeping-bag", "camping", "outdoor"]),
        ("Collapsible Camp Chair",                44.99,  ["chair", "camp", "portable"]),
        ("Trekking Poles Set",                    59.99,  ["trekking", "poles", "hiking"]),
        ("Camping Headlamp 500lm",                29.99,  ["headlamp", "lighting", "camping"]),
    ],
    "cat_fitness": [
        ("Adjustable Dumbbell Set",              189.99,  ["dumbbells", "weights", "fitness"]),
        ("Resistance Bands 5-Pack",               24.99,  ["resistance-bands", "fitness", "yoga"]),
        ("Foam Roller for Recovery",              29.99,  ["foam-roller", "recovery", "fitness"]),
        ("Jump Rope Speed Cable",                 18.99,  ["jump-rope", "cardio", "fitness"]),
        ("Pull-Up Bar Doorframe",                 39.99,  ["pull-up-bar", "strength", "fitness"]),
    ],
    "cat_kitchen": [
        ("Chef's Knife 8-inch",                   79.99,  ["knife", "chef", "kitchen"]),
        ("Cast Iron Skillet 10-inch",             49.99,  ["skillet", "cast-iron", "cookware"]),
        ("Bamboo Cutting Board Set",              34.99,  ["cutting-board", "bamboo", "kitchen"]),
        ("French Press Coffee Maker",             39.99,  ["coffee", "french-press", "brewing"]),
        ("Instant-Read Meat Thermometer",         22.99,  ["thermometer", "cooking", "bbq"]),
    ],
}

COLORS = ["Black", "White", "Silver", "Navy", "Red", "Green", "Blue", "Gray", "Beige", "Orange"]
SIZES_APPAREL = ["XS", "S", "M", "L", "XL", "XXL"]
SIZES_SHOES = ["36", "37", "38", "39", "40", "41", "42", "43", "44", "45"]


def _rng_seed(seed: int) -> random.Random:
    return random.Random(seed)


def _make_category(cat_id: str, slug: str, name: str, parent_id: str | None) -> dict:
    return {
        "id": cat_id,
        "slug": slug,
        "name": name,
        "display_name": f"{name} & More",
        "parent_id": parent_id,
        "status": "active",
        "seo": {
            "title": f"Buy {name} Online | ElectroBazaar",
            "description": f"Shop the best {name.lower()} deals at ElectroBazaar. Free shipping on orders over $50.",
            "keywords": [name.lower(), slug, "buy online", "best price"],
        },
        "sort_order": CATEGORIES.index(
            next(c for c in CATEGORIES if c[0] == cat_id)
        ) + 1,
        "created_at": "2024-01-01T00:00:00Z",
        "updated_at": "2026-04-07T00:00:00Z",
    }


def _make_product(
    product_index: int,
    rng: random.Random,
    cat_id: str,
    template: tuple,
) -> dict:
    name, base_price, base_tags = template
    prod_id = f"prod_{product_index:05d}"

    # Price: add some noise
    price_noise = rng.uniform(-0.15, 0.25)
    actual_price = round(base_price * (1 + price_noise), 2)
    has_sale = rng.random() < 0.25
    sale_price = round(actual_price * rng.uniform(0.7, 0.9), 2) if has_sale else None

    # Slug from name
    slug = name.lower().replace(" ", "-").replace("'", "").replace("°", "deg")
    slug = "".join(c if c.isalnum() or c == "-" else "" for c in slug)
    slug = f"{slug}-{product_index}"

    # SKU
    sku_prefix = cat_id.replace("cat_", "").upper()[:4]
    sku = f"{sku_prefix}-{product_index:04d}"

    # Brand
    brands = BRANDS_BY_CAT.get(cat_id, ["GenericBrand"])
    brand = rng.choice(brands)

    # Inventory
    qty = rng.randint(0, 500)
    low_stock = rng.randint(5, 30)

    # Determine variant type
    is_apparel = cat_id in ("cat_mens", "cat_womens", "cat_clothing")
    is_footwear = "boots" in name.lower() or "sneakers" in name.lower()

    if is_footwear:
        attr_key, attr_vals = "size", SIZES_SHOES[:rng.randint(4, 8)]
        color_variants = rng.sample(COLORS[:5], rng.randint(1, 3))
    elif is_apparel:
        attr_key, attr_vals = "size", SIZES_APPAREL[:rng.randint(3, 6)]
        color_variants = rng.sample(COLORS[:6], rng.randint(1, 3))
    else:
        attr_key = "color"
        attr_vals = rng.sample(COLORS[:6], rng.randint(1, 3))
        color_variants = []

    variants = []
    for i, val in enumerate(attr_vals):
        var_qty = rng.randint(0, qty // max(len(attr_vals), 1) + 10)
        var_sku = f"{sku}-{val[:3].upper()}"
        v: dict = {
            "id": f"var_{product_index:05d}_{i:02d}",
            "sku": var_sku,
            "attributes": {attr_key: val},
            "price_modifier": round(rng.choice([0.0, 0.0, 0.0, 5.0, 10.0, -5.0]), 2),
            "inventory_quantity": var_qty,
            "image_url": f"https://cdn.electrobazaar.com/products/{product_index}/{val.lower()}.jpg",
        }
        if color_variants:
            v["attributes"]["color"] = rng.choice(color_variants)
        variants.append(v)

    # Tags: base + random extras
    extra_tags = rng.sample(
        ["bestseller", "new-arrival", "clearance", "limited", "staff-pick", "eco-friendly"],
        rng.randint(0, 2)
    )
    tags = list(set(base_tags + extra_tags))

    # Dates
    created = datetime(2024, 1, 1) + timedelta(days=rng.randint(0, 400))
    updated = created + timedelta(days=rng.randint(0, 180))

    # Weight and dimensions
    weight = rng.randint(50, 3000)
    dims = {
        "length_cm": rng.randint(5, 60),
        "width_cm":  rng.randint(5, 50),
        "height_cm": rng.randint(2, 30),
    }

    return {
        "id": prod_id,
        "sku": sku,
        "name": name,
        "slug": slug,
        "category_id": cat_id,
        "status": rng.choices(["active", "active", "active", "inactive", "draft"], k=1)[0],
        "price": {
            "base": actual_price,
            "sale": sale_price,
            "currency": "USD",
            "tax_class": "standard",
        },
        "inventory": {
            "quantity": qty,
            "low_stock_threshold": low_stock,
            "track_inventory": True,
            "allow_backorder": rng.random() < 0.15,
            "warehouse_id": rng.choice(["wh_main", "wh_east", "wh_west"]),
        },
        "variants": variants,
        "seo": {
            "title": f"{name} | ElectroBazaar",
            "description": f"Buy {name} online. Best price guaranteed. Free shipping over $50.",
            "keywords": tags[:5],
            "canonical_url": f"/products/{slug}",
            "og_image": f"https://cdn.electrobazaar.com/products/{product_index}/og.jpg",
        },
        "tags": tags,
        "promo_tag": None,
        "weight_grams": weight,
        "dimensions": dims,
        "brand": brand,
        "rating": {
            "average": round(rng.uniform(3.5, 5.0), 1),
            "count": rng.randint(0, 3000),
        },
        "created_at": created.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "updated_at": updated.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def generate_shop(
    num_products: int = 250,
    seed: int = 42,
    output_path: str = "data/shop.json",
) -> None:
    rng = _rng_seed(seed)
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)

    # Build categories
    categories = [_make_category(*c) for c in CATEGORIES]
    cat_ids_with_templates = [k for k in PRODUCT_TEMPLATES]

    # Build products
    products = []
    templates_flat = []
    for cat_id, tpl_list in PRODUCT_TEMPLATES.items():
        for tpl in tpl_list:
            templates_flat.append((cat_id, tpl))

    for i in range(1, num_products + 1):
        cat_id, tpl = rng.choice(templates_flat)
        products.append(_make_product(i, rng, cat_id, tpl))

    shop = {
        "shop": {
            "id": "shop_electrobazaar",
            "name": "ElectroBazaar",
            "locale": "en-US",
            "currency": "USD",
            "timezone": "America/New_York",
            "contact_email": "support@electrobazaar.com",
            "domain": "electrobazaar.com",
            "plan": "enterprise",
            "features": {
                "multi_currency": True,
                "reviews": True,
                "loyalty_points": True,
                "gift_cards": True,
            },
            "created_at": "2024-01-01T00:00:00Z",
            "updated_at": "2026-04-07T00:00:00Z",
        },
        "categories": categories,
        "products": products,
    }

    with open(output, "w", encoding="utf-8") as f:
        json.dump(shop, f, indent=2, ensure_ascii=False)

    csv_path = output.with_suffix(".csv")
    write_products_csv(products, csv_path)

    line_count = output.read_text(encoding="utf-8").count("\n")
    print(f"Generated {output_path}")
    print(f"  Products  : {len(products)}")
    print(f"  Categories: {len(categories)}")
    print(f"  Lines     : {line_count:,}")
    print(f"  Size (JSON): {output.stat().st_size / 1024:.1f} KB")
    print(f"  Size (CSV) : {csv_path.stat().st_size / 1024:.1f} KB")


# CSV column order for product flat-rows
CSV_COLUMNS = [
    "id", "sku", "name", "slug", "category_id", "status",
    "price_base", "price_sale", "currency",
    "inventory_qty", "inventory_warehouse", "allow_backorder",
    "promo_tag", "tags", "brand",
    "rating_average", "rating_count",
    "weight_grams", "created_at", "updated_at",
]


def write_products_csv(products: list[dict], csv_path: "Path") -> None:
    """Write a flat CSV of products. Nested fields are flattened with _ separator."""
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for p in products:
            price = p.get("price", {})
            inv = p.get("inventory", {})
            rating = p.get("rating", {})
            writer.writerow({
                "id":                  p.get("id", ""),
                "sku":                 p.get("sku", ""),
                "name":                p.get("name", ""),
                "slug":                p.get("slug", ""),
                "category_id":         p.get("category_id", ""),
                "status":              p.get("status", ""),
                "price_base":          price.get("base", ""),
                "price_sale":          price.get("sale", ""),
                "currency":            price.get("currency", ""),
                "inventory_qty":       inv.get("quantity", ""),
                "inventory_warehouse": inv.get("warehouse_id", ""),
                "allow_backorder":     inv.get("allow_backorder", ""),
                "promo_tag":           p.get("promo_tag", ""),
                "tags":                "|".join(p.get("tags", [])),
                "brand":               p.get("brand", ""),
                "rating_average":      rating.get("average", ""),
                "rating_count":        rating.get("count", ""),
                "weight_grams":        p.get("weight_grams", ""),
                "created_at":          p.get("created_at", ""),
                "updated_at":          p.get("updated_at", ""),
            })
