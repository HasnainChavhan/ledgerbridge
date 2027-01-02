import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient
from pydantic import ValidationError
from ledgerbridge.app import create_app
from ledgerbridge.reconcile import Batch, reconcile
from ledgerbridge.scenarios import sample
from ledgerbridge.cases import CaseStore, Conflict, Missing

class ReconciliationTests(unittest.TestCase):
    def test_clean_exact_match(self):
        r=reconcile(sample("clean"))
        self.assertEqual(r["counts"]["matched"],24)
        self.assertEqual(r["counts"]["exceptions"],0)
        self.assertEqual(r["totals"]["USD"]["variance_minor"],0)
    def test_exception_reasons(self):
        r=reconcile(sample())
        results={x["reference"]:x for x in r["results"]}
        self.assertEqual(r["counts"]["exceptions"],5)
        self.assertIn("duplicate_settlement_reference", results["PAY-005"]["reasons"])
        self.assertIn("missing_settlement",results["PAY-008"]["reasons"])
        self.assertIn("fee_mismatch",results["PAY-013"]["reasons"])
        self.assertIn("settlement_arithmetic",results["PAY-020"]["reasons"])
        self.assertIn("missing_ledger",results["PAY-999"]["reasons"])
        self.assertIsNone(results["PAY-005"]["actual_minor"])
    def test_currency_separation(self):
        r=reconcile(sample("mixed_currency"))
        self.assertEqual(set(r["totals"]),{"USD","INR","EUR"})
        row=next(x for x in r["results"] if x["reference"]=="PAY-016")
        self.assertIn("currency_mismatch", row["reasons"])
        self.assertIsNone(row["difference_minor"])
    def test_order_invariance(self):
        b=sample()
        self.assertEqual(reconcile(b),reconcile(Batch(ledger=list(reversed(b.ledger)),settlement=list(reversed(b.settlement)))))
    def test_validation(self):
        b=sample().model_dump()
        b["ledger"][0]["amount_minor"]=100.1
        with self.assertRaises(ValidationError): Batch.model_validate(b)
        b=sample().model_dump()
        b["ledger"].append(b["ledger"][0])
        with self.assertRaises(ValidationError): Batch.model_validate(b)
        b=sample().model_dump()
        b["ledger"][0]["card_number"]="not allowed"
        with self.assertRaises(ValidationError): Batch.model_validate(b)
    def test_empty(self):
        self.assertEqual(reconcile(Batch(ledger=[],settlement=[]))["counts"]["exceptions"],0)

class CaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.store=CaseStore(str(Path(self.tmp.name)/"cases.sqlite"))
        self.a=self.store.create();self.b=self.store.create()
    def tearDown(self): self.tmp.cleanup()
    def test_isolation_and_transitions(self):
        started=self.store.advance(self.a,"CASE-101",0,"start",[])
        self.assertEqual(started["status"],"investigating")
        self.assertEqual(next(x for x in self.store.cases(self.b) if x["id"]=="CASE-101")["status"],"open")
        with self.assertRaises(Conflict): self.store.advance(self.a,"CASE-101",0,"start",[])
        with self.assertRaises(Conflict): self.store.advance(self.a,"CASE-101",1,"review",["ledger_record"])
        ready=self.store.advance(self.a,"CASE-101",1,"review",["settlement_report","ledger_record"])
        self.assertEqual(ready["status"],"ready")
        closed=self.store.advance(self.a,"CASE-101",2,"close",ready["required"])
        self.assertEqual(closed["status"],"closed")
        audit=self.store.audit(self.a,"CASE-101")
        self.assertTrue(audit["integrity_valid"])
        self.assertEqual(len(audit["events"]),4)
    def test_invalid_token_and_action(self):
        with self.assertRaises(Missing): self.store.cases("a"*43)
        with self.assertRaises(Conflict): self.store.advance(self.a,"CASE-101",0,"close",[])
    def test_tampering_detected(self):
        with self.store.connect() as db:
            db.execute("UPDATE audit SET hash=? WHERE workspace=? AND case_id=?",("f"*64,self.store.identity(self.a),"CASE-101"))
        self.assertFalse(self.store.audit(self.a,"CASE-101")["integrity_valid"])

class APITests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.client=TestClient(create_app(str(Path(self.tmp.name)/"api.sqlite")))
    def tearDown(self):
        self.client.close(); self.tmp.cleanup()
    def test_http_reconciliation(self):
        self.assertEqual(self.client.get("/health").json()["status"],"ok")
        r=self.client.post("/api/reconcile",json=self.client.get("/api/sample/exceptions").json())
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()["counts"]["exceptions"],5)
        self.assertEqual(r.headers["cache-control"],"no-store")
        self.assertIn("frame-ancestors 'none'",r.headers["content-security-policy"])
    def test_http_workspace(self):
        self.assertEqual(self.client.get("/api/cases").status_code,404)
        r=self.client.post("/api/workspace")
        self.assertEqual(r.status_code,201,r.text)
        self.assertIn("HttpOnly",r.headers["set-cookie"])
        self.assertIn("SameSite=strict",r.headers["set-cookie"])
        self.assertEqual(len(self.client.get("/api/cases").json()["cases"]),3)
        r=self.client.post("/api/cases/CASE-101/transition",json={"expected_version":0,"action":"start","evidence":[]})
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(self.client.get("/api/cases/CASE-101/audit").json()["integrity_valid"],True)
        self.assertEqual(self.client.post("/api/cases/CASE-101/transition",json={"expected_version":0,"action":"start","evidence":[]}).status_code,409)

    def test_stale_transition_returns_current_case_without_replaying_action(self):
        self.client.post("/api/workspace")
        path = "/api/cases/CASE-101"
        start = {"expected_version": 0, "action": "start"}
        started = self.client.post(path + "/transition", json=start).json()
        review = {"expected_version": 1, "action": "review", "evidence": started["required"]}
        ready = self.client.post(path + "/transition", json=review)
        self.assertEqual(ready.status_code, 200, ready.text)

        stale = self.client.post(path + "/transition", json=start)
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale.json().get("current_case"), ready.json())
        self.assertNotIn("workspace", stale.json()["current_case"])
        audit = self.client.get(path + "/audit").json()
        self.assertTrue(audit["integrity_valid"])
        self.assertEqual([event["action"] for event in audit["events"]], ["created", "start", "review"])

    def test_incomplete_checklist_is_not_a_stale_version(self):
        self.client.post("/api/workspace")
        path = "/api/cases/CASE-101/transition"
        self.client.post(path, json={"expected_version": 0, "action": "start"})
        review = {"expected_version": 1, "action": "review", "evidence": ["ledger_record"]}
        response = self.client.post(path, json=review)
        self.assertEqual(response.status_code, 409)
        self.assertNotIn("current_case", response.json())
        self.assertIn("incomplete evidence", response.json()["detail"])

    def test_body_limit_and_cross_site(self):
        self.assertEqual(self.client.post("/api/reconcile",content=b"x"*256001).status_code,413)
        self.assertEqual(self.client.post("/api/workspace",headers={"Sec-Fetch-Site":"cross-site"}).status_code,403)
    def test_ui(self):
        r=self.client.get("/")
        self.assertEqual(r.status_code,200)
        self.assertIn("Settlement reconciliation",r.text)
        self.assertEqual(self.client.get("/static/app.js").status_code,200)

if __name__=="__main__": unittest.main()
