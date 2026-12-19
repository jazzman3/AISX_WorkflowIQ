# AISX WorkflowIQ
**Enterprise Agentic AI Business Process Automation & Workforce Intelligence Platform**

WorkflowIQ is a production-oriented, single-node reference implementation for departmental workflow automation, with a FastAPI API, browser dashboard, a durable SQLite job engine, a reusable agent skill registry, human approvals, evidence retrieval and operational value measurement. It is **not a certified enterprise production deployment**. Default agents are bounded deterministic workflows; an optional LLM connector can draft marketing and IT responses for explicitly public/synthetic inputs. External MCP access is read-only and approval-gated.

This platform would complement your existing Enterprise AI Operating System, TransformIQ and FinanceIQ applications while providing a focused demonstration of departmental AI automation and enterprise integration. These products are not bundled or directly connected.

## Quick start (Windows, macOS or Linux)
Python 3.12 is recommended. From the extracted repository root:
```sh
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
python -m pip install -r requirements.txt
python -m workflowiq.demo credentials
python -m workflowiq.launch seed
```
The credentials command creates a private .env and prints four randomly generated tokens. Save them securely for the local session; do not commit them. Start two terminals in the activated environment:
```sh
python -m workflowiq.launch api
```
```sh
python -m workflowiq.launch worker
```
Open **http://127.0.0.1:8000** and paste the admin token into the sign-in field. The synthetic finance run waits for independent review: sign out, sign in with reviewer token, inspect the request and approve or reject. Refresh the dashboard as needed. The worker must run separately. For OCR install Tesseract on PATH; text PDFs use pypdf. Avoid real employee, client or health data.

### Docker Compose (alternative)
Generate .env with the credentials command first. Then:
```sh
docker compose up -d --build
docker compose exec api python -m workflowiq.demo seed
docker compose logs --tail=100 api worker
```
Compose uses a named persistent volume and binds to localhost only. Do not use demo credentials on an exposed host. Docker build is provided but was not executed in the build environment. Stop with `docker compose down` (do not use `-v` unless intentionally deleting data).

## Architecture
```mermaid
flowchart TD
    A[Browser dashboard and workflow studio] --> B[FastAPI API and RBAC]
    I[Trusted OIDC identity provider] --> B
    B --> D[(Tenant scoped SQLite WAL)]
    D --> W[Durable worker: lease, retry, schedule]
    W --> P{Policy and approval gate}
    P -->|Independent reviewer| D
    P -->|Authorized| S[Ordered agent skills]
    S --> R[Lexical enterprise RAG and document processing]
    S --> L[Optional HTTPS LLM draft provider]
    S --> M[Optional allowlisted MCP lookup]
    S --> D
    D --> E[Evaluations, audit chain, value observations]
    E --> A
```
The API accepts event-driven submissions through POST /api/runs with Idempotency-Key. The worker persists ordered agent outputs and snapshot skill IDs, pauses for approvals and retries failed steps at most three attempts. A lease with a claim token protects database commits after a crash; external calls must remain read-only, since lease expiry can cause duplicate provider calls. A disabling/change check prevents stale agent execution. Workflow definitions are immutable; create a replacement and disable the old one.

## Modules
| Module | Implementation |
|---|---|
| Workflow Discovery Engine | Opportunity registry, volume and manual time estimate |
| AI Agent Registry | Tenant agent configuration and enable/disable |
| Agent Skill Discovery Hub | Catalog of 11 bounded skills |
| Multi-Agent Orchestration | Durable ordered steps, previous outputs/evidence, pauses and retries |
| HR Intelligence | Evidence completeness checklist, no worker scoring, ranking or employment decision |
| Finance Automation | Decimal reconciliation totals and variance draft, no funds transfer or journal posting |
| Legal Intelligence | Clause indicator checklist for counsel, no legal determination |
| Marketing Automation | Campaign brief, optionally model-generated drafts, no publishing |
| IT Operations | Incident indicator routing, optional model draft, no infrastructure changes |
| Document Intelligence | Text, PDF text extraction, image OCR, structured field indicators |
| Enterprise RAG | Tenant-filtered BM25-style lexical retrieval and source excerpts |
| MCP Integration Gateway | Fixed HTTPS endpoint and named lookup_knowledge tool; protocol fixture in examples |
| Identity | Verified RS256 OIDC bearer access tokens; issuer, audience, expiry, tenant, role checks; demo tokens local only |
| PII/PHI Protection | Pattern detection and masking on ingress and outputs; blocks restricted input classification; not complete DLP |
| Human Approvals | Mandatory for HR, finance, legal, MCP and internal administrative records; requester cannot self-review |
| Scheduling | Interval schedules, event-trigger API, bounded retries, disabling |
| Evaluation Framework | Structural validation, evidence reference checks, safety indicator scan and human feedback |
| Security and Governance | App-level tenant scope, role restrictions, audit hash chain, limited payloads, security headers |
| Workflow Studio | Browser forms to compose ordered steps and launch runs |
| Productivity and ROI | Estimated baseline-equivalent value, reviewer-entered observed labor/cost, net and ROI |
| Executive Dashboard | Completion, pending reviews, quality, active requesters, daily volumes, department performance |

## Role model
| Role | Permissions |
|---|---|
| viewer | Read tenant dashboard, workflow, document metadata, run outputs |
| operator | Viewer plus discovery, workflow creation, runs, schedules, feedback; cancel own runs |
| reviewer | Viewer plus independent approvals, value observations, feedback, audit |
| admin | Tenant configuration, approved document ingestion, workflow disabling, review and audit; cannot self-review |

All roles in a tenant can read redacted run inputs/outputs; before a real rollout add per-department/data-owner authorization and approved document-level ACLs. OIDC bearer acquisition is handled by an external SSO client or enterprise identity proxy; no built-in login redirect or token refresh exists. The demo UI uses bearer tokens in memory only.

## Configuration / integrations
Copy .env.example for OIDC, configure actual issuer, audience and JWKS HTTPS URL. Identity provider must issue RS256 signed JWT access tokens with custom trusted `tenant_id` and `role` claims plus standard `sub`, `iat`, `exp`, `iss`, `aud`. Never allow self-assignment of tenant or role. Optional LLM_URL must be the full HTTPS Chat Completions-compatible endpoint; LLM_API_KEY and LLM_MODEL required. Only marketing/IT explicitly public/synthetic input without detected PII is sent; document excerpts are never sent. Default mode is deterministic. MCP_URL must be a configured HTTPS streamable HTTP server exposing a read-only `lookup_knowledge(query: str)` tool; MCP_TOKEN required. Never connect a write-capable tool or accept a user-supplied server URL. A local stdio example is supplied solely to validate MCP SDK protocol behavior. No live provider, tenant SSO, or HTTPS MCP endpoint was exercised here.

## Testing
```sh
python -m pip install reportlab==4.4.10
python -m unittest discover -s tests -v
node --check workflowiq/static/app.js
```
Tests use temporary databases and synthetic fixtures. CI definition runs tests and builds a container on GitHub Actions. See docs/OPERATIONS.md for release gates, backups and production hardening.

## API
Authenticate with Authorization: Bearer &lt;token&gt;. GET /api/schema returns the OpenAPI document for authenticated users.
- GET /api/dashboard, /api/me, /api/workflows, /api/agents, /api/skills
- POST /api/discoveries, /api/workflows, /api/runs, /api/schedules
- GET /api/runs/{id}, /api/approvals, /api/documents, /api/audit
- POST /api/approvals/{id}, /api/runs/{id}/cancel, /api/runs/{id}/feedback, /api/runs/{id}/value
- POST /api/documents and /api/documents/file (admin)
- PUT /api/agents/{id} (admin), POST /api/workflows/{id}/disable, /api/schedules/{id}/disable
- Health: /health/live and /health/ready (database readiness only)
See examples/request_examples.sh for sample requests.

## Security boundary
No autonomous employment, legal, financial or infrastructure decisions. No external write actions. No claims of regulatory certification, full de-identification, enterprise-scale load readiness or measured client ROI. SQLite is deliberately single-node; move to managed relational storage and a durable distributed broker before horizontal scaling. See docs/OPERATIONS.md for the required pilot/production checklist.
