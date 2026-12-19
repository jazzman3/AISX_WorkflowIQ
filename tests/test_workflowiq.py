import tempfile, unittest, json, time, base64, io
from pathlib import Path
from fastapi.testclient import TestClient
from workflowiq.config import Settings
from workflowiq.app import create_app
from workflowiq.db import DB, load
from workflowiq.engine import Engine
from workflowiq.security import redact
from workflowiq.skills import retrieve, extract_file

class SystemTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.token={role:role+"-"+"x"*32 for role in ["admin","operator","reviewer","viewer","other"]}
        data={v:{"tenant_id":"B" if k=="other" else "A","sub":k,"role":"admin" if k=="other" else k} for k,v in self.token.items()}
        self.s=Settings(str(Path(self.temp.name)/"test.db"),"demo",json.dumps(data),"","","","","","","","")
        self.app=create_app(self.s);self.client=TestClient(self.app);self.db=self.app.state.db;self.engine=Engine(self.db,self.s)
    def tearDown(self):self.client.close();self.temp.cleanup()
    def request(self,method,path,body=None,role="admin",key="test-run-0001"):
        return self.client.request(method,"/api/"+path,json=body,headers={"Authorization":"Bearer "+self.token[role],"Idempotency-Key":key})
    def create(self,steps,dept="IT",role="admin"):
        r=self.request("POST","workflows",{"name":"Test process","department":dept,"steps":[{"agent_id":x} for x in steps],"baseline_minutes":30,"hourly_rate":60},role)
        self.assertEqual(r.status_code,201,r.text);return r.json()["id"]
    def enqueue(self,w,role="admin",key="test-run-0001",**kwargs):
        body={"workflow_id":w,"payload":{"text":"Service outage",**kwargs}}
        r=self.request("POST","runs",body,role,key);self.assertEqual(r.status_code,202,r.text);return r.json()["id"]
    def detail(self,r,role="admin"):return self.request("GET","runs/"+r,role=role).json()
    def drain(self):
        for _ in range(40):
            if not self.engine.tick():return
        self.fail("Queue did not drain")
    def test_auth(self):
        self.assertEqual(self.client.get("/api/me").status_code,401)
        self.assertEqual(self.request("GET","me",role="viewer").json()["role"],"viewer")
    def test_viewer_cannot_mutate(self):
        self.assertEqual(self.request("POST","workflows",{"name":"x","department":"IT","steps":[{"agent_id":"it"}],"baseline_minutes":1,"hourly_rate":1},"viewer").status_code,403)
    def test_cross_tenant_run_workflow(self):
        w=self.create(["it"]);r=self.enqueue(w);self.assertEqual(self.request("GET","runs/"+r,role="other").status_code,404)
        self.assertEqual(self.request("POST","runs",{"workflow_id":w,"payload":{"text":"x"}},"other").status_code,404)
        self.assertEqual(self.request("GET","runs",role="other").json(),[])
    def test_idempotency(self):
        w=self.create(["it"]);a=self.enqueue(w);b=self.enqueue(w);self.assertEqual(a,b)
        self.assertEqual(self.request("POST","runs",{"workflow_id":w,"payload":{"text":"changed"}}).status_code,409)
    def test_multi_step_rag(self):
        d=self.request("POST","documents",{"title":"Incident guide","body":"Service outage requires human escalation."}).json()["id"]
        self.create(["it"],role="other")
        self.request("POST","documents",{"title":"Other tenant","body":"Service outage secret."},"other")
        w=self.create(["retrieve","it","evaluate"]);r=self.enqueue(w,query="service outage");self.drain()
        out=self.detail(r);self.assertEqual(out["state"],"completed")
        self.assertEqual(out["outputs"][0]["sources"][0]["document_id"],d)
        self.assertEqual(out["outputs"][1]["sources"][0]["document_id"],d)
        self.assertTrue(out["evaluations"][0]["checks"]["pass"])
    def test_no_evidence_review(self):
        w=self.create(["retrieve","evaluate"]);r=self.enqueue(w);self.drain()
        self.assertEqual(self.detail(r)["state"],"needs_review")
    def test_independent_approval_and_atomic_record(self):
        w=self.create(["admin_record","evaluate"]);r=self.enqueue(w);self.drain()
        self.assertEqual(self.detail(r)["state"],"awaiting_approval")
        a=self.request("GET","approvals").json()[0]["id"]
        self.assertEqual(self.request("POST","approvals/"+a,{"approve":True,"note":"self"}).status_code,409)
        self.assertEqual(self.request("POST","approvals/"+a,{"approve":True,"note":"review"},"operator").status_code,403)
        self.assertEqual(self.request("POST","approvals/"+a,{"approve":True,"note":"review"},"other").status_code,404)
        self.assertEqual(self.request("POST","approvals/"+a,{"approve":True,"note":"verified"},"reviewer").status_code,200)
        self.drain();self.assertEqual(self.detail(r)["state"],"completed")
        self.assertEqual(self.request("POST","approvals/"+a,{"approve":True,"note":"duplicate"},"reviewer").status_code,409)
        with self.db.tx() as c:self.assertEqual(c.execute("SELECT count(*) FROM administrative_records").fetchone()[0],1)
    def test_rejection(self):
        w=self.create(["hr"],"HR");r=self.enqueue(w);self.drain();a=self.request("GET","approvals").json()[0]["id"]
        self.request("POST","approvals/"+a,{"approve":False,"note":"Incomplete"},"reviewer");self.drain()
        self.assertEqual(self.detail(r)["state"],"rejected");self.assertEqual(self.detail(r)["outputs"],[])
    def test_finance_decimal(self):
        w=self.create(["finance"],"Finance");r=self.enqueue(w,amounts=[.1,.2],reference_amounts=[.3]);self.drain()
        a=self.request("GET","approvals").json()[0]["id"];self.request("POST","approvals/"+a,{"approve":True,"note":"synthetic"},"reviewer");self.drain()
        self.assertEqual(self.detail(r)["outputs"][0]["result"]["status"],"matched")
    def test_sensitive_data_redaction(self):
        w=self.create(["redact"]);r=self.enqueue(w,text="Email user@example.com SSN 123-45-6789 diagnosis: sample")
        raw=json.dumps(self.detail(r));self.assertNotIn("user@example.com",raw);self.assertNotIn("123-45-6789",raw)
        self.assertEqual(self.detail(r)["input"]["data_classification"],"internal")
    def test_restricted_rejected(self):
        w=self.create(["it"]);r=self.request("POST","runs",{"workflow_id":w,"payload":{"text":"x","data_classification":"restricted"}})
        self.assertEqual(r.status_code,409)
    def test_cancel_pending(self):
        w=self.create(["hr"]);r=self.enqueue(w);self.drain()
        self.assertEqual(self.request("POST","runs/"+r+"/cancel").status_code,200);self.drain();self.assertEqual(self.detail(r)["state"],"cancelled")
        self.assertEqual(self.request("GET","approvals").json()[0]["state"],"cancelled")
    def test_retry_limit(self):
        w=self.create(["mcp_lookup"]);r=self.enqueue(w);self.drain()
        a=self.request("GET","approvals").json()[0]["id"];self.request("POST","approvals/"+a,{"approve":True,"note":"test"},"reviewer")
        for _ in range(3):
            self.engine.tick()
            with self.db.tx(True) as c:c.execute("UPDATE runs SET available=0 WHERE id=?",(r,))
        self.assertEqual(self.detail(r)["state"],"failed")
    def test_crash_recovery(self):
        w=self.create(["it"]);r=self.enqueue(w)
        with self.db.tx(True) as c:c.execute("UPDATE runs SET state='running',claim='old-worker',lease_until=0,attempts=1 WHERE id=?",(r,))
        self.drain();self.assertEqual(self.detail(r)["state"],"completed")
    def test_schedule_and_disable(self):
        w=self.create(["it"]);res=self.request("POST","schedules",{"workflow_id":w,"payload":{"text":"routine"},"interval_seconds":60})
        self.assertEqual(res.status_code,201);i=res.json()["id"]
        with self.db.tx(True) as c:c.execute("UPDATE schedules SET next_run=0 WHERE id=?",(i,))
        self.drain();self.assertEqual(len(self.request("GET","runs").json()),1)
        self.request("POST","schedules/"+i+"/disable");self.drain()
        self.assertEqual(len(self.request("GET","runs").json()),1)
    def test_agent_disable_stops_queued_run(self):
        w=self.create(["it"]);r=self.enqueue(w)
        self.request("PUT","agents/it",{"id":"it","name":"IT","skill":"it","enabled":False});self.drain()
        self.assertEqual(self.detail(r)["state"],"failed")
    def test_audit_chain_detects_edit(self):
        self.create(["it"]);self.assertTrue(self.request("GET","audit").json()["chain_valid"])
        with self.db.tx(True) as c:c.execute("UPDATE audits SET detail='{}invalid'")
        # Tampering with a valid JSON value to avoid detail parsing error.
        with self.db.tx(True) as c:c.execute("UPDATE audits SET detail='{\"forged\":true}'")
        self.assertFalse(self.request("GET","audit").json()["chain_valid"])
    def test_feedback_and_value_math(self):
        w=self.create(["it"]);r=self.enqueue(w);self.drain()
        self.request("POST","runs/"+r+"/feedback",{"rating":4,"note":"Useful"})
        d=self.request("GET","dashboard").json()
        self.assertEqual(d["metrics"]["gross_value"],30);self.assertEqual(d["metrics"]["gross_hours"],.5)
        self.assertEqual(d["feedback"]["rating"],4)
    def test_observed_roi(self):
        w=self.create(["it"]);r=self.enqueue(w);self.drain()
        body={"baseline_minutes":30,"actual_minutes":10,"hourly_rate":60,"incremental_cost":5}
        self.assertEqual(self.request("POST","runs/"+r+"/value",body).status_code,409)
        self.assertEqual(self.request("POST","runs/"+r+"/value",body,"reviewer").status_code,201)
        v=self.request("GET","dashboard").json()["observed_value"]
        self.assertAlmostEqual(v["net"],15);self.assertAlmostEqual(v["roi_percent"],300)
    def test_document_cross_tenant_id(self):
        d=self.request("POST","documents",{"title":"Other","body":"Secret"},"other").json()["id"]
        w=self.create(["retrieve"]);r=self.request("POST","runs",{"workflow_id":w,"payload":{"text":"test","document_ids":[d]}})
        self.assertEqual(r.status_code,404)
    def test_pdf_extraction(self):
        from reportlab.pdfgen import canvas
        b=io.BytesIO();p=canvas.Canvas(b);p.drawString(50,750,"Workflow test user@example.com");p.save()
        r=self.request("POST","documents/file",{"title":"PDF fixture","media_type":"application/pdf","data_base64":base64.b64encode(b.getvalue()).decode()})
        self.assertEqual(r.status_code,201,r.text);self.assertEqual(r.json()["redactions"]["EMAIL"],1)
    def test_body_limit(self):
        r=self.client.post("/api/documents",content=b"x"*3000001,headers={"Authorization":"Bearer "+self.token["admin"]})
        self.assertEqual(r.status_code,413)
    def test_validation_no_input_echo(self):
        r=self.request("POST","runs",{"workflow_id":"x","payload":{"text":"SECRET","data_classification":"invalid"}})
        self.assertEqual(r.status_code,422);self.assertNotIn("SECRET",r.text)
    def test_health_and_csp(self):
        self.assertEqual(self.client.get("/health/ready").status_code,200)
        r=self.client.get("/");self.assertIn("default-src 'self'",r.headers["Content-Security-Policy"])
    def test_mcp_block_internal(self):
        w=self.create(["mcp_lookup"]);r=self.enqueue(w,data_classification="internal");self.drain()
        a=self.request("GET","approvals").json()[0]["id"];self.request("POST","approvals/"+a,{"approve":True,"note":"test"},"reviewer")
        for _ in range(3):
            self.engine.tick()
            with self.db.tx(True) as c:c.execute("UPDATE runs SET available=0 WHERE id=?",(r,))
        self.assertEqual(self.detail(r)["state"],"failed")

if __name__=="__main__":unittest.main()
