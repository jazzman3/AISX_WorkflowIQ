# Architecture and routing

## Components
- Browser: static HTML/CSS/JavaScript, API bearer token in memory, same-origin requests.
- FastAPI: strict input schemas, tenant RBAC, body limit, no-store/CSP headers, write audit.
- SQLite: local WAL with explicit transactions; tenants scoped in every resource lookup; append-oriented audit.
- Worker: periodic schedule enqueuer, lease-based step claims, persisted cursor, retries and duplicate-commit prevention.
- Skills: typed registry, deterministic business drafts, optional HTTP provider for marketing and IT, controlled MCP lookup, lexical retrieval, extraction and validation.
- Review: mandatory pre-step authorization and independent actor, rejection/cancellation, authorized internal record commits.
- Insights: quality gates, user feedback, baseline opportunity and independently observed ROI.

## State flow
```mermaid
stateDiagram-v2
  [*] --> queued
  queued --> running: no gate / approved
  queued --> awaiting_approval: mandatory or configured
  awaiting_approval --> queued: independent approve
  awaiting_approval --> rejected: reject
  running --> queued: next step / retry
  running --> completed: final structural checks pass
  running --> needs_review: final structural checks fail
  running --> failed: retry limit or disabled agent
  queued --> cancelled
  running --> cancelled
  awaiting_approval --> cancelled
```

## Recommended routing
| Task | Route | Boundary |
|---|---|---|
| Ticket classification or campaign draft | Local agent, evaluate | Human validates before external publication or action |
| Knowledge retrieval | Tenant lexical retrieval, evidence check | Abstain when no sources |
| HR, legal, reconciliation | Independent pre-step approval, bounded draft, evaluation | No employment, legal or financial decisions |
| Internal marker | Independent approval then transactional insert and audit | Predefined low-risk internal operation only |
| External MCP lookup | Public/synthetic only, independent approval, fixed read-only tool | No tool discovery execution, arbitrary endpoint or write tool |
| Restricted input | Reject at ingress | No processing |
| Quality failure | needs_review state | Excluded from completed value totals |
| Integration failure | Bounded retry then failed | Investigate and resubmit under new idempotency key |
| Cancel | Invalidate active claim and pending approval | Already executed read-only calls cannot be recalled |

## Evolution
For multi-node production, replace SQLite with managed PostgreSQL and row-level security, use a durable message broker/workflow service with authenticated worker identities, add tenant/department ACLs, OIDC SSO client, hardened document parsing, approved hybrid retrieval, centralized secrets, immutable audit export and trace/metric pipelines. Validate vendor contracts, data residency, redaction, load and business-owner acceptance.
