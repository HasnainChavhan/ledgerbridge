"""SQLite-backed, isolated demo workspaces with optimistic concurrency and audit integrity."""
import hashlib
import json
import secrets
import sqlite3
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from contextlib import contextmanager

CASE_SEEDS = (
    ("CASE-101", "PAY-005", "duplicate_settlement", 7125, 3, ["settlement_report","ledger_record"]),
    ("CASE-102", "PAY-018", "credit_not_processed", 22400, 1, ["refund_record","receipt"]),
    ("CASE-103", "PAY-023", "chargeback_review", 28275, 4, ["transaction_record","dispute_notice"]),
)
TTL = 3600
MAX_WORKSPACES = 250

class Conflict(Exception): pass

class StaleCase(Conflict):
    def __init__(self, current_case):
        super().__init__("Case changed; reload and retry")
        self.current_case = current_case

class Missing(Exception): pass
class Capacity(Exception): pass

def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",",":"), ensure_ascii=True)

def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()

class CaseStore:
    def __init__(self, path: str):
        self.path = str(path)
        Path(path).parent.mkdir(parents=True,exist_ok=True)
        with self.connect() as db:
            db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS workspaces (
              id TEXT PRIMARY KEY, expires INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS cases (
              workspace TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
              id TEXT NOT NULL, reference TEXT NOT NULL, reason TEXT NOT NULL,
              amount_minor INTEGER NOT NULL, deadline TEXT NOT NULL,
              required TEXT NOT NULL, evidence TEXT NOT NULL DEFAULT '[]',
              status TEXT NOT NULL DEFAULT 'open', version INTEGER NOT NULL DEFAULT 0,
              PRIMARY KEY(workspace,id)
            );
            CREATE TABLE IF NOT EXISTS audit (
              workspace TEXT NOT NULL, case_id TEXT NOT NULL, sequence INTEGER NOT NULL,
              event TEXT NOT NULL, hash TEXT NOT NULL,
              PRIMARY KEY(workspace,case_id,sequence),
              FOREIGN KEY(workspace,case_id) REFERENCES cases(workspace,id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS workspace_expiry ON workspaces(expires);
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=5000")
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def identity(token):
        if not token or len(token) != 43:
            raise Missing("Workspace expired; start a new demo")
        return hashlib.sha256(token.encode()).hexdigest()

    def verify(self, db, token):
        key = self.identity(token)
        row = db.execute("SELECT expires FROM workspaces WHERE id=?", (key,)).fetchone()
        if not row or row["expires"] <= int(time.time()):
            raise Missing("Workspace expired; start a new demo")
        return key

    def create(self):
        token = secrets.token_urlsafe(32)
        key = self.identity(token)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            now = int(time.time())
            db.execute("DELETE FROM workspaces WHERE expires<=?",(now,))
            if db.execute("SELECT COUNT(*) FROM workspaces").fetchone()[0] >= MAX_WORKSPACES:
                raise Capacity("Demo capacity reached. Try again later.")
            db.execute("INSERT INTO workspaces VALUES (?,?)",(key,now+TTL))
            today = datetime.fromtimestamp(now, timezone.utc).date()
            for cid,ref,reason,amt,days,required in CASE_SEEDS:
                deadline = (today + timedelta(days=days)).isoformat()
                db.execute("""INSERT INTO cases(workspace,id,reference,reason,amount_minor,deadline,required)
                              VALUES(?,?,?,?,?,?,?)""",
                           (key,cid,ref,reason,amt,deadline,canonical(required)))
                self.event(db,key,cid,0,"created",[], "open")
        return token

    @staticmethod
    def event(db,key,cid,sequence,action,evidence,status):
        previous = db.execute("SELECT hash FROM audit WHERE workspace=? AND case_id=? ORDER BY sequence DESC LIMIT 1",(key,cid)).fetchone()
        event = {"sequence":sequence,"action":action,"case_id":cid,"status":status,
                 "evidence":evidence,"at":datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                 "actor":"demo-analyst","previous_hash":previous[0] if previous else "0"*64}
        db.execute("INSERT INTO audit VALUES(?,?,?,?,?)",(key,cid,sequence,canonical(event),digest(event)))

    @staticmethod
    def to_case(row):
        return {k:(json.loads(row[k]) if k in ("required","evidence") else row[k])
                for k in row.keys() if k != "workspace"}

    def cases(self,token):
        with self.connect() as db:
            key=self.verify(db,token)
            return [self.to_case(r) for r in db.execute("SELECT * FROM cases WHERE workspace=? ORDER BY deadline,id",(key,))]

    def audit(self, token, cid):
        # The case and events must come from a single snapshot during concurrent updates.
        with self.connect() as db:
            db.execute("BEGIN")
            key = self.verify(db, token)
            case = db.execute(
                "SELECT * FROM cases WHERE workspace=? AND id=?", (key, cid)
            ).fetchone()
            if not case:
                raise Missing("Case not found")
            rows = db.execute(
                "SELECT sequence,event,hash FROM audit WHERE workspace=? "
                "AND case_id=? ORDER BY sequence", (key, cid)
            ).fetchall()

        stages = [("created", "open"), ("start", "investigating"),
                  ("review", "ready"), ("close", "closed")]
        valid = 0 < len(rows) == case["version"] + 1 <= len(stages)
        previous = "0" * 64
        events = []
        try:
            for index, row in enumerate(rows):
                event = json.loads(row["event"])
                if not isinstance(event, dict):
                    return {"events": [], "integrity_valid": False}
                valid = valid and (
                    row["sequence"] == event["sequence"] == index
                    and event["case_id"] == cid
                    and event["previous_hash"] == previous
                    and digest(event) == row["hash"]
                    and (event["action"], event["status"]) == stages[index]
                    and event["evidence"] == (sorted(json.loads(case["required"])) if index >= 2 else [])
                )
                events.append({**event, "hash": row["hash"]})
                previous = row["hash"]
            valid = valid and (
                events[-1]["status"] == case["status"]
                and events[-1]["evidence"] == json.loads(case["evidence"])
            )
        except (ValueError, KeyError, TypeError):
            return {"events": [], "integrity_valid": False}
        return {"events": events, "integrity_valid": valid}

    def advance(self,token,cid,expected_version,action,evidence):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            key=self.verify(db,token)
            row=db.execute("SELECT * FROM cases WHERE workspace=? AND id=?",(key,cid)).fetchone()
            if not row: raise Missing("Case not found")
            case=self.to_case(row)
            if expected_version != case["version"]:
                raise StaleCase(case)
            required=set(case["required"])
            if not set(evidence)<=required or len(evidence)!=len(set(evidence)):
                raise Conflict("Evidence must contain unique items from the case checklist")
            status=case["status"]
            if action=="start" and status=="open":
                new="investigating"
                evidence=[]
            elif action=="review" and status=="investigating" and set(evidence)==required:
                new="ready"
            elif action=="close" and status=="ready" and set(evidence)==required:
                new="closed"
            else:
                raise Conflict("Invalid transition or incomplete evidence checklist")
            version=expected_version+1
            evidence=sorted(evidence)
            db.execute("UPDATE cases SET status=?,evidence=?,version=? WHERE workspace=? AND id=? AND version=?",
                       (new,canonical(evidence),version,key,cid,expected_version))
            self.event(db,key,cid,version,action,evidence,new)
            return self.to_case(db.execute("SELECT * FROM cases WHERE workspace=? AND id=?",(key,cid)).fetchone())
