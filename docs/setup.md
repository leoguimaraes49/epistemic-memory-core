# Setup

[Em português](setup.pt-BR.md) · [Back to the README](../README.md)

Python 3.11 or 3.12 on Linux, macOS or Windows. On Windows, use `.venv\Scripts\python.exe` where this page says `python`.

## Install

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-execucao04.txt
pip install --no-deps -e .        # drop -e for a normal install outside the clone
```

This gives you `emc` (command line), `emc-mcp`, `emc-mcp-en`, `emc-gateway`, `emc-dossie`, `emc-dashboard` and `emc-verifier`.

## Workspaces

The engine refuses to create or open a folder that was not authorized, and checks this before touching the disk. Folders under `testes_temporarios/` in the clone are always allowed. For any other place, list it:

```bash
export EMC_AUTHORIZED_ROOTS="/srv/agent-memory"   # separate several with ":" (";" on Windows)
export CEREBRO_PESSOAL_ACESSO=permitido           # lets the servers read and write content
```

`EMC_SYSTEM` and `EMC_VAULT` set a single fixed workspace instead.

To start a vault that also opens in Obsidian:

```bash
python scripts/iniciar-template.py --destino ./my-vault --nome "My vault"
python src/dashboard.py            # http://127.0.0.1:8080
```

## Vectors

Optional. Without them, search uses text and links. Download both files into `modelos/e5-multilingual-small/`, or point `EMC_EMBEDDINGS_DIR` at another folder. Their hashes are checked before loading.

- [model.onnx](https://huggingface.co/intfloat/multilingual-e5-small/blob/614241f622f53c4eeff9890bdc4f31cfecc418b3/onnx/model.onnx) (470 MB)
- [tokenizer.json](https://huggingface.co/intfloat/multilingual-e5-small/blob/614241f622f53c4eeff9890bdc4f31cfecc418b3/tokenizer.json) (17 MB)

## MCP

```json
{
  "mcpServers": {
    "epistemic_memory": {
      "command": "emc-mcp-en",
      "args": ["--workspace", "/srv/agent-memory/main"],
      "env": {
        "CEREBRO_PESSOAL_ACESSO": "permitido",
        "EMC_AUTHORIZED_ROOTS": "/srv/agent-memory"
      }
    }
  }
}
```

Five of the 13 tools only read: `memory_status`, `blast_radius`, `inspect_lineage`, `read_record` and `read_receipt`. The other eight can write: `remember_source`, `rectify_source`, `register_entity`, `assert_fact`, `synthesize_knowledge`, `verify_claims`, `recall_context` (it updates the search index) and `prepare_decision`.

`emc-mcp` is the full server, with 33 tools in Portuguese.

## HTTP gateway

```bash
export CEREBRO_PESSOAL_ACESSO=permitido
export EMC_GATEWAY_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
emc-gateway --workspace ./testes_temporarios/gateway serve --port 8095 --seed-demo
```

Open http://127.0.0.1:8095 to see the map of records. The page can only read. Writing, from the page or from another program, needs the token:

```bash
curl -X POST http://127.0.0.1:8095/api/v1/sources \
  -H "Authorization: Bearer $EMC_GATEWAY_TOKEN" -H "Content-Type: application/json" \
  -d '{"operation_key": "quote-1", "title": "Vendor quote", "source_kind": "document", "content": "GPU cluster: 225,000 USD"}'
```

The token is never printed. If you ask for a port and it is busy, the gateway stops with exit code 75 instead of moving to another one. Every route is described in the [gateway page](../apps/http_gateway/README.md).

## Checking answers from a model

```python
from apps.agent_memory_sdk import EpistemicAgentGuard, EpistemicMemoryClient

memory = EpistemicMemoryClient.from_workspace("./testes_temporarios/guard")
guard = EpistemicAgentGuard(memory, model="grok-3", base_url="https://api.x.ai/v1")
result = guard.run("Should we approve the cluster quote?")
result.status        # "verified", "verified_after_retry" or "blocked"
```

It works with xAI, OpenAI or a model server on your own machine. Other hosts are refused. Add `--export-html report.html` to `examples/grok_epistemic_agent.py` to get a report of what was blocked and why.
