# Epistemic Memory Core

[![tests](https://github.com/leoguimaraes49/epistemic-memory-core/actions/workflows/testes.yml/badge.svg)](https://github.com/leoguimaraes49/epistemic-memory-core/actions/workflows/testes.yml)

Memory for AI agents that withdraws a conclusion when the source behind it changes.

[Leia em português](README.pt-BR.md)

An agent reads a quote, concludes that the purchase fits the budget, and stores both. A week later the vendor raises the price. In many memory setups the quote gets updated and the old conclusion stays, ready to be retrieved as if it were still true.

Here every conclusion records which revision of which source it came from. When a source changes, everything that rests on the old revision leaves the search results, directly or through other conclusions.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/figures/cascade-en-dark.svg">
  <img src="docs/figures/cascade-en-light.svg" alt="A vendor quote changes from 225,000 to 261,000 USD. The two conclusions that depended on it are struck out, and a search now returns only the quote.">
</picture>

## Try it

No API key, no model download, nothing to install beyond Python 3.11 or 3.12.

```bash
git clone https://github.com/leoguimaraes49/epistemic-memory-core.git
cd epistemic-memory-core
python examples/quickstart.py
```

```text
Recalled before the price change:
   Approve the vendor
   Vendor quote
   Cluster fits the budget
Recalled after:
   Vendor quote
```

The whole example is [60 lines of Python](examples/quickstart.py).

## Does it work, and what does it cost?

[`benchmarks/staleness_eval.py`](benchmarks/staleness_eval.py) builds 100 random graphs of sources and conclusions, edits one source in each, and counts what an agent would still be given. It compares three strategies: replacing the source text (*upsert*), also dropping conclusions whose direct reference changed (*version check*), and this engine.

| | upsert | version check | engine |
| :--- | ---: | ---: | ---: |
| Outdated conclusions still served | 335 of 335 | 262 of 335 | **0 of 335** |
| Valid conclusions dropped after a typo fix | **0 of 336** | 78 of 336 | 336 of 336 |

The second row is the price. The engine follows references and does not read meaning, so fixing a typo in a source also suspends everything built on it until someone confirms it again. That suits budgets, contracts and research notes, where a wrong answer costs more than a second look. It does not suit chat history.

Nothing here is specific to this project's algorithm: any system that follows its references all the way down would reach the same zero. What the engine adds is doing it by default, on durable storage, in about 7 ms per write and 3 ms per search on small graphs like these.

There is also a [list of 28 behaviour checks](benchmarks/RESULTS.md), with latency per operation.

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/figures/paths-en-dark.svg">
  <img src="docs/figures/paths-en-light.svg" alt="Writing goes from the agent through checks, a proposed change in SQLite, a locked Markdown note, and a confirmed change in SQLite. Reading goes from the notes through an integrity check, a validity check and the search back to the agent.">
</picture>

- **Notes are plain Markdown, and SQLite is the ledger.** You can open, diff and back up the memory with ordinary tools. SQLite records what was proposed and what was confirmed, so if the process dies between the two, repeating the same write finishes it. [What happens at each point](docs/architecture.md#writing-and-reading).
- **Validity is computed when reading.** No background job has to run before a stale conclusion disappears. [`Knowledge.stale`](src/conhecimento.py) compares the revision each record cites with the current one and follows the links from there.
- **Writes can be retried safely.** Each one carries a key. Repeating the key returns the original result instead of writing twice.
- **Quotes stay with whoever said them.** A sentence by one person cannot be stored as another person's statement. This is [a set of rules](src/atribuicao.py), not a model, and it refuses what it cannot resolve.
- **Figures can be checked without a model.** [A small verifier](src/verificador_evidencias.py) confirms fields, sums and dependency chains against the cited source and issues a receipt, which expires when the source changes.
- **Notes edited outside the engine are set aside.** The hash no longer matches, so that note and whatever depends on it leave the results. The rest keeps working.

Search combines full text, links between records and, if you download the model, local vectors (multilingual E5 on ONNX Runtime). More in the [architecture page](docs/architecture.md).

## Use it in your agent

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/figures/parts-en-dark.svg">
  <img src="docs/figures/parts-en-light.svg" alt="Python agents, MCP clients, other programs and people reach the same engine through the SDK, the MCP server, the HTTP gateway or the command line. The engine checks, links, searches and verifies, and keeps Markdown notes, a SQLite ledger and a search index on the local disk.">
</picture>

**Python**

```python
from apps.agent_memory_sdk import EpistemicMemoryClient

memory = EpistemicMemoryClient.from_workspace("./testes_temporarios/agent")
quote = memory.remember_source("Vendor quote", "GPU cluster, first year: 225,000 USD.")
memory.recall_context("cluster cost")
```

The [SDK](apps/agent_memory_sdk/README.md) also includes a guard that sits between a model and the user, checks each answer against the memory and retries when a source changed mid-conversation. To see it run offline: `python examples/grok_epistemic_agent.py --offline-demo`.

**MCP.** `emc-mcp-en` gives Claude, or any other MCP client, 13 tools. [Setup](docs/setup.md#mcp).

**HTTP.** `emc-gateway` serves a local JSON API and a page that draws which record depends on which. [Setup](docs/setup.md#http-gateway).

## Limits

- It knows what a conclusion cites, not whether the conclusion was right to begin with.
- An agent that stores a conclusion under the wrong source gets the wrong cascade.
- One machine, one writer at a time. The HTTP servers only listen on localhost.
- Notes are not encrypted. Use disk encryption if the content needs it.
- The documentation is in English and Portuguese. The web pages, the code comments, the engine's error messages and the full specification are still only in Portuguese.

## Tests

29 suites run on Linux, macOS and Windows for every push. They kill the process mid-write, corrupt files and vectors, run readers and writers against each other and feed the parser hostile text.

```bash
pip install -r requirements-execucao04.txt
CEREBRO_PESSOAL_ACESSO=permitido python src/cli.py autotestes
```

## More

- [Setup](docs/setup.md): installation, workspaces, vectors, MCP, HTTP
- [Architecture](docs/architecture.md): what is stored, how a change spreads, where to look in the code
- [Python SDK](apps/agent_memory_sdk/README.md), [HTTP gateway](apps/http_gateway/README.md), [decision dossier](apps/dossie_studio/README.md)
- [Changelog](CHANGELOG.md), [security](SECURITY.md), [privacy](PRIVACY.md)

MIT License. Built by [Leonardo Guimarães](https://github.com/leoguimaraes49). Listed on [M8ven](https://m8ven.ai/mcp/leoguimaraes49-epistemic-memory-core-19kbfa?s=readme).
