# Python SDK

[Em português](README.pt-BR.md) · [Back to the project](../../README.md)

Use the memory from your own Python process, hand it to a model as tools, or check a model's answers against it.

## Store, cite, correct

```python
from apps.agent_memory_sdk import EpistemicMemoryClient

memory = EpistemicMemoryClient.from_workspace("./testes_temporarios/agent")

quote = memory.remember_source("Cluster quote", '{"setup": 45000, "yearly": 180000}', source_kind="document")
memory.synthesize(
    "Cluster fits the budget",
    content="The first year costs 225,000 USD.", scope="2027 budget",
    basis_refs=[{"record_id": quote["id"], "revision": 1}], limitations=["First year only."],
)

memory.recall_context("cluster budget")      # returns both
memory.rectify_source(quote["id"], 1, '{"setup": 45000, "yearly": 216000}', "New price")
memory.recall_context("cluster budget")      # returns only the quote
memory.blast_radius(quote["id"])             # what was suspended, and why
```

Every write accepts an `operation_key`. If the call may have failed halfway, repeat it with the same key: it finishes the interrupted write, or returns the original result if it had already worked.

Folders outside `testes_temporarios/` must be authorized first. See [Workspaces](../../docs/setup.md#workspaces).

## Check a figure

```python
receipt = memory.verify_claims([{
    "id": "first_year", "kind": "sum", "value": 261000,
    "refs": [{"record_id": quote["id"], "revision": 2, "path": "/setup"},
             {"record_id": quote["id"], "revision": 2, "path": "/yearly"}],
}])
receipt["status"]                            # "verified", or "rejected" if the sum is wrong
```

There are three kinds of claim: `field` (one value), `sum` (whole numbers) and `chain` (A requires B, B requires C). No model is involved. The receipt becomes `stale` when the source changes.

## Record who said what

`assert_fact()` stores a statement with the exact quote and the person it belongs to. If the quote in the source is by someone else, it raises `AttributionError` and stores nothing.

## Give it to a model as tools

```python
tools = memory.as_openai_tools()             # OpenAI and xAI format
declarations = memory.as_gemini_declarations()

memory.dispatch_tool_call("recall_context", '{"query": "yearly limit", "limit": 5}')
# {"ok": True, "status": "ok", "tool": "recall_context", "error_code": None, "result": {...}}
```

The model sees 11 tools. Marking a record as reviewed by a person is not one of them.

When a call fails, `error_code` says why:

| Code | Meaning |
| :--- | :--- |
| `ACCESS_DENIED` | `CEREBRO_PESSOAL_ACESSO=permitido` is missing, or the vault is under maintenance |
| `UNKNOWN_TOOL` | the tool does not exist, or is not open to models |
| `MALFORMED_ARGUMENTS` | invalid JSON, wrong type or unknown field |
| `ATTRIBUTION_FIREWALL_BLOCKED` | the quote belongs to someone else, or it is not clear whose it is |
| `REVISION_CONFLICT` | the cited revision is not the current one, or the key was used for another request |
| `RESOURCE_LOCKED` | the file is busy; try again |
| `UNCERTAIN_EFFECT` | an earlier write was interrupted and must be settled first |
| `VALIDATION_ERROR` | the record breaks a rule |
| `IO_STORAGE_ERROR` | the disk or SQLite failed |

## Check a model's answers

`EpistemicAgentGuard` runs the conversation with the model, checks each answer against the memory, and only releases what holds. If a source changed in the meantime, it shows the model the difference and asks again.

```bash
python examples/grok_epistemic_agent.py --offline-demo --export-html report.html
```

This demo needs no key and no network: the model is simulated. [How to use it with a real one](../../docs/setup.md#checking-answers-from-a-model).

## English MCP server

`mcp_server_en.py` offers the same memory to Claude and other MCP clients. [Setup](../../docs/setup.md#mcp).

## Demo and tests

```bash
export CEREBRO_PESSOAL_ACESSO=permitido
python apps/agent_memory_sdk/cli_demo.py --workspace ./testes_temporarios/demo --cleanup
python tests/testes_agent_sdk.py
```

The demo passes work between three simulated agents. `--cleanup` removes only the folder it created.
