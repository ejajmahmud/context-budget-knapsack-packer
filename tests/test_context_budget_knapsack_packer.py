"""Unit tests for context-budget-knapsack-packer."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from context_budget_knapsack_packer import (
    BudgetPackError,
    CategoryQuota,
    ContextCandidate,
    pack_context_budget,
)
from context_budget_knapsack_packer.cli import main as cli_main


class TestContextBudgetKnapsackPacker(unittest.TestCase):
    def test_dp_beats_greedy_ratio_on_classic_knapsack_instance(self) -> None:
        items = [
            ContextCandidate("trap", "file", tokens=60, utility=100.0),
            ContextCandidate("a", "file", tokens=50, utility=75.0),
            ContextCandidate("b", "file", tokens=50, utility=75.0),
        ]
        res = pack_context_budget(items, max_tokens=100)
        self.assertEqual(res.used_tokens, 100)
        self.assertAlmostEqual(res.total_utility, 150.0)
        self.assertEqual({c.item_id for c in res.selected}, {"a", "b"})

    def test_pinned_items_always_included_and_budget_checked(self) -> None:
        items = [
            ContextCandidate("pin", "system", tokens=400, utility=0.1, pinned=True),
            ContextCandidate("opt", "file", tokens=300, utility=50.0),
        ]
        res = pack_context_budget(items, max_tokens=500)
        self.assertEqual([c.item_id for c in res.selected], ["pin"])

        with self.assertRaises(BudgetPackError):
            pack_context_budget(items, max_tokens=300)

    def test_enforces_min_items_and_max_tokens_quotas(self) -> None:
        items = [
            ContextCandidate("f1", "file", tokens=400, utility=9.0),
            ContextCandidate("f2", "file", tokens=400, utility=8.0),
            ContextCandidate("t1", "tool", tokens=250, utility=2.0),
            ContextCandidate("t2", "tool", tokens=250, utility=1.5),
        ]
        quotas = {
            "tool": CategoryQuota(min_items=1, max_tokens=300),
            "file": CategoryQuota(max_items=1),
        }
        res = pack_context_budget(items, max_tokens=1000, quotas=quotas)
        self.assertEqual(res.category_counts["tool"], 1)
        self.assertEqual(res.category_counts["file"], 1)
        reasons = {d.item_id: d.reason for d in res.dropped}
        self.assertEqual(reasons["f2"], "category_max_items")
        self.assertEqual(reasons["t2"], "category_max_tokens")

    def test_infeasible_min_quota_raises_error(self) -> None:
        items = [ContextCandidate("f1", "file", tokens=100, utility=1.0)]
        with self.assertRaises(BudgetPackError):
            pack_context_budget(items, max_tokens=500, quotas={"tool": CategoryQuota(min_items=1)})

    def test_rejects_duplicate_ids_and_non_positive_budget(self) -> None:
        with self.assertRaises(BudgetPackError):
            pack_context_budget([], max_tokens=0)
        with self.assertRaises(BudgetPackError):
            pack_context_budget(
                [ContextCandidate("dup", "file", 10, 1.0), ContextCandidate("dup", "file", 20, 2.0)],
                max_tokens=100,
            )

    def test_cli_demo_and_input(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["--demo"])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertTrue(data["demo"])
        self.assertLessEqual(data["result"]["used_tokens"], 1600)

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "budget.json"
            p.write_text(
                json.dumps({
                    "max_tokens": 500,
                    "candidates": [
                        {"item_id": "s1", "category": "system", "tokens": 100, "utility": 1.0, "pinned": True},
                        {"item_id": "c1", "category": "file", "tokens": 350, "utility": 0.9},
                    ],
                }),
                encoding="utf-8",
            )
            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = cli_main(["--input", str(p)])
            self.assertEqual(rc2, 0)
            out = json.loads(buf2.getvalue())
            self.assertEqual(out["used_tokens"], 450)
