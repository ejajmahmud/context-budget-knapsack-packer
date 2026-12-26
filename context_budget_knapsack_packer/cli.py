"""CLI entrypoint for context-budget-knapsack-packer."""
import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

from .core import BudgetPackError, CategoryQuota, ContextCandidate, pack_context_budget


def _demo_payload() -> dict:
    return {
        "max_tokens": 1600,
        "quotas": {"tool": {"min_items": 1, "max_tokens": 600}, "memory": {"max_items": 2}},
        "candidates": [
            {"item_id": "system-prompt", "category": "system", "tokens": 220, "utility": 1.0, "pinned": True},
            {"item_id": "core.py", "category": "file", "tokens": 750, "utility": 0.91},
            {"item_id": "search_tool", "category": "tool", "tokens": 310, "utility": 0.82},
            {"item_id": "write_tool", "category": "tool", "tokens": 340, "utility": 0.65},
            {"item_id": "episodic-tip", "category": "memory", "tokens": 180, "utility": 0.74},
            {"item_id": "legacy.log", "category": "file", "tokens": 600, "utility": 0.30},
        ],
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="context-budget-knapsack-packer",
        description="Pack ranked context items into a strict token budget via DP knapsack.",
    )
    parser.add_argument("--demo", action="store_true", help="Run built-in packing demo")
    parser.add_argument("--input", type=str, help="Path to JSON file with max_tokens, candidates, optional quotas")
    args = parser.parse_args(argv)

    try:
        if args.demo:
            raw = _demo_payload()
        elif args.input:
            raw = json.loads(Path(args.input).read_text(encoding="utf-8"))
        else:
            parser.error("Provide --input <file.json> or --demo")

        quotas = {
            k: CategoryQuota(**v) for k, v in (raw.get("quotas") or {}).items()
        }
        candidates = [ContextCandidate(**c) for c in raw["candidates"]]
        result = pack_context_budget(candidates, max_tokens=int(raw["max_tokens"]), quotas=quotas)
        out = result.to_dict()
        if args.demo:
            out = {"demo": True, "result": out}
        print(json.dumps(out, indent=2))
        return 0
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError, BudgetPackError) as exc:
        print(json.dumps({"error": str(exc)}, indent=2), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
