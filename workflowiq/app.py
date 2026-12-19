import json, re, logging
from pathlib import Path
from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, HTTPException, Header, Request
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.exceptions import RequestValidationError
from .config import Settings
from .security import Auth, require, redact, safe_text, scrub
from .db import DB, uid, now, dump, load, rows, audit, verify_chain
from .models import *
from .skills import CATALOG, GATED, extract_file
from .engine import seed_agents, normalize_payload, enqueue, resolve_steps, review, Conflict, NotFound

def unpack(r,*keys):
    r=dict(r)
    for k in keys:
        if k in r:r[k]=load(r[k])
    return r

class BodyLimit:
    def __init__(self,app,max_bytes=3_000_000): self.app=app;self.max=max_bytes
    async def __call__(self,scope,receive,send):
        if scope["type"]!="http": return await self.app(scope,receive,send)
        if scope["method"] in {"POST","PUT","PATCH"}:
            chunks=[];size=0
            while True:
                msg=await receive()
                if msg["type"]=="http.disconnect":return
                size+=len(msg.get("body",b""))
                if size>self.max:
                    return await JSONResponse({"detail":"Payload too large"},413)(scope,receive,send)
                chunks.append(msg)
                if not msg.get("more_body",False): break
            index=0
            async def replay():
                nonlocal index
                if index<len(chunks):
                    msg=chunks[index];index+=1;return msg
                return await receive()
            return await self.app(scope,replay,send)
        return await self.app(scope,receive,send)

def create_app(settings=None):
    s=settings or Settings.from_env();s.validate()
    db=DB(s.db); auth=Auth(s); db.init()
    app=FastAPI(title="AISX WorkflowIQ",version="1.0.0",docs_url=None,redoc_url=None,openapi_url=None)
    app.state.db=db
    app.add_middleware(BodyLimit)
    @app.middleware("http")
    async def headers(req,call_next):
        resp=await call_next(req)
        resp.headers["Cache-Control"]="no-store"
        resp.headers["X-Content-Type-Options"]="nosniff"
        resp.headers["X-Frame-Options"]="DENY"
        resp.headers["Referrer-Policy"]="no-referrer"
        resp.headers["Content-Security-Policy"]="default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        return resp
    @app.exception_handler(RequestValidationError)
    async def invalid(req,exc):
        return JSONResponse({"detail":"Invalid request","fields":[{"loc":x["loc"],"type":x["type"]} for x in exc.errors()]},422)
    @app.exception_handler(Conflict)
    async def conflict(req,exc):return JSONResponse({"detail":str(exc)},409)
    @app.exception_handler(NotFound)
    async def missing(req,exc):return JSONResponse({"detail":str(exc)},404)
    @app.get("/health/live")
    def live():return {"status":"ok"}
    @app.get("/health/ready")
    def ready():
        with db.tx() as c:c.execute("SELECT 1").fetchone()
        return {"status":"ok"}
    @app.get("/api/me")
    def me(p=Depends(auth)):return {"tenant":p.tenant,"subject":p.sub,"role":p.role,"mode":s.auth_mode,"llm_configured":bool(s.llm_url),"mcp_configured":bool(s.mcp_url)}
    @app.get("/api/schema")
    def schema(p=Depends(auth)):return app.openapi()
    @app.get("/api/skills")
    def skills(p=Depends(auth)):return [{"id":k,"name":v[0],"description":v[1],"approval_required":k in GATED} for k,v in CATALOG.items()]
    @app.get("/api/agents")
    def agents(p=Depends(auth)):
        with db.tx(True) as c:
            seed_agents(c,p.tenant);return rows(c,"SELECT id,name,skill,enabled FROM agents WHERE tenant=? ORDER BY id",(p.tenant,))
    @app.put("/api/agents/{agent_id}")
    def agent(agent_id:str,body:Agent,p=Depends(auth)):
        require(p,"admin")
        if agent_id!=body.id:raise Conflict("Agent id mismatch")
        with db.tx(True) as c:
            c.execute("INSERT INTO agents VALUES(?,?,?,?,?) ON CONFLICT(tenant,id) DO UPDATE SET name=excluded.name,skill=excluded.skill,enabled=excluded.enabled",(p.tenant,body.id,safe_text(body.name),body.skill,int(body.enabled)))
            audit(c,p.tenant,p.sub,"agent.updated",body.id,{"skill":body.skill,"enabled":body.enabled})
        return {"id":body.id}
    @app.get("/api/discoveries")
    def discoveries(p=Depends(auth)):
        with db.tx() as c:return rows(c,"SELECT * FROM discoveries WHERE tenant=? ORDER BY created DESC LIMIT 200",(p.tenant,))
    @app.post("/api/discoveries",status_code=201)
    def discovery(body:Discovery,p=Depends(auth)):
        require(p,"admin","operator");i=uid()
        with db.tx(True) as c:
            c.execute("INSERT INTO discoveries VALUES(?,?,?,?,?,?,?,?)",(i,p.tenant,safe_text(body.title),body.department,safe_text(body.description),body.minutes,body.monthly_volume,now()))
            audit(c,p.tenant,p.sub,"discovery.created",i,{})
        return {"id":i}
    @app.get("/api/workflows")
    def workflows(p=Depends(auth)):
        with db.tx() as c:return [unpack(r,"steps") for r in rows(c,"SELECT * FROM workflows WHERE tenant=? ORDER BY created DESC LIMIT 200",(p.tenant,))]
    @app.post("/api/workflows",status_code=201)
    def workflow(body:Workflow,p=Depends(auth)):
        require(p,"admin","operator");i=uid()
        steps=[x.model_dump() for x in body.steps]
        with db.tx(True) as c:
            resolve_steps(c,p.tenant,steps)
            c.execute("INSERT INTO workflows VALUES(?,?,?,?,?,?,?,?,1)",(i,p.tenant,safe_text(body.name),body.department,dump(steps),body.baseline_minutes,body.hourly_rate,now()))
            audit(c,p.tenant,p.sub,"workflow.created",i,{})
        return {"id":i}
    @app.post("/api/workflows/{i}/disable")
    def disable(i:str,p=Depends(auth)):
        require(p,"admin")
        with db.tx(True) as c:
            if not c.execute("UPDATE workflows SET enabled=0 WHERE tenant=? AND id=?",(p.tenant,i)).rowcount:raise NotFound("Workflow not found")
            audit(c,p.tenant,p.sub,"workflow.disabled",i,{})
        return {"id":i}
    @app.get("/api/documents")
    def docs(p=Depends(auth)):
        with db.tx() as c:return rows(c,"SELECT id,title,source,created,length(body) AS characters FROM documents WHERE tenant=? ORDER BY created DESC LIMIT 200",(p.tenant,))
    @app.post("/api/documents",status_code=201)
    def document(body:Document,p=Depends(auth)):
        require(p,"admin")
        text,counts=redact(body.body);i=uid()
        with db.tx(True) as c:
            c.execute("INSERT INTO documents VALUES(?,?,?,?,?,?)",(i,p.tenant,safe_text(body.title),text,"text:"+body.classification,now()))
            audit(c,p.tenant,p.sub,"document.ingested",i,{"redactions":counts})
        return {"id":i,"redactions":counts}
    @app.post("/api/documents/file",status_code=201)
    def file_document(body:FileDocument,p=Depends(auth)):
        require(p,"admin")
        try:text,counts=extract_file(body.data_base64,body.media_type)
        except Exception:raise HTTPException(422,"Extraction failed: check supported size, file type and text/OCR availability")
        i=uid()
        with db.tx(True) as c:
            c.execute("INSERT INTO documents VALUES(?,?,?,?,?,?)",(i,p.tenant,safe_text(body.title),text,body.media_type+":"+body.classification,now()))
            audit(c,p.tenant,p.sub,"document.ingested",i,{"redactions":counts})
        return {"id":i,"redactions":counts}
    @app.post("/api/runs",status_code=202)
    def run(body:RunCreate,p=Depends(auth),idempotency_key:str=Header(...,min_length=8,max_length=128)):
        require(p,"admin","operator")
        if not re.fullmatch(r"[a-zA-Z0-9:_-]+",idempotency_key):raise HTTPException(422,"Invalid idempotency key")
        payload=normalize_payload(body.payload.model_dump())
        with db.tx(True) as c:
            i=enqueue(c,p.tenant,p.sub,body.workflow_id,payload,idempotency_key)
        return {"id":i}
    @app.get("/api/runs")
    def runs(p=Depends(auth)):
        with db.tx() as c:return rows(c,"SELECT id,workflow_name,department,state,cursor,created,finished,requester,error FROM runs WHERE tenant=? ORDER BY created DESC LIMIT 200",(p.tenant,))
    @app.get("/api/runs/{i}")
    def details(i:str,p=Depends(auth)):
        with db.tx() as c:
            r=c.execute("SELECT * FROM runs WHERE tenant=? AND id=?",(p.tenant,i)).fetchone()
            if not r:raise NotFound("Run not found")
            out=unpack(r,"steps","outputs","input")
            out.pop("claim",None);out.pop("idem",None)
            out["value_measurement"]=dict(v) if (v:=c.execute("SELECT * FROM value_measurements WHERE tenant=? AND run_id=?",(p.tenant,i)).fetchone()) else None
            out["evaluations"]=[unpack(x,"checks") for x in rows(c,"SELECT * FROM evaluations WHERE tenant=? AND run_id=?",(p.tenant,i))]
            return out
    @app.post("/api/runs/{i}/cancel")
    def cancel(i:str,p=Depends(auth)):
        require(p,"admin","operator")
        with db.tx(True) as c:
            r=c.execute("SELECT * FROM runs WHERE tenant=? AND id=?",(p.tenant,i)).fetchone()
            if not r:raise NotFound("Run not found")
            if p.role!="admin" and r["requester"]!=p.sub:raise HTTPException(403,"Only requester or admin can cancel")
            if r["state"] not in {"queued","running","awaiting_approval"}:raise Conflict("Run is terminal")
            c.execute("UPDATE runs SET state='cancelled',finished=?,claim=NULL,lease_until=NULL WHERE id=?",(now(),i))
            c.execute("UPDATE approvals SET state='cancelled',decided=? WHERE run_id=? AND state='pending'",(now(),i))
            audit(c,p.tenant,p.sub,"run.cancelled",i,{})
        return {"id":i}
    @app.get("/api/approvals")
    def approvals(p=Depends(auth)):
        with db.tx() as c:return rows(c,"SELECT a.*,r.workflow_name,r.department FROM approvals a JOIN runs r ON r.id=a.run_id AND r.tenant=a.tenant WHERE a.tenant=? ORDER BY a.created DESC LIMIT 200",(p.tenant,))
    @app.post("/api/approvals/{i}")
    def approve(i:str,body:Review,p=Depends(auth)):
        require(p,"reviewer","admin")
        with db.tx(True) as c:review(c,p,i,body.approve,safe_text(body.note))
        return {"id":i}
    @app.get("/api/schedules")
    def schedules(p=Depends(auth)):
        with db.tx() as c:return rows(c,"SELECT id,workflow_id,interval_seconds,next_run,enabled FROM schedules WHERE tenant=? ORDER BY next_run LIMIT 200",(p.tenant,))
    @app.post("/api/schedules",status_code=201)
    def schedule(body:Schedule,p=Depends(auth)):
        require(p,"admin","operator");i=uid()
        payload=normalize_payload(body.payload.model_dump())
        with db.tx(True) as c:
            if not c.execute("SELECT 1 FROM workflows WHERE tenant=? AND id=? AND enabled=1",(p.tenant,body.workflow_id)).fetchone():raise NotFound("Workflow not found")
            for docid in payload["document_ids"]:
                if not c.execute("SELECT 1 FROM documents WHERE tenant=? AND id=?",(p.tenant,docid)).fetchone():raise NotFound("Document not found")
            c.execute("INSERT INTO schedules VALUES(?,?,?,?,?,?,?,1)",(i,p.tenant,body.workflow_id,p.sub,dump(payload),body.interval_seconds,now()+body.interval_seconds))
            audit(c,p.tenant,p.sub,"schedule.created",i,{})
        return {"id":i}
    @app.post("/api/schedules/{i}/disable")
    def disable_schedule(i:str,p=Depends(auth)):
        require(p,"admin","operator")
        with db.tx(True) as c:
            r=c.execute("SELECT * FROM schedules WHERE tenant=? AND id=?",(p.tenant,i)).fetchone()
            if not r:raise NotFound("Schedule not found")
            if p.role!="admin" and r["created_by"]!=p.sub:raise HTTPException(403,"Only creator or admin can disable")
            c.execute("UPDATE schedules SET enabled=0 WHERE id=?",(i,));audit(c,p.tenant,p.sub,"schedule.disabled",i,{})
        return {"id":i}
    @app.post("/api/runs/{i}/feedback",status_code=201)
    def feedback(i:str,body:Feedback,p=Depends(auth)):
        require(p,"admin","operator","reviewer")
        with db.tx(True) as c:
            r=c.execute("SELECT state FROM runs WHERE tenant=? AND id=?",(p.tenant,i)).fetchone()
            if not r:raise NotFound("Run not found")
            if r["state"] not in {"completed","needs_review"}:raise Conflict("Run not completed")
            c.execute("INSERT INTO feedback VALUES(?,?,?,?,?,?,?) ON CONFLICT(tenant,run_id,actor) DO UPDATE SET rating=excluded.rating,note=excluded.note,created=excluded.created",(uid(),p.tenant,i,p.sub,body.rating,safe_text(body.note),now()))
            audit(c,p.tenant,p.sub,"feedback.recorded",i,{"rating":body.rating})
        return {"id":i}
    @app.post("/api/runs/{i}/value",status_code=201)
    def value_measurement(i:str,body:ValueMeasurement,p=Depends(auth)):
        require(p,"admin","reviewer")
        with db.tx(True) as c:
            r=c.execute("SELECT state,requester FROM runs WHERE tenant=? AND id=?",(p.tenant,i)).fetchone()
            if not r:raise NotFound("Run not found")
            if r["state"]!="completed":raise Conflict("Only completed runs are eligible")
            if r["requester"]==p.sub:raise Conflict("Independent reviewer must record realized observations")
            c.execute("""INSERT INTO value_measurements VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(tenant,run_id) DO UPDATE SET actor=excluded.actor,baseline_minutes=excluded.baseline_minutes,
                actual_minutes=excluded.actual_minutes,hourly_rate=excluded.hourly_rate,cost=excluded.cost,created=excluded.created""",
                (p.tenant,i,p.sub,body.baseline_minutes,body.actual_minutes,body.hourly_rate,body.incremental_cost,now()))
            audit(c,p.tenant,p.sub,"value.measured",i,body.model_dump())
        return {"id":i}
    @app.get("/api/audit")
    def audits(p=Depends(auth)):
        require(p,"admin","reviewer")
        with db.tx() as c:
            valid=verify_chain(c,p.tenant)
            events=rows(c,"SELECT * FROM audits WHERE tenant=? ORDER BY seq DESC LIMIT 200",(p.tenant,))
            if valid: events=[unpack(x,"detail") for x in events]
            else:
                for x in events:x["detail"]={"warning":"Integrity check failed; detail withheld"}
            return {"chain_valid":valid,"events":events}
    @app.get("/api/dashboard")
    def dashboard(p=Depends(auth)):
        with db.tx() as c:
            t=p.tenant
            agg=c.execute("""SELECT count(*) total,sum(state='completed') completed,sum(state='needs_review') needs_review,
                sum(state='awaiting_approval') pending,sum(state='failed') failed,
                count(DISTINCT requester) users, coalesce(sum(CASE WHEN state='completed' THEN baseline ELSE 0 END),0)/60.0 gross_hours,
                coalesce(sum(CASE WHEN state='completed' THEN baseline*rate/60 ELSE 0 END),0) gross_value
                FROM runs WHERE tenant=?""",(t,)).fetchone()
            dep=rows(c,"SELECT department,count(*) total,sum(state='completed') completed FROM runs WHERE tenant=? GROUP BY department",(t,))
            timeline=rows(c,"SELECT date(created,'unixepoch') day,count(*) total,sum(state='completed') completed FROM runs WHERE tenant=? GROUP BY day ORDER BY day DESC LIMIT 14",(t,))
            ev=[load(x["checks"]) for x in rows(c,"SELECT checks FROM evaluations WHERE tenant=?",(t,))]
            f=c.execute("SELECT avg(rating) rating,count(*) reviews FROM feedback WHERE tenant=?",(t,)).fetchone()
            v=c.execute("""SELECT count(*) observations,coalesce(sum((baseline_minutes-actual_minutes)/60.0),0) hours,
                coalesce(sum((baseline_minutes-actual_minutes)*hourly_rate/60.0),0) benefit,coalesce(sum(cost),0) cost
                FROM value_measurements WHERE tenant=?""",(t,)).fetchone()
            value=dict(v);value["net"]=value["benefit"]-value["cost"]
            value["roi_percent"]=round(100*value["net"]/value["cost"],1) if value["cost"]>0 else None
            return {"observed_value":value,"metrics":{k:(v if v is not None else 0) for k,v in dict(agg).items()},"departments":dep,"timeline":timeline[::-1],
                "workflow_count":c.execute("SELECT count(*) FROM workflows WHERE tenant=? AND enabled=1",(t,)).fetchone()[0],
                "quality_rate":round(100*sum(x["pass"] for x in ev)/len(ev),1) if ev else None,
                "evaluation_count":len(ev),"feedback":dict(f),"recent":rows(c,"SELECT id,workflow_name,department,state,created FROM runs WHERE tenant=? ORDER BY created DESC LIMIT 8",(t,)),
                "value_basis":"Gross baseline-equivalent opportunity from completed runs; excludes human review, costs and actual time avoided. Not realized ROI."}
    static=Path(__file__).parent/"static"
    app.mount("/static",StaticFiles(directory=static),name="static")
    @app.get("/",include_in_schema=False)
    def home():return FileResponse(static/"index.html")
    return app
