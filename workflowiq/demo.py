"""Generate local-only credentials and seed an isolated synthetic demonstration."""
import argparse, json, secrets
from pathlib import Path
from .config import Settings
from .db import DB,uid,now,dump,audit
from .engine import seed_agents,enqueue,normalize_payload

def main():
    a=argparse.ArgumentParser();a.add_argument("action",choices=["credentials","seed"]);args=a.parse_args()
    if args.action=="credentials":
        path=Path(".env")
        if path.exists():raise SystemExit(".env exists; refusing to overwrite")
        tokens={secrets.token_urlsafe(32):{"tenant_id":"demo","sub":sub,"role":role} for sub,role in [("builder","admin"),("reviewer","reviewer"),("operator","operator"),("viewer","viewer")]}
        path.touch(mode=0o600,exist_ok=False)
        path.write_text("AUTH_MODE=demo\nWORKFLOWIQ_DB=data/workflowiq.db\nDEMO_TOKENS_JSON='"+json.dumps(tokens,separators=(",",":"))+"'\n")
        print("Created .env. Keep tokens private. Paste one at the local dashboard login.")
        for token,v in tokens.items():print(v["role"]+": "+token)
        return
    s=Settings.from_env()
    if s.auth_mode!="demo":raise SystemExit("Seed only allowed in demo mode")
    db=DB(s.db);db.init()
    with db.tx(True) as c:
        if c.execute("SELECT 1 FROM workflows WHERE tenant='demo'").fetchone():
            print("Demo tenant already seeded");return
        seed_agents(c,"demo")
        for title,body in [
            ("Employee review checklist","An employee review draft must contain role, evaluation period, objectives and evidence. HR must verify all evidence. No agent may make an employment decision."),
            ("Finance reconciliation policy","Compare recorded totals with reference amounts. Review any variance before posting. A separate finance reviewer must authorize sensitive operations."),
            ("Service desk handling guide","An outage or suspected breach must be escalated to the service owner and security team. Gather timestamp and affected service. Never change production systems automatically."),
            ("Campaign approval standard","Marketing drafts require brand approval and factual claim validation before publication.")]:
            c.execute("INSERT INTO documents VALUES(?,?,?,?,?,?)",(uid(),"demo",title,body,"synthetic",now()))
        for name,dept,steps,base,cost in [
          ("Service desk incident brief","IT",["retrieve","it","evaluate"],25,65),
          ("Employee review preparation","HR",["redact","retrieve","hr","evaluate"],45,60),
          ("Monthly reconciliation draft","Finance",["finance","evaluate"],50,75),
          ("Contract clause checklist","Legal",["legal","evaluate"],40,100),
          ("Campaign brief","Marketing",["marketing","evaluate"],30,55),
          ("Approved case marker","Operations",["admin_record","evaluate"],10,45)]:
            w=uid()
            c.execute("INSERT INTO workflows VALUES(?,?,?,?,?,?,?,?,1)",(w,"demo",name,dept,dump([{"agent_id":x,"approval":False} for x in steps]),base,cost,now()))
            if dept in {"IT","Marketing","Finance"}:
                text={"IT":"Service outage - collect service incident handling guide.","Marketing":"Prepare a launch campaign for a fictional analytics product.","Finance":"Compare fictional ledger totals"}[dept]
                p=normalize_payload({"text":text,"query":"service outage guide" if dept=="IT" else "", "amounts":[100,200] if dept=="Finance" else [],"reference_amounts":[300] if dept=="Finance" else [],"document_ids":[],"data_classification":"synthetic"})
                enqueue(c,"demo","builder",w,p,"seed:"+w)
        audit(c,"demo","seed","demo.seeded","demo",{"synthetic":True})
    print("Seeded synthetic demo data; start worker to process runs.")
if __name__=="__main__":main()
