"""Fictional reproducible scenarios. No card numbers, PII, or real credentials."""
from .reconcile import Batch, LedgerEntry, SettlementEntry

def sample(mode: str = "exceptions") -> Batch:
    if mode not in ("clean", "exceptions", "mixed_currency"):
        raise ValueError("Unknown scenario")
    ledger, settlement = [], []
    for i in range(1, 25):
        currency = "INR" if mode == "mixed_currency" and i % 3 == 0 else "USD"
        kind = "refund" if i % 9 == 0 else ("chargeback" if i == 23 else "charge")
        amount = 1250 + i * 1175
        fee = 35 + i * 11
        row = LedgerEntry(row_id=f"L-{i:03}", reference=f"PAY-{i:03}",
                          currency=currency, kind=kind, amount_minor=amount, fee_minor=fee)
        ledger.append(row)
        if mode != "clean" and i == 8:
            continue
        settled = SettlementEntry(row_id=f"S-{i:03}",reference=row.reference,currency=currency,
                          gross_minor=row.gross,fee_minor=fee,net_minor=row.net)
        if mode != "clean" and i == 13:
            settled = settled.model_copy(update={"fee_minor":fee+120,"net_minor":row.net-120})
        if mode == "mixed_currency" and i == 16:
            settled = settled.model_copy(update={"currency":"EUR"})
        if mode != "clean" and i == 20:
            settled = settled.model_copy(update={"net_minor":row.net+500})
        settlement.append(settled)
        if mode != "clean" and i == 5:
            settlement.append(settled.model_copy(update={"row_id":"S-DUP-005"}))
    if mode != "clean":
        settlement.append(SettlementEntry(row_id="S-999",reference="PAY-999",currency="USD",
                               gross_minor=8600,fee_minor=200,net_minor=8400))
    return Batch(ledger=ledger,settlement=settlement)
