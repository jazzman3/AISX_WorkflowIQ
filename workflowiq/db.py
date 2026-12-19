import sqlite3, json, hashlib, time, uuid
from contextlib import contextmanager

def uid(): return uuid.uuid4().hex
def now(): return time.time()
def dump(v): return json.dumps(v,sort_keys=True,separators=(",",":"),ensure_ascii=False)
def load(v): return json.loads(v)
SCHEMA = """
CREATE TABLE IF NOT EXISTS workflows(id TEXT PRIMARY KEY,tenant TEXT NOT NULL,name TEXT NOT NULL,department TEXT NOT NULL,steps TEXT NOT NULL,
  baseline REAL NOT NULL,rate REAL NOT NULL,created REAL NOT NULL,enabled INTEGER NOT NULL DEFAULT 1);
CREATE INDEX IF NOT EXISTS wf_tenant ON workflows(tenant);
CREATE TABLE IF NOT EXISTS agents(tenant TEXT NOT NULL,id TEXT NOT NULL,name TEXT NOT NULL,skill TEXT NOT NULL,enabled INTEGER NOT NULL,
  PRIMARY KEY(tenant,id));
CREATE TABLE IF NOT EXISTS discoveries(id TEXT PRIMARY KEY,tenant TEXT NOT NULL,title TEXT NOT NULL,department TEXT NOT NULL,
  description TEXT NOT NULL,minutes REAL NOT NULL,volume INTEGER NOT NULL,created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS documents(id TEXT PRIMARY KEY,tenant TEXT NOT NULL,title TEXT NOT NULL,body TEXT NOT NULL,source TEXT NOT NULL,
  created REAL NOT NULL);
CREATE INDEX IF NOT EXISTS docs_tenant ON documents(tenant);
CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,tenant TEXT NOT NULL,workflow_id TEXT NOT NULL,workflow_name TEXT NOT NULL,department TEXT NOT NULL,
  requester TEXT NOT NULL,input TEXT NOT NULL,steps TEXT NOT NULL,state TEXT NOT NULL,cursor INTEGER NOT NULL DEFAULT 0,
  outputs TEXT NOT NULL DEFAULT '[]',attempts INTEGER NOT NULL DEFAULT 0,available REAL NOT NULL,lease_until REAL,claim TEXT,
  created REAL NOT NULL,finished REAL,baseline REAL NOT NULL,rate REAL NOT NULL,idem TEXT NOT NULL, error TEXT,
  UNIQUE(tenant,idem));
CREATE INDEX IF NOT EXISTS run_claim ON runs(state,available);
CREATE INDEX IF NOT EXISTS run_tenant ON runs(tenant,created);
CREATE TABLE IF NOT EXISTS approvals(id TEXT PRIMARY KEY,tenant TEXT NOT NULL,run_id TEXT NOT NULL,step INTEGER NOT NULL,
  requested_by TEXT NOT NULL,state TEXT NOT NULL,reviewer TEXT,note TEXT,created REAL NOT NULL,decided REAL, UNIQUE(run_id,step));
CREATE TABLE IF NOT EXISTS schedules(id TEXT PRIMARY KEY,tenant TEXT NOT NULL,workflow_id TEXT NOT NULL,created_by TEXT NOT NULL,
  payload TEXT NOT NULL,interval_seconds INTEGER NOT NULL,next_run REAL NOT NULL,enabled INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS audits(seq INTEGER PRIMARY KEY AUTOINCREMENT,tenant TEXT NOT NULL,actor TEXT NOT NULL,event TEXT NOT NULL,
  target TEXT NOT NULL,detail TEXT NOT NULL,ts REAL NOT NULL,previous TEXT NOT NULL,digest TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS audit_tenant ON audits(tenant,seq);
CREATE TABLE IF NOT EXISTS feedback(id TEXT PRIMARY KEY,tenant TEXT NOT NULL,run_id TEXT NOT NULL,actor TEXT NOT NULL,
  rating INTEGER NOT NULL,note TEXT NOT NULL,created REAL NOT NULL,UNIQUE(tenant,run_id,actor));
CREATE TABLE IF NOT EXISTS evaluations(id TEXT PRIMARY KEY,tenant TEXT NOT NULL,run_id TEXT NOT NULL,
  checks TEXT NOT NULL,created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS administrative_records(id TEXT PRIMARY KEY,tenant TEXT NOT NULL,run_id TEXT NOT NULL,step INTEGER NOT NULL,
  note TEXT NOT NULL,created REAL NOT NULL,UNIQUE(run_id,step));
CREATE TABLE IF NOT EXISTS value_measurements(tenant TEXT NOT NULL,run_id TEXT NOT NULL,actor TEXT NOT NULL,
  baseline_minutes REAL NOT NULL,actual_minutes REAL NOT NULL,hourly_rate REAL NOT NULL,cost REAL NOT NULL,created REAL NOT NULL,
  PRIMARY KEY(tenant,run_id));
PRAGMA user_version=1;
"""
class DB:
    def __init__(self,path): self.path=path
    def connect(self):
        c=sqlite3.connect(self.path,timeout=15,isolation_level=None)
        c.row_factory=sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON"); c.execute("PRAGMA busy_timeout=15000")
        return c
    def init(self):
        with self.connect() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(SCHEMA)
        c.close()
    @contextmanager
    def tx(self,write=False):
        c=self.connect()
        try:
            c.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield c; c.commit()
        except BaseException:
            c.rollback(); raise
        finally: c.close()

def audit(c,tenant,actor,event,target,detail):
    prev=c.execute("SELECT digest FROM audits WHERE tenant=? ORDER BY seq DESC LIMIT 1",(tenant,)).fetchone()
    prev=prev["digest"] if prev else "GENESIS"
    ts=now(); d=dump(detail)
    digest=hashlib.sha256(dump([tenant,actor,event,target,d,ts,prev]).encode()).hexdigest()
    c.execute("INSERT INTO audits(tenant,actor,event,target,detail,ts,previous,digest) VALUES(?,?,?,?,?,?,?,?)",
        (tenant,actor,event,target,d,ts,prev,digest))

def verify_chain(c,tenant):
    prev="GENESIS"
    for r in c.execute("SELECT * FROM audits WHERE tenant=? ORDER BY seq",(tenant,)):
        actual=hashlib.sha256(dump([r["tenant"],r["actor"],r["event"],r["target"],r["detail"],r["ts"],prev]).encode()).hexdigest()
        if r["previous"]!=prev or r["digest"]!=actual: return False
        prev=actual
    return True

def rows(c,sql,args=()):
    return [dict(r) for r in c.execute(sql,args)]
