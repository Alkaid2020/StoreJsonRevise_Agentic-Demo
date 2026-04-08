#!/usr/bin/env python3
"""
shop-config-editor — CLI entry point

Usage:
  python main.py generate [--output PATH] [--products N] [--seed N]
  python main.py rule     --rule NAME [options] [--file PATH]
  python main.py ai       --instruction TEXT [--file PATH] [--dry-run] [--verbose] [--model M]
  python main.py validate [--file PATH]
"""

import argparse
import json
import sys
from pathlib import Path

from dotenv import load_dotenv
from rich.console import Console
from rich.table import Table

load_dotenv()
console = Console()

DEFAULT_FILE = "data/shop.json"


# ---------------------------------------------------------------------------
# generate
# ---------------------------------------------------------------------------

def cmd_generate(args):
    from shop_editor.generate import generate_shop
    generate_shop(
        num_products=args.products,
        seed=args.seed,
        output_path=args.output,
    )
    # Verify both files exist
    json_p = Path(args.output)
    csv_p  = json_p.with_suffix(".csv")
    if csv_p.exists():
        console.print(f"[dim]Also wrote {csv_p}[/dim]")


# ---------------------------------------------------------------------------
# rule
# ---------------------------------------------------------------------------

def cmd_rule(args):
    from shop_editor.rule_editor import apply_rule

    kwargs = {}
    if args.percent is not None:
        kwargs["percent"] = args.percent
    if args.category:
        kwargs["category_id"] = args.category
    if args.status:
        kwargs["status"] = args.status
    if args.max_price is not None:
        kwargs["max_price"] = args.max_price
    if args.min_price is not None:
        kwargs["min_price"] = args.min_price
    if args.tag:
        kwargs["tag"] = args.tag

    try:
        result = apply_rule(args.file, args.rule, **kwargs)
    except (ValueError, FileNotFoundError) as exc:
        console.print(f"[red]Error:[/red] {exc}")
        sys.exit(1)

    table = Table(title=f"Rule: {result['rule']}", show_header=False)
    table.add_column("Key", style="cyan")
    table.add_column("Value")
    table.add_row("Modified",          str(result["modified"]))
    table.add_row("Skipped",           str(result["skipped"]))
    table.add_row("Diff changes",      str(result.get("diff_changed_count", "?")))
    table.add_row("Validation",        result["validation"])
    table.add_row("Run ID",            result.get("run_id", "?"))
    if result.get("details"):
        for k, v in result["details"].items():
            table.add_row(str(k), str(v))
    console.print(table)
    console.print(f"[dim]Run saved → data/runs/{result.get('run_id')}[/dim]")


# ---------------------------------------------------------------------------
# ai
# ---------------------------------------------------------------------------

def cmd_ai(args):
    from shop_editor.ai_editor import run_ai_edit

    try:
        result = run_ai_edit(
            file_path=args.file,
            instruction=args.instruction,
            model=args.model,
            dry_run=args.dry_run,
            verbose=args.verbose,
            max_turns=args.max_turns,
        )
    except EnvironmentError as exc:
        console.print(f"[red]Error:[/red] {exc}")
        sys.exit(1)
    except FileNotFoundError as exc:
        console.print(f"[red]Error:[/red] {exc}")
        sys.exit(1)

    if args.log:
        log_path = Path(args.log)
        log_path.write_text(
            json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        console.print(f"[dim]Tool call log written to {args.log}[/dim]")

    # Print tool call summary table
    if result["tool_calls"]:
        table = Table(title="Tool Calls", show_lines=True)
        table.add_column("Turn", style="dim", width=5)
        table.add_column("Tool", style="cyan")
        table.add_column("Result")
        for tc in result["tool_calls"]:
            table.add_row(str(tc["turn"]), tc["tool"], tc["result_summary"])
        console.print(table)

    console.print(
        f"\n[dim]Turns: {result['turns']} | "
        f"Tool calls: {len(result['tool_calls'])} | "
        f"Model: {result['model']}[/dim]"
    )


# ---------------------------------------------------------------------------
# validate
# ---------------------------------------------------------------------------

def cmd_validate(args):
    from shop_editor.tools import validate_file
    from shop_editor.pipeline import validate_diff

    if args.run:
        # Validate a specific run directory's diff
        result = validate_diff(args.run)
        if result["valid"]:
            console.print(
                f"[green]DIFF VALID[/green] — "
                f"run_id={result['run_id']} | "
                f"mode={result['mode']} | "
                f"changes={result['changed_count']}"
            )
        else:
            console.print(f"[red]DIFF INVALID[/red] — run: {args.run}")
            for err in result["errors"]:
                console.print(f"  • {err}")
            sys.exit(1)
    elif args.latest:
        # Find and validate the most recently created run
        runs_dir = Path(args.file).parent / "runs"
        if not runs_dir.exists() or not list(runs_dir.iterdir()):
            console.print("[yellow]No runs found yet.[/yellow]")
            sys.exit(0)
        latest_run = max(runs_dir.iterdir(), key=lambda p: p.name)
        result = validate_diff(str(latest_run))
        if result["valid"]:
            console.print(
                f"[green]DIFF VALID[/green] (latest run) — "
                f"run_id={result['run_id']} | "
                f"changes={result['changed_count']}"
            )
        else:
            console.print(f"[red]DIFF INVALID[/red] — {latest_run.name}")
            for err in result["errors"]:
                console.print(f"  • {err}")
            sys.exit(1)
    else:
        # Default: validate shop.json integrity
        result = validate_file(args.file)
        if result["valid"]:
            console.print(
                f"[green]VALID[/green] — "
                f"{result['product_count']} products, "
                f"{result['category_count']} categories"
            )
        else:
            console.print(f"[red]INVALID[/red]")
            for err in result["errors"]:
                console.print(f"  • {err}")
            sys.exit(1)


# ---------------------------------------------------------------------------
# Argument parser
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="shop-editor",
        description="AI-powered shop JSON config editor",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # --- generate ---
    p_gen = sub.add_parser("generate", help="Generate mock shop.json data")
    p_gen.add_argument("--output",   default=DEFAULT_FILE, help="Output path (default: data/shop.json)")
    p_gen.add_argument("--products", type=int, default=250, help="Number of products (default: 250)")
    p_gen.add_argument("--seed",     type=int, default=42,  help="Random seed (default: 42)")

    # --- rule ---
    p_rule = sub.add_parser("rule", help="Apply a rule-based batch update")
    p_rule.add_argument("--file",      default=DEFAULT_FILE, help="Path to shop.json")
    p_rule.add_argument(
        "--rule", required=True,
        choices=[
            "increase_prices", "decrease_prices", "set_status",
            "add_promo_tag", "remove_promo_tag",
            "deactivate_out_of_stock", "reindex_seo",
        ],
        help="Rule to apply",
    )
    p_rule.add_argument("--percent",   type=float, help="Percentage for price rules")
    p_rule.add_argument("--category",  help="Category ID for set_status")
    p_rule.add_argument("--status",    help="New status for set_status")
    p_rule.add_argument("--max-price", dest="max_price", type=float, help="Max price filter")
    p_rule.add_argument("--min-price", dest="min_price", type=float, help="Min price filter")
    p_rule.add_argument("--tag",       help="Promo tag string")

    # --- ai ---
    p_ai = sub.add_parser("ai", help="Apply a natural-language edit using Claude")
    p_ai.add_argument("--file",        default=DEFAULT_FILE, help="Path to shop.json")
    p_ai.add_argument("--instruction", required=True, help="What to change (Chinese or English)")
    p_ai.add_argument("--model",       default="gemini-3-flash-preview", help="Gemini model ID")
    p_ai.add_argument("--dry-run",     action="store_true", help="Show tool calls without writing")
    p_ai.add_argument("--verbose",     action="store_true", help="Print each tool call + result")
    p_ai.add_argument("--max-turns",   dest="max_turns", type=int, default=20)
    p_ai.add_argument("--log",         help="Write tool call log to this JSON file")

    # --- validate ---
    p_val = sub.add_parser("validate", help="Validate shop.json or a run's diff")
    p_val.add_argument("--file",   default=DEFAULT_FILE, help="Path to shop.json")
    p_val.add_argument("--run",    help="Validate a specific run dir (e.g. data/runs/20260407_...)")
    p_val.add_argument("--latest", action="store_true", help="Validate the most recent run's diff")

    return parser


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = build_parser()
    args = parser.parse_args()

    handlers = {
        "generate": cmd_generate,
        "rule":     cmd_rule,
        "ai":       cmd_ai,
        "validate": cmd_validate,
    }
    handlers[args.command](args)


if __name__ == "__main__":
    main()
