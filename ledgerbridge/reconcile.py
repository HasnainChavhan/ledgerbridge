"""Deterministic, side-effect-free reconciliation of card clearing and settlement."""
from collections import defaultdict
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Currency = Literal["USD", "INR", "EUR"]
Kind = Literal["charge", "refund", "chargeback"]
Ref = Annotated[str, Field(pattern=r"^PAY-[A-Z0-9-]{1,35}$")]
RowID = Annotated[str, Field(pattern=r"^[LS]-[A-Z0-9-]{1,35}$")]
Minor = Annotated[int, Field(strict=True, ge=0, le=100_000_000)]
SignedMinor = Annotated[int, Field(strict=True, ge=-100_000_000, le=100_000_000)]

class LedgerEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    row_id: RowID
    reference: Ref
    currency: Currency
    kind: Kind
    amount_minor: Minor
    fee_minor: Minor

    @property
    def gross(self) -> int:
        return self.amount_minor if self.kind == "charge" else -self.amount_minor

    @property
    def net(self) -> int:
        return self.gross - self.fee_minor

class SettlementEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    row_id: RowID
    reference: Ref
    currency: Currency
    gross_minor: SignedMinor
    fee_minor: Minor
    net_minor: SignedMinor

class Batch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ledger: list[LedgerEntry] = Field(max_length=500)
    settlement: list[SettlementEntry] = Field(max_length=500)

    @model_validator(mode="after")
    def unique_row_ids(self):
        for rows, prefix in ((self.ledger, "L-"), (self.settlement, "S-")):
            ids = [row.row_id for row in rows]
            if any(not row_id.startswith(prefix) for row_id in ids):
                raise ValueError("Row IDs must identify the correct source")
            if len(ids) != len(set(ids)):
                raise ValueError("Duplicate source row ID")
        return self

def reconcile(batch: Batch) -> dict:
    """Group by payment reference, never auto-match ambiguous duplicates.
    
    Totals are independently computed by currency, not summed across FX.
    All amounts are signed integer minor units. No tolerance or fuzzy matches.
    """
    led, sett = defaultdict(list), defaultdict(list)
    totals = defaultdict(lambda: {"expected_minor": 0, "actual_minor": 0})
    for row in batch.ledger:
        led[row.reference].append(row)
        totals[row.currency]["expected_minor"] += row.net
    for row in batch.settlement:
        sett[row.reference].append(row)
        totals[row.currency]["actual_minor"] += row.net_minor
    results = []
    for ref in sorted(led.keys() | sett.keys()):
        left, right = led[ref], sett[ref]
        reasons = []
        if len(left) > 1: reasons.append("duplicate_ledger_reference")
        if len(right) > 1: reasons.append("duplicate_settlement_reference")
        if not left: reasons.append("missing_ledger")
        if not right: reasons.append("missing_settlement")
        l = left[0] if len(left) == 1 else None
        r = right[0] if len(right) == 1 else None
        if any(row.gross_minor - row.fee_minor != row.net_minor for row in right):
            reasons.append("settlement_arithmetic")
        if l and r:
            if l.currency != r.currency: reasons.append("currency_mismatch")
            else:
                if l.gross != r.gross_minor: reasons.append("gross_mismatch")
                if l.fee_minor != r.fee_minor: reasons.append("fee_mismatch")
                if l.net != r.net_minor: reasons.append("net_mismatch")
        # Attribute every row once, even when a pairwise comparison is ambiguous.
        impact = defaultdict(int)
        for entry in left:
            impact[entry.currency] -= entry.net
        for entry in right:
            impact[entry.currency] += entry.net_minor
        results.append({
            "variance_by_currency": dict(sorted(impact.items())),
            "reference": ref,
            # A balanced currency is still present, even if its variance is zero.
            "currency": next(iter(impact)) if len(impact) == 1 else None,
            "ledger_currency": l.currency if l else None,
            "settlement_currency": r.currency if r else None,
            "expected_minor": l.net if l else None,
            "actual_minor": r.net_minor if r else None,
            "difference_minor": r.net_minor-l.net if l and r and l.currency == r.currency else None,
            "kind": l.kind if l else None,
            "status": "exception" if reasons else "matched",
            "reasons": reasons,
            "ledger_rows": sorted(x.row_id for x in left),
            "settlement_rows": sorted(x.row_id for x in right),
        })
    for value in totals.values():
        value["variance_minor"] = value["actual_minor"] - value["expected_minor"]
    matched = sum(x["status"]=="matched" for x in results)
    return {"counts":{"references":len(results),"ledger_rows":len(batch.ledger),
            "settlement_rows":len(batch.settlement),"matched":matched,
            "exceptions":len(results)-matched}, "totals": dict(sorted(totals.items())),
            "results":results}
