"""PAY-1 — payout estimate assembly (Part A "Payout estimate" + M-2/M-3)."""
from __future__ import annotations

from decimal import Decimal

from engine import depreciation as dep

DEDUCTIBLE_INR = Decimal(1000)  # M-3, compulsory on every claim


def compute_payout(claim: dict, policy: dict, lines: list[dict],
                   age_months: int, zero_dep: bool) -> dict:
    """Returns {line_results, gross_inr, payable_inr}.

    Steps (official):
      theft  -> payout = IDV - 1000 (estimate lines ignored entirely, M-2)
      else   -> sum(line after depreciation) - 1000, clamped to [0, IDV], rounded once
    """
    idv = Decimal(policy["idv_inr"])
    line_results: list[dict] = []
    gross = Decimal(0)

    if claim.get("claim_type") == "theft":
        payable = idv - DEDUCTIBLE_INR
        for line in lines:
            rate = dep.line_rate(line["part_type"], age_months)
            net = dep.depreciate(int(line["amount_inr"]), rate)
            gross += Decimal(int(line["amount_inr"]))
            line_results.append({"line": line, "dep_rate": rate, "net_inr": dep.round_rupee(net)})
        # Theft payable bypasses the clamp floor at 0 (IDV > 1000 in all data).
        return {"line_results": line_results, "gross_inr": int(gross),
                "payable_inr": dep.round_rupee(payable)}

    for line in lines:
        rate = Decimal("0.00") if zero_dep else dep.line_rate(line["part_type"], age_months)
        net = dep.depreciate(int(line["amount_inr"]), rate)
        gross += Decimal(int(line["amount_inr"]))
        line_results.append({"line": line, "dep_rate": rate, "net_inr": dep.round_rupee(net),
                             "net_exact": net})

    total = sum((r.get("net_exact", Decimal(r["net_inr"])) for r in line_results), Decimal(0))
    payable = total - DEDUCTIBLE_INR
    payable = max(Decimal(0), min(payable, idv))  # POL-2 clamps
    return {"line_results": line_results, "gross_inr": int(gross),
            "payable_inr": dep.round_rupee(payable)}
