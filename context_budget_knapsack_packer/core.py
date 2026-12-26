"""0/1 DP knapsack + quota-aware context budget packer."""
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


class BudgetPackError(ValueError):
    """Raised when budgets, pinned items, or category quotas are infeasible."""


@dataclass(frozen=True)
class ContextCandidate:
    """Single candidate chunk competing for context window space."""

    item_id: str
    category: str
    tokens: int
    utility: float
    pinned: bool = False

    def __post_init__(self) -> None:
        if not self.item_id:
            raise BudgetPackError("ContextCandidate.item_id cannot be empty")
        if self.tokens < 0:
            raise BudgetPackError(f"Negative token count for {self.item_id}")
        if self.utility < 0:
            raise BudgetPackError(f"Negative utility for {self.item_id}")


@dataclass(frozen=True)
class CategoryQuota:
    """Per-category constraints enforced during packing."""

    min_items: int = 0
    max_items: Optional[int] = None
    max_tokens: Optional[int] = None


@dataclass(frozen=True)
class DroppedItem:
    """Diagnostic record explaining why a candidate was excluded."""

    item_id: str
    category: str
    tokens: int
    utility: float
    reason: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "item_id": self.item_id,
            "category": self.category,
            "tokens": self.tokens,
            "utility": round(self.utility, 4),
            "reason": self.reason,
        }


@dataclass(frozen=True)
class PackingResult:
    """Final packed context manifest and utilization diagnostics."""

    max_tokens: int
    used_tokens: int
    slack_tokens: int
    total_utility: float
    selected: Tuple[ContextCandidate, ...]
    dropped: Tuple[DroppedItem, ...]
    category_tokens: Dict[str, int]
    category_counts: Dict[str, int]

    @property
    def utilization(self) -> float:
        return (self.used_tokens / self.max_tokens) if self.max_tokens > 0 else 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "max_tokens": self.max_tokens,
            "used_tokens": self.used_tokens,
            "slack_tokens": self.slack_tokens,
            "utilization": round(self.utilization, 4),
            "total_utility": round(self.total_utility, 4),
            "selected_ids": [c.item_id for c in self.selected],
            "selected": [
                {
                    "item_id": c.item_id,
                    "category": c.category,
                    "tokens": c.tokens,
                    "utility": c.utility,
                    "pinned": c.pinned,
                }
                for c in self.selected
            ],
            "dropped": [d.to_dict() for d in self.dropped],
            "category_tokens": self.category_tokens,
            "category_counts": self.category_counts,
        }


def _dp_knapsack_select(
    pool: Sequence[ContextCandidate],
    capacity: int,
    max_dp_states: int = 2048,
) -> List[int]:
    """Return indices in `pool` maximizing total utility within `capacity`."""
    if capacity <= 0 or not pool:
        return []

    step = max(1, (capacity + max_dp_states - 1) // max_dp_states)
    scaled_cap = capacity // step
    if scaled_cap <= 0:
        return []

    dp_val = [-1.0] * (scaled_cap + 1)
    dp_val[0] = 0.0
    dp_tok = [0] * (scaled_cap + 1)
    chosen_sets: List[Tuple[int, ...]] = [() for _ in range(scaled_cap + 1)]

    for idx, item in enumerate(pool):
        if item.tokens > capacity:
            continue
        w = max(1, (item.tokens + step - 1) // step) if item.tokens > 0 else 0
        if w > scaled_cap:
            continue
        for c in range(scaled_cap, w - 1, -1):
            if dp_val[c - w] < 0:
                continue
            cand_tok = dp_tok[c - w] + item.tokens
            if cand_tok > capacity:
                continue
            cand_val = dp_val[c - w] + item.utility
            if cand_val > dp_val[c] + 1e-12 or (
                abs(cand_val - dp_val[c]) <= 1e-12 and cand_tok < dp_tok[c]
            ):
                dp_val[c] = cand_val
                dp_tok[c] = cand_tok
                chosen_sets[c] = chosen_sets[c - w] + (idx,)

    best_c = max(range(scaled_cap + 1), key=lambda c: (dp_val[c], -dp_tok[c]))
    selected_indices = list(chosen_sets[best_c])
    selected_set = set(selected_indices)

    used = sum(pool[i].tokens for i in selected_indices)
    remaining_idxs = [i for i in range(len(pool)) if i not in selected_set]
    remaining_idxs.sort(
        key=lambda i: (pool[i].utility / max(1, pool[i].tokens), pool[i].utility),
        reverse=True,
    )
    for i in remaining_idxs:
        if used + pool[i].tokens <= capacity:
            selected_indices.append(i)
            used += pool[i].tokens

    return sorted(selected_indices)


def _coerce_candidates(items: Iterable[Any]) -> List[ContextCandidate]:
    result: List[ContextCandidate] = []
    seen_ids = set()
    for idx, item in enumerate(items):
        cand = item if isinstance(item, ContextCandidate) else ContextCandidate(
            item_id=str(item["item_id"]),
            category=str(item["category"]),
            tokens=int(item["tokens"]),
            utility=float(item["utility"]),
            pinned=bool(item.get("pinned", False)),
        )
        if cand.item_id in seen_ids:
            raise BudgetPackError(f"Duplicate item_id '{cand.item_id}' at index {idx}")
        seen_ids.add(cand.item_id)
        result.append(cand)
    return result


def pack_context_budget(
    candidates: Iterable[Any],
    max_tokens: int,
    quotas: Optional[Dict[str, CategoryQuota]] = None,
) -> PackingResult:
    """Optimally pack context candidates into `max_tokens` honoring pins and quotas."""
    if max_tokens <= 0:
        raise BudgetPackError("max_tokens must be positive")

    items = _coerce_candidates(candidates)
    quota_map: Dict[str, CategoryQuota] = quotas or {}

    selected: List[ContextCandidate] = []
    selected_ids = set()
    cat_tokens: Dict[str, int] = {}
    cat_counts: Dict[str, int] = {}
    used_tokens = 0

    def _fits_quota(cand: ContextCandidate) -> Optional[str]:
        q = quota_map.get(cand.category)
        if not q:
            return None
        cnt = cat_counts.get(cand.category, 0)
        tok = cat_tokens.get(cand.category, 0)
        if q.max_items is not None and cnt + 1 > q.max_items:
            return "category_max_items"
        if q.max_tokens is not None and tok + cand.tokens > q.max_tokens:
            return "category_max_tokens"
        return None

    def _add(cand: ContextCandidate) -> None:
        nonlocal used_tokens
        selected.append(cand)
        selected_ids.add(cand.item_id)
        used_tokens += cand.tokens
        cat_tokens[cand.category] = cat_tokens.get(cand.category, 0) + cand.tokens
        cat_counts[cand.category] = cat_counts.get(cand.category, 0) + 1

    for cand in items:
        if cand.pinned:
            reason = _fits_quota(cand)
            if reason is not None:
                raise BudgetPackError(f"Pinned item '{cand.item_id}' violates {reason}")
            if used_tokens + cand.tokens > max_tokens:
                raise BudgetPackError(
                    f"Pinned items require {used_tokens + cand.tokens} tokens, exceeding max_tokens={max_tokens}"
                )
            _add(cand)

    for cat, q in quota_map.items():
        if q.min_items <= 0:
            continue
        while cat_counts.get(cat, 0) < q.min_items:
            avail = [
                c for c in items
                if c.item_id not in selected_ids and c.category == cat and _fits_quota(c) is None
                and used_tokens + c.tokens <= max_tokens
            ]
            if not avail:
                raise BudgetPackError(
                    f"Cannot satisfy min_items={q.min_items} for category '{cat}' within budget"
                )
            avail.sort(key=lambda c: (c.utility / max(1, c.tokens), c.utility), reverse=True)
            _add(avail[0])

    remaining = [c for c in items if c.item_id not in selected_ids]
    eligible: List[ContextCandidate] = []
    pre_dropped: Dict[str, str] = {}

    rem_budget = max_tokens - used_tokens
    for cand in sorted(remaining, key=lambda c: (c.utility / max(1, c.tokens), c.utility), reverse=True):
        q_reason = _fits_quota(cand)
        if q_reason is not None:
            pre_dropped[cand.item_id] = q_reason
        elif cand.tokens > rem_budget:
            pre_dropped[cand.item_id] = "budget_exceeded"
        else:
            eligible.append(cand)

    chosen_idxs = _dp_knapsack_select(eligible, rem_budget)
    for idx in chosen_idxs:
        cand = eligible[idx]
        q_reason = _fits_quota(cand)
        if q_reason is not None:
            pre_dropped[cand.item_id] = q_reason
            continue
        if used_tokens + cand.tokens <= max_tokens:
            _add(cand)
        else:
            pre_dropped[cand.item_id] = "budget_exceeded"

    for cand in sorted(eligible, key=lambda c: (c.utility / max(1, c.tokens), c.utility), reverse=True):
        if cand.item_id in selected_ids or cand.item_id in pre_dropped:
            continue
        if _fits_quota(cand) is None and used_tokens + cand.tokens <= max_tokens:
            _add(cand)

    dropped: List[DroppedItem] = []
    for cand in items:
        if cand.item_id not in selected_ids:
            reason = pre_dropped.get(cand.item_id) or _fits_quota(cand) or "dominated_utility"
            dropped.append(
                DroppedItem(
                    item_id=cand.item_id,
                    category=cand.category,
                    tokens=cand.tokens,
                    utility=cand.utility,
                    reason=reason,
                )
            )

    total_utility = sum(c.utility for c in selected)
    return PackingResult(
        max_tokens=max_tokens,
        used_tokens=used_tokens,
        slack_tokens=max_tokens - used_tokens,
        total_utility=total_utility,
        selected=tuple(selected),
        dropped=tuple(dropped),
        category_tokens=cat_tokens,
        category_counts=cat_counts,
    )
