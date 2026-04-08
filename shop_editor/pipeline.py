"""
Data pipeline: snapshot → process → output run directory + diff.

After every rule or AI edit:
  data/
    shop.json          ← mutable source of truth
    shop.csv           ← always kept in sync with shop.json
    runs/
      {run_id}/
        shop.json      ← post-processing snapshot
        shop.csv       ← post-processing snapshot
        diff.json      ← field-level diff (before vs after)

Diff schema:
  {
    "run_id": str,
    "mode": "rule" | "ai",
    "label": str,          # rule name or instruction summary
    "timestamp": str,
    "changed_count": int,  # number of change entries
    "changes": [
      {
        "entity": "product" | "category",
        "id": str,
        "field_path": str,   # e.g. "price.base"
        "before": any,
        "after": any,
      },
      ...
    ]
  }
"""

from __future__ import annotations

import copy
import csv
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from shop_editor.generate import write_products_csv


# ---------------------------------------------------------------------------
# Run context
# ---------------------------------------------------------------------------

class RunContext:
    """Carries the pre-processing snapshot. Pass to finish_run() after edits."""

    def __init__(self, source_file: str, mode: str, label: str):
        self.source_file = source_file
        self.mode = mode
        self.label = label
        self.timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        # Deep copy of the data BEFORE processing
        with open(source_file, encoding="utf-8") as f:
            self.before_data: dict = json.load(f)

    @property
    def run_id(self) -> str:
        safe_label = (
            self.label.replace(" ", "_")
                      .replace("/", "-")
                      .replace("\\", "-")
                      [:40]
        )
        return f"{self.timestamp}_{self.mode}_{safe_label}"


def begin_run(source_file: str, mode: str, label: str) -> RunContext:
    """Call BEFORE applying any edits. Returns a RunContext with a pre-edit snapshot."""
    return RunContext(source_file, mode, label)


def finish_run(ctx: RunContext) -> dict:
    """
    Call AFTER edits are written to source_file.
    Creates the run directory, writes snapshots + diff.
    Returns the diff summary.
    """
    source = Path(ctx.source_file)
    runs_dir = source.parent / "runs"
    run_dir = runs_dir / ctx.run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    # Load post-processing state
    with open(source, encoding="utf-8") as f:
        after_data: dict = json.load(f)

    # Compute diff
    diff = _compute_diff(ctx.before_data, after_data, ctx)

    # Write run snapshots (JSON + CSV)
    out_json = run_dir / "shop.json"
    out_csv  = run_dir / "shop.csv"
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(after_data, f, indent=2, ensure_ascii=False)
    write_products_csv(after_data.get("products", []), out_csv)

    # Write diff (JSON + CSV)
    diff_path = run_dir / "diff.json"
    with open(diff_path, "w", encoding="utf-8") as f:
        json.dump(diff, f, indent=2, ensure_ascii=False)
    _write_diff_csv(diff, run_dir / "diff.csv")

    # Sync source CSV (keep data/shop.csv in step with data/shop.json)
    sync_csv(ctx.source_file)

    return diff


def sync_csv(json_path: str) -> None:
    """Regenerate the CSV alongside the JSON file from current JSON state."""
    p = Path(json_path)
    with open(p, encoding="utf-8") as f:
        data = json.load(f)
    write_products_csv(data.get("products", []), p.with_suffix(".csv"))


# ---------------------------------------------------------------------------
# Diff computation
# ---------------------------------------------------------------------------

def _compute_diff(before: dict, after: dict, ctx: RunContext) -> dict:
    changes: list[dict] = []

    # Diff products
    before_prods = {p["id"]: p for p in before.get("products", [])}
    after_prods  = {p["id"]: p for p in after.get("products", [])}

    for pid, after_prod in after_prods.items():
        before_prod = before_prods.get(pid, {})
        _diff_object(before_prod, after_prod, pid, "product", "", changes)

    # Diff categories
    before_cats = {c["id"]: c for c in before.get("categories", [])}
    after_cats  = {c["id"]: c for c in after.get("categories", [])}

    for cid, after_cat in after_cats.items():
        before_cat = before_cats.get(cid, {})
        _diff_object(before_cat, after_cat, cid, "category", "", changes)

    return {
        "run_id":        ctx.run_id,
        "mode":          ctx.mode,
        "label":         ctx.label,
        "timestamp":     ctx.timestamp,
        "changed_count": len(changes),
        "changes":       changes,
    }


def _diff_object(
    before: dict,
    after: dict,
    entity_id: str,
    entity_type: str,
    prefix: str,
    out: list,
) -> None:
    """Recursively walk two dicts and emit a change entry for each differing leaf."""
    all_keys = set(before) | set(after)
    for key in sorted(all_keys):
        field_path = f"{prefix}.{key}" if prefix else key
        bval = before.get(key)
        aval = after.get(key)

        if bval == aval:
            continue

        if isinstance(bval, dict) and isinstance(aval, dict):
            _diff_object(bval, aval, entity_id, entity_type, field_path, out)
        else:
            out.append({
                "entity":     entity_type,
                "id":         entity_id,
                "field_path": field_path,
                "before":     bval,
                "after":      aval,
            })


# ---------------------------------------------------------------------------
# Diff CSV writer
# ---------------------------------------------------------------------------

DIFF_CSV_COLUMNS = ["run_id", "mode", "label", "timestamp", "entity", "id", "field_path", "before", "after"]


def _write_diff_csv(diff: dict, csv_path: Path) -> None:
    """Write each change entry as a row in diff.csv, with run metadata columns."""
    meta = {
        "run_id":    diff.get("run_id", ""),
        "mode":      diff.get("mode", ""),
        "label":     diff.get("label", ""),
        "timestamp": diff.get("timestamp", ""),
    }
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=DIFF_CSV_COLUMNS)
        writer.writeheader()
        for change in diff.get("changes", []):
            writer.writerow({**meta, **change})


# ---------------------------------------------------------------------------
# Validate diff
# ---------------------------------------------------------------------------

def validate_diff(run_dir: str) -> dict:
    """
    Validate a run directory's diff.json:
    1. diff.json exists and is valid JSON
    2. changed_count matches len(changes)
    3. Each change entry has required fields

    Returns {"valid": bool, "errors": [...], "changed_count": N, "run_id": str}
    """
    rd = Path(run_dir)
    diff_path = rd / "diff.json"

    if not diff_path.exists():
        return {"valid": False, "errors": [f"diff.json not found in {run_dir}"]}

    try:
        with open(diff_path, encoding="utf-8") as f:
            diff = json.load(f)
    except json.JSONDecodeError as e:
        return {"valid": False, "errors": [f"diff.json parse error: {e}"]}

    errors = []

    # Check changed_count matches actual changes list
    declared = diff.get("changed_count", -1)
    actual   = len(diff.get("changes", []))
    if declared != actual:
        errors.append(
            f"changed_count mismatch: diff.json declares {declared} "
            f"but changes list has {actual} entries"
        )

    # Check required fields on each entry
    required_fields = {"entity", "id", "field_path", "before", "after"}
    for i, change in enumerate(diff.get("changes", [])):
        missing = required_fields - set(change.keys())
        if missing:
            errors.append(f"Change[{i}] missing fields: {missing}")

    # Check snapshot and diff files exist
    for fname in ("shop.json", "shop.csv", "diff.csv"):
        if not (rd / fname).exists():
            errors.append(f"Missing file: {fname}")

    # Cross-check diff.csv row count matches changed_count
    diff_csv_path = rd / "diff.csv"
    if diff_csv_path.exists():
        with open(diff_csv_path, encoding="utf-8") as f:
            csv_rows = sum(1 for _ in f) - 1  # subtract header
        if csv_rows != actual:
            errors.append(
                f"diff.csv row count ({csv_rows}) != changed_count ({actual})"
            )

    return {
        "valid":         len(errors) == 0,
        "run_id":        diff.get("run_id", "?"),
        "mode":          diff.get("mode", "?"),
        "label":         diff.get("label", "?"),
        "changed_count": actual,
        "errors":        errors,
    }
