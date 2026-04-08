"""
AI semantic editor — powered by Google Gemini.

Uses the google-genai SDK's chat + function calling loop to let Gemini understand
a natural-language instruction and make targeted edits to shop.json.

Harness Engineering patterns applied:
  1. Compact schema index embedded in system prompt (not the raw 21k-line file)
  2. Gemini requests specific data slices via function calls (read_products, search_products)
  3. All writes are surgical merge-patches (patch_product / batch_patch_products)
  4. Gemini is instructed to validate after edits
  5. Dry-run mode intercepts function dispatch without touching disk
  6. Verbose mode shows every function call + result in real time
"""

from __future__ import annotations

import json
import os
from typing import Any

from google import genai
from google.genai import types
from rich.console import Console
from rich.panel import Panel
from rich.syntax import Syntax
from rich.text import Text

from shop_editor.index import ShopIndex, build_index, index_to_context_string
from shop_editor.pipeline import begin_run, finish_run
from shop_editor.tools import (
    batch_patch_products,
    get_schema_index,
    patch_category,
    patch_product,
    read_products,
    search_products,
    validate_file,
)

console = Console()

DEFAULT_MODEL = "gemini-2.0-flash"

SYSTEM_PROMPT_TEMPLATE = """\
You are a shop configuration editor. You will receive a natural-language instruction
(in Chinese or English) and must make targeted edits to shop.json using the tools provided.

## Rules
1. ALWAYS call get_schema_index first to understand the data structure.
2. Use search_products or read_products (with filters) to load ONLY relevant products.
   Never try to load all products at once — use pagination (limit/offset) if needed.
3. Make edits using patch_product, batch_patch_products, or patch_category.
   - Only include fields that need to change in the patch — never the full product object.
   - Use batch_patch_products when the same change applies to many products (more efficient).
4. After all edits are done, call validate_file to confirm integrity.
5. When finished, reply with a concise summary (in the same language as the instruction):
   - What was changed
   - How many products/categories were affected
   - Validation result

## Available Tools
- get_schema_index: compact index of all products and categories
- search_products: in-memory full-text search (name, SKU, brand, tags)
- read_products: load full product objects (supports filter + pagination)
- patch_product: surgical patch on one product
- batch_patch_products: same patch on many products in one write
- patch_category: surgical patch on a category
- validate_file: verify JSON validity and referential integrity

## Current Shop Index
{index}
"""


# ---------------------------------------------------------------------------
# Tool schema definitions for Gemini
# ---------------------------------------------------------------------------

def _build_gemini_tools() -> list[types.Tool]:
    """Convert tool definitions to Gemini FunctionDeclaration format."""

    def schema(**kwargs) -> types.Schema:
        return types.Schema(**kwargs)

    decls = [
        types.FunctionDeclaration(
            name="get_schema_index",
            description=(
                "Returns a compact index of the entire shop.json: shop metadata, "
                "all categories, and a one-line summary of every product. "
                "Call this FIRST before making any edits."
            ),
            parameters=schema(type="OBJECT", properties={}),
        ),
        types.FunctionDeclaration(
            name="search_products",
            description=(
                "Full-text search against product name, SKU, brand, and tags. "
                "Returns matching product summaries (no file I/O). "
                "Use to identify IDs before loading full objects."
            ),
            parameters=schema(
                type="OBJECT",
                properties={"query": schema(type="STRING", description="Search term.")},
                required=["query"],
            ),
        ),
        types.FunctionDeclaration(
            name="read_products",
            description=(
                "Loads full product objects from shop.json for a filtered subset. "
                "Use filters to load only relevant products. Supports pagination."
            ),
            parameters=schema(
                type="OBJECT",
                properties={
                    "product_ids": schema(
                        type="ARRAY",
                        items=schema(type="STRING"),
                        description="Explicit product IDs to load.",
                    ),
                    "filter": schema(
                        type="OBJECT",
                        description=(
                            "Filter criteria. Supported keys: "
                            "category_id (str), status (str), "
                            "max_price (float), min_price (float), "
                            "tag (str), has_promo_tag (bool), "
                            "brand (str), min_inventory (int), max_inventory (int)."
                        ),
                    ),
                    "limit": schema(type="INTEGER", description="Max products to return. Default 20."),
                    "offset": schema(type="INTEGER", description="Pagination offset. Default 0."),
                },
            ),
        ),
        types.FunctionDeclaration(
            name="patch_product",
            description=(
                "Applies a surgical patch to a single product using JSON Merge Patch semantics. "
                "Only include fields that need to change — never the full product object."
            ),
            parameters=schema(
                type="OBJECT",
                properties={
                    "product_id": schema(type="STRING", description="Product ID, e.g. 'prod_00042'."),
                    "patch": schema(type="OBJECT", description="Fields to change."),
                },
                required=["product_id", "patch"],
            ),
        ),
        types.FunctionDeclaration(
            name="batch_patch_products",
            description=(
                "Applies the same patch to multiple products in a single file write. "
                "Use when the same change applies to many products."
            ),
            parameters=schema(
                type="OBJECT",
                properties={
                    "product_ids": schema(
                        type="ARRAY",
                        items=schema(type="STRING"),
                        description="List of product IDs to patch.",
                    ),
                    "patch": schema(type="OBJECT", description="Patch to apply to every product."),
                },
                required=["product_ids", "patch"],
            ),
        ),
        types.FunctionDeclaration(
            name="patch_category",
            description="Applies a surgical patch to a category object.",
            parameters=schema(
                type="OBJECT",
                properties={
                    "category_id": schema(type="STRING", description="Category ID to patch."),
                    "patch": schema(type="OBJECT", description="The patch to apply."),
                },
                required=["category_id", "patch"],
            ),
        ),
        types.FunctionDeclaration(
            name="validate_file",
            description=(
                "Validates that shop.json is well-formed JSON and that all internal "
                "references are intact. Always call this after finishing edits."
            ),
            parameters=schema(type="OBJECT", properties={}),
        ),
    ]
    return [types.Tool(function_declarations=decls)]


def _make_tool_handlers(
    index: ShopIndex,
    file_path: str,
    dry_run: bool,
) -> dict[str, Any]:
    def _wrap(fn):
        if dry_run:
            def wrapper(**kwargs):
                return {"dry_run": True, "note": "No changes written to disk."}
            return wrapper
        return fn

    return {
        "get_schema_index":     lambda **kw: get_schema_index(index),
        "search_products":      lambda **kw: search_products(index, **kw),
        "read_products":        lambda **kw: read_products(index, file_path, **kw),
        "patch_product":        _wrap(lambda **kw: patch_product(file_path, index, **kw)),
        "batch_patch_products": _wrap(lambda **kw: batch_patch_products(file_path, index, **kw)),
        "patch_category":       _wrap(lambda **kw: patch_category(file_path, index, **kw)),
        "validate_file":        lambda **kw: validate_file(file_path),
    }


# ---------------------------------------------------------------------------
# Agentic loop
# ---------------------------------------------------------------------------

def run_ai_edit(
    file_path: str,
    instruction: str,
    model: str = DEFAULT_MODEL,
    dry_run: bool = False,
    verbose: bool = False,
    max_turns: int = 20,
) -> dict:
    """Run the Gemini function-calling loop for a natural-language edit."""
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise EnvironmentError(
            "GEMINI_API_KEY not set. Copy .env.example to .env and add your key.\n"
            "Get a free key at: https://aistudio.google.com/apikey"
        )

    if dry_run:
        console.print("[yellow]DRY RUN — no changes will be written to disk[/yellow]")

    # Snapshot BEFORE any edits (skip for dry-run since nothing is written)
    pipeline_ctx = None if dry_run else begin_run(
        file_path, mode="ai", label=instruction[:40]
    )

    console.print(f"[dim]Building index from {file_path}...[/dim]")
    index = build_index(file_path)
    console.print(
        f"[dim]Index ready: {index.total_products} products, "
        f"{len(index.categories)} categories[/dim]"
    )

    client = genai.Client(api_key=api_key)
    tool_handlers = _make_tool_handlers(index, file_path, dry_run)
    system_prompt = SYSTEM_PROMPT_TEMPLATE.format(index=index_to_context_string(index))
    gemini_tools = _build_gemini_tools()

    chat = client.chats.create(
        model=model,
        config=types.GenerateContentConfig(
            system_instruction=system_prompt,
            tools=gemini_tools,
        ),
    )

    tool_call_log: list[dict] = []
    final_text = ""

    console.print(Panel(instruction, title="Instruction", border_style="blue"))

    # Send the initial user message
    response = chat.send_message(instruction)

    for turn in range(max_turns):
        # Collect function calls and text from this response
        fn_calls = []
        text_parts = []

        candidate = response.candidates[0] if response.candidates else None
        if candidate is None:
            break

        for part in candidate.content.parts:
            if part.function_call:
                fn_calls.append(part.function_call)
            elif part.text:
                text_parts.append(part.text)

        if text_parts:
            final_text = "\n".join(text_parts)
            if verbose:
                console.print(f"[green]Gemini:[/green] {final_text}")

        # No function calls → model is done
        if not fn_calls:
            break

        # Dispatch each function call and collect responses
        fn_response_parts = []
        for fc in fn_calls:
            args = dict(fc.args) if fc.args else {}

            if verbose:
                args_json = json.dumps(args, ensure_ascii=False, indent=2)
                console.print(
                    Panel(
                        Syntax(args_json, "json", theme="monokai"),
                        title=f"[cyan]Turn {turn+1} → {fc.name}[/cyan]",
                        border_style="cyan",
                    )
                )

            handler = tool_handlers.get(fc.name)
            if handler is None:
                result = {"error": f"Unknown function: {fc.name}"}
            else:
                try:
                    result = handler(**args)
                except Exception as exc:
                    result = {"error": str(exc)}

            if verbose:
                result_json = json.dumps(result, ensure_ascii=False, indent=2)
                if len(result_json) > 2000:
                    result_json = result_json[:2000] + "\n... (truncated)"
                console.print(
                    Panel(
                        Syntax(result_json, "json", theme="monokai"),
                        title=f"[green]Result ← {fc.name}[/green]",
                        border_style="green",
                    )
                )

            tool_call_log.append({
                "turn": turn + 1,
                "tool": fc.name,
                "args": args,
                "result_summary": _summarize_result(result),
            })

            fn_response_parts.append(
                types.Part(
                    function_response=types.FunctionResponse(
                        name=fc.name,
                        response=result,
                    )
                )
            )

        # Send all function responses back in one message
        response = chat.send_message(fn_response_parts)

    console.print(Panel(final_text or "(no text response)", title="Summary", border_style="green"))

    diff = None
    if pipeline_ctx is not None:
        diff = finish_run(pipeline_ctx)
        console.print(
            f"[dim]Run saved → data/runs/{diff['run_id']} "
            f"| diff changes: {diff['changed_count']}[/dim]"
        )

    return {
        "instruction": instruction,
        "model": model,
        "dry_run": dry_run,
        "turns": turn + 1,
        "tool_calls": tool_call_log,
        "summary": final_text,
        "run_id": diff["run_id"] if diff else None,
        "diff_changed_count": diff["changed_count"] if diff else None,
    }


def _summarize_result(result: dict) -> str:
    if "error" in result:
        return f"ERROR: {result['error']}"
    if "patched_count" in result:
        return f"patched {result['patched_count']} products"
    if "total_matching" in result:
        return f"{result.get('returned')}/{result['total_matching']} products returned"
    if "matches" in result:
        return f"{result['count']} matches"
    if "valid" in result:
        return f"valid={result['valid']}, products={result.get('product_count','?')}"
    if "index" in result:
        return f"index returned ({len(result['index'])} chars)"
    if result.get("success"):
        return f"ok, changed: {result.get('fields_changed', [])}"
    if result.get("dry_run"):
        return "dry-run (no write)"
    return json.dumps(result)[:80]
