import logging, time, threading
from .db import uid,now,dump,load,audit,rows
from .security import redact,scrub
from .skills import execute,evaluate,DEFAULTS,GATED
log=logging.getLogger("workflowiq.worker")

class Conflict(Exception): pass
class NotFound(Exception): pass

def seed_agents(c,tenant):
    for skill,name in DEFAULTS:
        c.execute("INSERT OR IGNORE INTO agents VALUES(?,?,?,?,1)",(tenant,skill,name,skill))

def normalize_payload(p):
    if p["data_classification"]=="restricted":
        raise Conflict("Restricted data is not accepted by this reference deployment")
    cleaned,counts=redact(p["text"])
    q,qcounts=redact(p.get("query",""))
    for k,v in qcounts.items(): counts[k]=counts.get(k,0)+v
    for x in p.get("amounts",[])+p.get("reference_amounts",[]):
        if not (-1e12<=x<=1e12): raise Conflict("Amount must be finite and within +/-1e12")
    if counts and p["data_classification"] in {"public","synthetic"}:
        p={**p,"data_classification":"internal"}
    return {**p,"text":cleaned,"query":q,"redactions":counts}

def resolve_steps(c,tenant,steps):
    seed_agents(c,tenant); resolved=[]
    for step in steps:
        a=c.execute("SELECT * FROM agents WHERE tenant=? AND id=? AND enabled=1",(tenant,step["agent_id"])).fetchone()
        if not a: raise Conflict("Unknown or disabled agent")
        resolved.append({"agent_id":a["id"],"skill":a["skill"],"approval":bool(step["approval"] or a["skill"] in GATED)})
    return resolved

def enqueue(c,tenant,actor,workflow_id,payload,idem):
    w=c.execute("SELECT * FROM workflows WHERE tenant=? AND id=? AND enabled=1",(tenant,workflow_id)).fetchone()
    if not w: raise NotFound("Workflow not found")
    current=c.execute("SELECT * FROM runs WHERE tenant=? AND idem=?",(tenant,idem)).fetchone()
    if current:
        if current["workflow_id"]!=workflow_id or current["requester"]!=actor or current["input"]!=dump(payload):
            raise Conflict("Idempotency key already used for another request")
        return current["id"]
    for docid in payload.get("document_ids",[]):
        if not c.execute("SELECT 1 FROM documents WHERE tenant=? AND id=?",(tenant,docid)).fetchone(): raise NotFound("Document not found")
    resolved=resolve_steps(c,tenant,load(w["steps"]))
    rid=uid(); t=now()
    c.execute("""INSERT INTO runs(id,tenant,workflow_id,workflow_name,department,requester,input,steps,state,available,created,baseline,rate,idem)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",(rid,tenant,w["id"],w["name"],w["department"],actor,dump(payload),dump(resolved),"queued",t,t,w["baseline"],w["rate"],idem))
    audit(c,tenant,actor,"run.queued",rid,{"workflow":workflow_id,"redactions":payload.get("redactions",{})})
    return rid

def review(c,p,approval_id,approve,note):
    a=c.execute("SELECT * FROM approvals WHERE tenant=? AND id=?",(p.tenant,approval_id)).fetchone()
    if not a: raise NotFound("Approval not found")
    if a["state"]!="pending": raise Conflict("Approval already decided")
    if a["requested_by"]==p.sub: raise Conflict("Separation of duties: requester cannot review")
    r=c.execute("SELECT * FROM runs WHERE tenant=? AND id=?",(p.tenant,a["run_id"])).fetchone()
    if r["state"]!="awaiting_approval" or r["cursor"]!=a["step"]: raise Conflict("Run is not waiting for this approval")
    state="approved" if approve else "rejected"
    c.execute("UPDATE approvals SET state=?,reviewer=?,note=?,decided=? WHERE id=?",(state,p.sub,note,now(),a["id"]))
    c.execute("UPDATE runs SET state=?,available=?,finished=? WHERE id=?",("queued" if approve else "rejected",now(),None if approve else now(),r["id"]))
    audit(c,p.tenant,p.sub,"approval."+state,r["id"],{"step":a["step"]})

class Engine:
    def __init__(self,db,settings): self.db=db;self.settings=settings
    def tick(self):
        with self.db.tx(True) as c:
            t=now()
            for s in rows(c,"SELECT * FROM schedules WHERE enabled=1 AND next_run<=? LIMIT 20",(t,)):
                try:
                    enqueue(c,s["tenant"],s["created_by"],s["workflow_id"],load(s["payload"]),f"schedule:{s['id']}:{s['next_run']}")
                except (Conflict,NotFound):
                    c.execute("UPDATE schedules SET enabled=0 WHERE id=?",(s["id"],))
                    audit(c,s["tenant"],"scheduler","schedule.disabled",s["id"],{"reason":"workflow unavailable"})
                    continue
                c.execute("UPDATE schedules SET next_run=? WHERE id=?",(t+s["interval_seconds"],s["id"]))
            r=c.execute("""SELECT * FROM runs WHERE (state='queued' AND available<=?)
                     OR (state='running' AND lease_until<?) ORDER BY created LIMIT 1""",(t,t)).fetchone()
            if not r:return False
            r=dict(r); steps=load(r["steps"]); idx=r["cursor"]; step=steps[idx]
            active=c.execute("SELECT enabled,skill FROM agents WHERE tenant=? AND id=?",(r["tenant"],step["agent_id"])).fetchone()
            if not active or not active["enabled"] or active["skill"]!=step["skill"]:
                c.execute("UPDATE runs SET state='failed',error='Agent disabled or changed',finished=? WHERE id=?",(t,r["id"]))
                audit(c,r["tenant"],"worker","run.failed",r["id"],{"reason":"agent configuration changed"});return True
            if step["approval"]:
                a=c.execute("SELECT * FROM approvals WHERE run_id=? AND step=?",(r["id"],idx)).fetchone()
                if not a:
                    c.execute("INSERT INTO approvals(id,tenant,run_id,step,requested_by,state,created) VALUES(?,?,?,?,?,'pending',?)",
                        (uid(),r["tenant"],r["id"],idx,r["requester"],t))
                    c.execute("UPDATE runs SET state='awaiting_approval',claim=NULL,lease_until=NULL WHERE id=?",(r["id"],))
                    audit(c,r["tenant"],"worker","approval.requested",r["id"],{"step":idx,"skill":step["skill"]});return True
                if a["state"]!="approved": return False
            if r["attempts"]>=3:
                c.execute("UPDATE runs SET state='failed',error='Retry limit reached',finished=?,claim=NULL WHERE id=?",(t,r["id"]))
                audit(c,r["tenant"],"worker","run.failed",r["id"],{"reason":"retry limit"});return True
            claim=uid()
            c.execute("UPDATE runs SET state='running',lease_until=?,claim=?,attempts=attempts+1 WHERE id=?",(t+90,claim,r["id"]))
            payload=load(r["input"]); outputs=load(r["outputs"])
            # Snapshot current tenant-scoped document contents. No documents across tenants.
            docs=rows(c,"SELECT * FROM documents WHERE tenant=? ORDER BY created DESC LIMIT 500",(r["tenant"],))
            if payload.get("document_ids"): docs=[d for d in docs if d["id"] in payload["document_ids"]]
        # Expensive operations outside the transaction. External calls are read-only/draft only.
        try:
            output=execute(step["skill"],payload,outputs,docs,self.settings)
        except Exception:
            with self.db.tx(True) as c:
                cur=c.execute("SELECT attempts FROM runs WHERE id=? AND claim=? AND state='running'",(r["id"],claim)).fetchone()
                if cur:
                    terminal=cur["attempts"]>=3
                    c.execute("UPDATE runs SET state=?,available=?,finished=?,error=?,claim=NULL,lease_until=NULL WHERE id=?",
                        ("failed" if terminal else "queued",now()+2**cur["attempts"],now() if terminal else None,"Step failed; see configured integration health",r["id"]))
                    audit(c,r["tenant"],"worker","step.failed" if terminal else "step.retry",r["id"],{"step":idx,"attempt":cur["attempts"]})
            return True
        with self.db.tx(True) as c:
            cur=c.execute("SELECT * FROM runs WHERE id=? AND claim=? AND state='running'",(r["id"],claim)).fetchone()
            if not cur: return True
            if step["skill"]=="admin_record":
                c.execute("INSERT OR IGNORE INTO administrative_records VALUES(?,?,?,?,?,?)",
                    (uid(),r["tenant"],r["id"],idx,"Approved internal workflow marker",now()))
            outputs.append(output); done=idx+1==len(steps)
            c.execute("""UPDATE runs SET state=?,cursor=?,outputs=?,attempts=0,available=?,finished=?,claim=NULL,lease_until=NULL,error=NULL WHERE id=?""",
                      ("completed" if done else "queued",idx+1,dump(outputs),now(),now() if done else None,r["id"]))
            audit(c,r["tenant"],"worker","step.completed",r["id"],{"step":idx,"skill":step["skill"]})
            if done:
                checks=evaluate(outputs,docs,payload)
                if not checks["pass"]: c.execute("UPDATE runs SET state='needs_review' WHERE id=?",(r["id"],))
                c.execute("INSERT INTO evaluations VALUES(?,?,?,?,?)",(uid(),r["tenant"],r["id"],dump(checks),now()))
                audit(c,r["tenant"],"worker","run.completed",r["id"],{"quality_gate":checks["pass"]})
        return True
    def run(self,stop):
        while not stop.is_set():
            try: worked=self.tick()
            except Exception:
                log.exception("Worker iteration failed");worked=False
            if not worked: stop.wait(self.settings.worker_poll)
