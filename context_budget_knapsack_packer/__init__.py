"""Optimal context-window packer using pinned reservation, quotas, and 0/1 DP knapsack."""
from .core import (
    BudgetPackError,
    CategoryQuota,
    ContextCandidate,
    DroppedItem,
    PackingResult,
    pack_context_budget,
)

__version__ = "0.1.0"
__all__ = [
    "BudgetPackError",
    "CategoryQuota",
    "ContextCandidate",
    "DroppedItem",
    "PackingResult",
    "pack_context_budget",
]
