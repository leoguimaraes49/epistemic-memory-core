# HTTP gateway

[Em português](README.pt-BR.md) · [Back to the project](../../README.md)

A local JSON API over the memory, for programs that are not written in Python, and a page that draws which record depends on which. It uses only the Python standard library and listens only on this computer.

[How to start it](../../docs/setup.md#http-gateway). To see it work from start to finish and clean up after itself:

```bash
CEREBRO_PESSOAL_ACESSO=permitido python apps/http_gateway/cli.py --workspace ./testes_temporarios/demo --cleanup demo
```

## Two tokens

| Token | Where it comes from | What it can do |
| :--- | :--- | :--- |
| Page token | created each time the page is opened | read only; any write gets `403 insufficient_scope` |
| Operator token | `EMC_GATEWAY_TOKEN`, chosen by you and never printed | read and write |

Being on the same computer is not enough to write. This matters when several agents share one machine. In the page, open "Liberar escrita" and paste the operator token; it stays in that tab's memory only.

## Routes

Send the token in every request: `Authorization: Bearer <token>`.

| Route | Does | Needs to write? |
| :--- | :--- | :--- |
| `GET /api/v1/health` | counts, and whether everything is consistent | no |
| `GET /api/v1/graph` | all records and links; add `?include_superseded=true` for old revisions | no |
| `GET /api/v1/lineage/<id>` | where a record comes from and what depends on it | no |
| `POST /api/v1/search` | search; suspended records are left out | no |
| `POST /api/v1/sources` | store a source | yes |
| `POST /api/v1/sources/rectify` | correct a source and suspend what depended on it | yes |
| `POST /api/v1/knowledge` | store an entity, statement or conclusion | yes |
| `POST /api/v1/verify-claims` | check fields, sums and chains, and issue a receipt | yes |

## A correction, step by step

```bash
API=http://127.0.0.1:8095/api/v1
AUTH="Authorization: Bearer $EMC_GATEWAY_TOKEN"

# 1. Store the quote. The answer includes its record_id, inside rev_ref.
curl -X POST $API/sources -H "$AUTH" -H "Content-Type: application/json" -d '{
  "operation_key": "quote-1", "title": "Cluster quote", "source_kind": "document",
  "content": "{\"setup\": 45000, \"yearly\": 180000}"}'

# 2. Store a conclusion that cites revision 1 of it.
curl -X POST $API/knowledge -H "$AUTH" -H "Content-Type: application/json" -d '{
  "operation_key": "fits-1", "record_type": "synthesis", "title": "Cluster fits the budget",
  "payload": {"synthesis_kind": "knowledge_summary", "content": "The first year costs 225,000 USD.",
              "scope": "2027 budget", "limitations": ["First year only."], "as_of": "2026-12-28",
              "coverage_status": "supported_within_scope",
              "basis_refs": [{"record_id": "<record_id>", "revision": 1}]}}'

# 3. Correct the quote. The answer lists the conclusion among newly_suspended_ids.
curl -X POST $API/sources/rectify -H "$AUTH" -H "Content-Type: application/json" -d '{
  "operation_key": "quote-2", "record_id": "<record_id>", "expected_revision": 1,
  "reason": "New price", "content": "{\"setup\": 45000, \"yearly\": 216000}"}'
```

Repeating a request with the same `operation_key` never writes twice. It returns the original answer with `"replayed": true`, and what is true now under `current_state`. If the first attempt was interrupted, the repetition finishes it.

## Protections

The gateway checks the `Host` header, compares tokens in constant time, refuses bodies over 64 KB, limits the request rate and sends a strict content security policy. If you ask for a port that is busy, it stops with exit code 75. If access was not enabled, it stops with exit code 64.
