#!/usr/bin/env bash
# Local synthetic API examples. Set TOKEN to admin/ operator token before calling.
set -euo pipefail
BASE="${BASE:-http://127.0.0.1:8000}"
: "${TOKEN:?Set a local authorized bearer token}"
api(){ curl --fail-with-body -sS -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' "$@"; }
api "$BASE/api/me"; echo
api -X POST "$BASE/api/workflows" -d '{"name":"IT incident draft","department":"IT","steps":[{"agent_id":"it","approval":false},{"agent_id":"evaluate","approval":false}],"baseline_minutes":25,"hourly_rate":65}'; echo
# Paste returned workflow ID:
# api -X POST "$BASE/api/runs" -H "Idempotency-Key: demo-event-0001" -d '{"workflow_id":"REPLACE_ID","payload":{"text":"Synthetic service outage","data_classification":"synthetic"}}'
# api "$BASE/api/dashboard"
