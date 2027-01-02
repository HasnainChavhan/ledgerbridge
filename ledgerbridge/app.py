"""HTTP API and same-origin frontend. Sandbox only; no payment-network integration."""
import os
import logging
from pathlib import Path
from typing import Literal
from fastapi import FastAPI, Request, Response, Cookie
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from .reconcile import Batch, reconcile
from .scenarios import sample
from .cases import CaseStore, Conflict, Missing, Capacity, StaleCase

log=logging.getLogger("ledgerbridge")
BASE=Path(__file__).resolve().parents[1]
COOKIE="ledgerbridge_session"

class Transition(BaseModel):
    model_config=ConfigDict(extra="forbid")
    expected_version: int=Field(ge=0,le=3,strict=True)
    action: Literal["start","review","close"]
    evidence: list[str]=Field(default_factory=list,max_length=5)

def create_app(db_path: str | None=None):
    app=FastAPI(title="LedgerBridge API",version="1.0.0",description="Synthetic card settlement reconciliation and dispute review sandbox")
    store=CaseStore(db_path or os.getenv("LEDGERBRIDGE_DB","/tmp/ledgerbridge/sandbox.sqlite"))
    app.mount("/static",StaticFiles(directory=BASE/"static"),name="static")

    @app.middleware("http")
    async def hardening(request: Request,call_next):
        if request.method=="POST":
            if request.headers.get("sec-fetch-site")=="cross-site":
                return JSONResponse({"detail":"Cross-site request rejected"},status_code=403)
            limit=256_000
            try:
                if int(request.headers.get("content-length",0))>limit:
                    return JSONResponse({"detail":"Request too large"},status_code=413)
            except ValueError:
                return JSONResponse({"detail":"Invalid content length"},status_code=400)
            # Bound even chunked uploads, then replay body to the request parser.
            chunks=[]
            count=0
            async for part in request.stream():
                count+=len(part)
                if count>limit:
                    return JSONResponse({"detail":"Request too large"},status_code=413)
                chunks.append(part)
            request._body=b"".join(chunks)
        response=await call_next(request)
        response.headers["X-Content-Type-Options"]="nosniff"
        response.headers["X-Frame-Options"]="DENY"
        response.headers["Referrer-Policy"]="no-referrer"
        response.headers["Permissions-Policy"]="camera=(), microphone=(), geolocation=()"
        if request.url.path not in ("/docs","/redoc","/openapi.json"):
            response.headers["Content-Security-Policy"]="default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        if request.url.path.startswith("/api"):
            response.headers["Cache-Control"]="no-store"
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(_,e):
        # Do not echo rejected payload values, which may contain sensitive data.
        return JSONResponse({"detail":"Invalid request schema","errors":[{"field":".".join(map(str,item["loc"])),"type":item["type"]} for item in e.errors()]},status_code=422)

    @app.exception_handler(Missing)
    async def missing(_,e): return JSONResponse({"detail":str(e)},status_code=404)
    @app.exception_handler(StaleCase)
    async def stale_case(_, e):
        return JSONResponse({"detail": str(e), "current_case": e.current_case}, status_code=409)
    @app.exception_handler(Conflict)
    async def conflict(_,e): return JSONResponse({"detail":str(e)},status_code=409)
    @app.exception_handler(Capacity)
    async def capacity(_,e): return JSONResponse({"detail":str(e)},status_code=503)

    @app.get("/",include_in_schema=False)
    def home(): return FileResponse(BASE/"static"/"index.html")

    @app.get("/health")
    def health():
        with store.connect() as db: db.execute("SELECT 1").fetchone()
        return {"status":"ok","mode":"synthetic-sandbox","version":"1.0.0"}

    @app.get("/api/sample/{scenario}")
    def scenario(scenario: Literal["clean","exceptions","mixed_currency"]):
        return sample(scenario)

    @app.post("/api/reconcile")
    def run_reconciliation(batch: Batch): return reconcile(batch)

    @app.post("/api/workspace",status_code=201)
    def create_workspace(response:Response,ledgerbridge_session:str|None=Cookie(default=None)):
        if ledgerbridge_session:
            try: return {"cases":store.cases(ledgerbridge_session)}
            except Missing: pass
        token=store.create()
        response.set_cookie(COOKIE,token,httponly=True,secure=os.getenv("COOKIE_SECURE","0")=="1",
                            samesite="strict",max_age=3600,path="/api")
        return {"cases":store.cases(token)}

    @app.get("/api/cases")
    def get_cases(ledgerbridge_session:str|None=Cookie(default=None)): return {"cases":store.cases(ledgerbridge_session)}

    @app.post("/api/cases/{case_id}/transition")
    def transition(case_id:str,body:Transition,ledgerbridge_session:str|None=Cookie(default=None)):
        return store.advance(ledgerbridge_session,case_id,body.expected_version,body.action,body.evidence)

    @app.get("/api/cases/{case_id}/audit")
    def audit(case_id:str,ledgerbridge_session:str|None=Cookie(default=None)):
        return store.audit(ledgerbridge_session,case_id)

    return app

app=create_app()
