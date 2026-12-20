import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from pathlib import Path
from random import Random

from ledgerbridge.cases import CaseStore, Conflict
from ledgerbridge.reconcile import Batch, reconcile
from ledgerbridge.scenarios import sample


class VarianceTests(unittest.TestCase):
    def test_duplicate_keeps_amount_unknown_but_explains_variance(self):
        report = reconcile(sample())
        row = next(r for r in report["results"] if r["reference"] == "PAY-005")
        self.assertIsNone(row["difference_minor"])
        self.assertEqual(row["variance_by_currency"], {"USD": 7035})

    def test_cross_currency_has_two_separate_legs(self):
        report = reconcile(sample("mixed_currency"))
        row = next(r for r in report["results"] if r["reference"] == "PAY-016")
        self.assertEqual(row["variance_by_currency"], {"EUR": 19839, "USD": -19839})
        self.assertIsNone(row["difference_minor"])

    def test_variance_is_conserved_under_subsampling_and_reordering(self):
        rng = Random(17)
        source = sample("mixed_currency")
        for _ in range(200):
            batch = Batch(**{
                name: rng.sample(rows, rng.randrange(len(rows) + 1))
                for name, rows in (("ledger", source.ledger), ("settlement", source.settlement))
            })
            report = reconcile(batch)
            for code, totals in report["totals"].items():
                self.assertEqual(totals["variance_minor"], sum(
                    row["variance_by_currency"].get(code, 0) for row in report["results"]
                    if row["status"] == "exception"
                ))

    def test_invalid_arithmetic_is_visible_inside_duplicate_group(self):
        data = sample()
        next(r for r in data.settlement if r.row_id == "S-DUP-005").net_minor += 1
        row = next(r for r in reconcile(data)["results"] if r["reference"] == "PAY-005")
        self.assertIn("settlement_arithmetic", row["reasons"])


class AuditTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = CaseStore(str(Path(directory.name) / "test.sqlite"))
        self.token = self.store.create()
        self.cid = "CASE-101"

    def valid(self):
        return self.store.audit(self.token, self.cid)["integrity_valid"]

    def change(self, sql):
        with self.store.connect() as db:
            db.execute(sql + " AND workspace=?", (self.store.identity(self.token),))

    def test_missing_tail(self):
        self.store.advance(self.token, self.cid, 0, "start", [])
        self.change("DELETE FROM audit WHERE case_id='CASE-101' AND sequence=1")
        self.assertFalse(self.valid())

    def test_empty_trail(self):
        self.change("DELETE FROM audit WHERE case_id='CASE-101'")
        self.assertFalse(self.valid())

    def test_case_divergence(self):
        self.change("UPDATE cases SET status='closed' WHERE id='CASE-101'")
        self.assertFalse(self.valid())

    def test_malformed_event(self):
        self.change("UPDATE audit SET event='{' WHERE case_id='CASE-101'")
        self.assertFalse(self.valid())

    def test_concurrent_writers(self):
        def start(_):
            try:
                self.store.advance(self.token, self.cid, 0, "start", [])
                return True
            except Conflict:
                return False
        with ThreadPoolExecutor(8) as pool:
            self.assertEqual(sum(pool.map(start, range(8))), 1)
        self.assertTrue(self.valid())
        self.assertEqual(len(self.store.audit(self.token, self.cid)["events"]), 2)

    def test_deadlines_relative_to_workspace(self):
        today = datetime.now(timezone.utc).date()
        case = next(c for c in self.store.cases(self.token) if c["id"] == self.cid)
        self.assertEqual(case["deadline"], (today + timedelta(days=3)).isoformat())
